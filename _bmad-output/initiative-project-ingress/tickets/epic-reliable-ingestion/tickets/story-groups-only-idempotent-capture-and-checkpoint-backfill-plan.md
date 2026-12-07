---
title: 'Groups-only idempotent capture and checkpoint backfill'
type: feature
ticket: 1
created: '2026-12-07'
status: built
baseline_revision: '8700a19173a122798794695a5158c45f4eb86313'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md
  - _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** E01-REQ-01, E01-REQ-02, E01-REQ-03, E01-REQ-04, E01-REQ-05, E01-REQ-06, E01-REQ-07, E01-REQ-08, E01-REQ-09, INV-1, OKR-1

**Problem:** The Telegram listener currently accepts every chat type when `TARGET_GROUPS` is empty (including private DMs, bots, and broadcast channels), relies only on application-level SELECT-before-INSERT without a database unique constraint, always backfills a fixed N-day window instead of resuming from each group's highest stored message, and blocks backfill on reconnect because `_backfill_task` is never cleared after completion.

**Approach:** Enforce groups-and-supergroups-only filtering across live and backfill ingestion, add a database unique constraint on `(chat_id, telegram_id)` via an Alembic migration with safe `IntegrityError` handling, backfill each target group from `MAX(telegram_id)` (`min_id`, oldest-first) with `TELEGRAM_BACKFILL_DAYS` fallback for empty groups, and allow `_on_connected()` to start a new backfill task after a prior run completes.

## Boundaries & Constraints

**Always:**
- `INV-1`: Never add any Telethon send or write call; the listener remains strictly read-only.
- Preserve `AD-4` ingestion pipeline order: filter -> persist `messages` -> download attachments -> reply-to-comment check -> skip filter -> task extraction / session buffering.
- Keep Alembic migration compatible with both PostgreSQL (production) and SQLite (offline tests), deduplicating pre-existing `(chat_id, telegram_id)` rows before creating the unique constraint.

**Never:**
- Do not implement heartbeat loop, dashboard red outage banner, Saved Messages alert helper, or dashboard re-login (covered by Story 2.2).
- Do not alter attachment storage, Method C session-extraction logic, or Story 1.1/1.2 auth and hosting behavior.
- Do not add a separate checkpoint table; compute per-group checkpoints from `MAX(telegram_id)` in `messages`.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E01-REQ-01, E01-REQ-02, E01-REQ-03 | Groups-only with empty `TARGET_GROUPS` | Live and backfilled messages from a group, supergroup, DM (`User`), bot (`User(bot=True)`), and broadcast channel (`Channel(broadcast=True, megagroup=False)`) | Only group and supergroup messages are persisted and processed; DM, bot, and broadcast channel messages return `False` and are ignored | None (fail closed if chat entity is `None` or unrecognized) |
| E01-REQ-04 | Explicit `TARGET_GROUPS` filter | `TARGET_GROUPS` set to one group ID or username; messages arrive in two groups | Only matching group's messages are stored; non-matching groups are skipped | No error expected |
| E01-REQ-05 | Raw DB duplicate rejected | Alembic upgraded to `head`; direct insert of duplicate `(chat_id, telegram_id)` into `messages` | Database raises `IntegrityError` via `uq_messages_chat_id_telegram_id` | Migration deduplicates pre-existing duplicates and re-points child FKs before adding constraint |
| E01-REQ-06 | Listener duplicate skipped safely | Concurrent or repeated insert of existing `(chat_id, telegram_id)` hitting `IntegrityError` in `save_message_to_db` | Session rolls back cleanly, returns `None`, and caller returns `False` without creating duplicate tasks, comments, or attachments | Logged without raising or crashing listener |
| E01-REQ-07, OKR-1 | Per-group checkpoint backfill | Target group already has stored `telegram_id=100`; newer messages `101`, `102` exist on Telegram | Backfill calls `iter_messages(entity, min_id=100, reverse=True)` and stores `101` then `102` oldest-first, even if `dialog.date` is older than `TELEGRAM_BACKFILL_DAYS` | None |
| E01-REQ-08 | Initial window fallback | Target group has 0 stored messages; `TELEGRAM_BACKFILL_DAYS=7` | Backfill skips dialogs older than 7 days and reads newer ones with `offset_date=since, reverse=True` oldest-first | `TELEGRAM_BACKFILL_DAYS=0` reads nothing |
| E01-REQ-09 | Reconnect backfill in same process | `_on_connected()` runs backfill to completion, then `_on_connected()` is called again after reconnect/re-login | Second call starts a new backfill task and ingests messages missed during outage; overlapping calls while a backfill is still running still reuse the active task | Backfill exceptions are logged, never crash listener |

</frozen-after-approval>

## Code Map

- `backend/database.py` (lines 23-39) -- `TelegramMessage` ORM model (`__tablename__ = "messages"`). Add `__table_args__` unique constraint `uq_messages_chat_id_telegram_id` on `(chat_id, telegram_id)`. Do not alter `Task`, `TaskComment`, `MessageAttachment`, or `run_migrations`/`init_db`.
- `backend/alembic/versions/0004_message_ai_processed_at.py` -- Current Alembic head. New migration `0005_unique_message_chat_telegram_id.py` chains off `0004_message_ai_processed_at` using `sa.inspect` guards and `op.batch_alter_table("messages")` (pattern from `0002_bigint_chat_ids.py`).
- `backend/services/telegram_service.py` (lines 84-87, 238-298, 563-690, 715-759) -- Add `_is_group_chat(chat)` and `get_chat_checkpoint(chat_id)`; enforce group check in `ingest_message`, `ingest_message_buffered`, and `backfill_recent_messages`; handle `IntegrityError` + `db.rollback()` in `save_message_to_db` and bail out early if `db_message is None`; use `min_id=checkpoint` in `backfill_recent_messages`; allow `_on_connected()` to restart backfill when `_backfill_task.done()`. Reuse `_ingest_lock`, `_is_target`, `_backfill_days`, `_to_naive_utc`. Do not change AD-4 step order, attachment download, or Method C session flushing.
- `backend/tests/test_telegram_backfill.py` -- Offline test harness (`FakeChat`, `FakeDialog`, `FakeClient`, `tg` fixture). Extend `FakeChat` (defaulting to group-compatible so `test_context_and_files.py` and `test_task_groups.py` keep passing unchanged) and `FakeClient.iter_messages` (`min_id` support); add unit and migration tests covering E01-REQ-01..09.

## Tasks & Acceptance

**Execution:**
- [x] `backend/database.py` -- Add `UniqueConstraint("chat_id", "telegram_id", name="uq_messages_chat_id_telegram_id")` to `TelegramMessage.__table_args__` -- keeps ORM metadata aligned with the DB schema for `create_all` and Alembic.
- [x] `backend/alembic/versions/0005_unique_message_chat_telegram_id.py` -- Create idempotent migration chaining from `0004_message_ai_processed_at` that deduplicates existing `(chat_id, telegram_id)` rows (re-pointing `tasks`, `comments`, and `attachments` `message_id` FKs to the lowest kept `messages.id` before deleting duplicates) and adds `uq_messages_chat_id_telegram_id` via `op.batch_alter_table("messages")` -- satisfies E01-REQ-05 safely on both PostgreSQL and SQLite.
- [x] `backend/services/telegram_service.py` -- Add `_is_group_chat(chat)` and enforce it in `ingest_message`, `ingest_message_buffered`, and `backfill_recent_messages`; add `db.rollback()` + `IntegrityError` handling in `save_message_to_db` and return `False` in callers when `db_message is None`; add `get_chat_checkpoint(chat_id)` and use `min_id=checkpoint` (with `TELEGRAM_BACKFILL_DAYS` fallback) in `backfill_recent_messages`; update `_on_connected()` to check `_backfill_task is None or _backfill_task.done()` -- implements E01-REQ-01..04 and E01-REQ-06..09 while preserving AD-4 and INV-1.
- [x] `backend/tests/test_telegram_backfill.py` -- Extend fake Telethon classes (`FakeChat`, `FakeClient.iter_messages(min_id=...)`) with group-safe defaults and add automated tests for every row of the I/O & Edge-Case Matrix including Alembic migration deduplication, unique constraint enforcement, `IntegrityError` skip path, checkpoint vs window backfill, and reconnect backfill -- verifies E01-REQ-01..09 without breaking existing tests.

**Acceptance Criteria:**
- E01-REQ-01..04: WHEN `TARGET_GROUPS` is empty or configured, the listener shall persist messages exclusively from matching groups and supergroups in both live and backfill paths, ignoring DMs, bots, and broadcast channels.
- E01-REQ-05..06: WHEN Alembic upgrades to `head`, the `messages` table shall enforce `uq_messages_chat_id_telegram_id` on `(chat_id, telegram_id)`, and any duplicate insert attempted by the listener shall roll back and skip cleanly with zero duplicate tasks or comments.
- E01-REQ-07..09 (OKR-1): WHEN the listener starts or reconnects in the same process, it shall backfill each target group oldest-first from its highest stored `telegram_id` (or `TELEGRAM_BACKFILL_DAYS` if none stored).
- INV-1: No Telethon send method shall exist anywhere in `backend/`.

## Implementation Notes

## Plan Change Log

## Review Triage Log

### Pass 1 (`quick`)
- Verdicts: high=0, medium=0, low=0, false=0, maybe-false=0
- No findings reported by the `quick` lens. All traced requirements (`E01-REQ-01`..`09`, `INV-1`, `OKR-1`), architecture rules (`AD-1`, `AD-2`, `AD-4`, `AD-10`), and plan boundaries verified.

## Design Notes

- **Group detection (`_is_group_chat`)**: Single helper used by `backfill_recent_messages`, `ingest_message`, and `ingest_message_buffered` so live and backfill rules cannot drift. Checks real Telethon `telethon.tl.types` (`User` -> `False`; `Channel` -> `bool(entity.megagroup)`; `Chat` -> `True`) and falls back to explicit duck-typed attributes (`is_group`, `megagroup`, `broadcast`, `bot`) for test doubles, failing closed (`False`) on `None` or unknown entities.
- **Checkpoint query**: `get_chat_checkpoint(chat_id)` queries `func.max(TelegramMessage.telegram_id)` filtered by `chat_id`. Checkpointed groups do not apply the `dialog.date < since` skip so messages missed across outages longer than `TELEGRAM_BACKFILL_DAYS` are still recovered.
- **Deduplication in migration `0005`**: Before creating `uq_messages_chat_id_telegram_id`, group `messages` by `(chat_id, telegram_id)` where both are non-null and `COUNT(*) > 1`, keep `MIN(id)`, update `tasks.message_id`, `comments.message_id`, and `attachments.message_id` from duplicate IDs to the kept ID, then delete the duplicate rows. This prevents FK constraint failures on PostgreSQL.

## Verification

**Commands:**
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests/test_telegram_backfill.py` -- expected: all backfill, groups-only, dedup, migration, and reconnect tests pass.
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests` -- expected: full offline backend suite passes with 0 failures (including Story 1.1/1.2 auth, hosting, attachment, and session-extraction tests).
