---
title: 'Reply progress inference and latest-event-wins task status'
type: feature
ticket: 2
created: '2026-12-07'
status: built
baseline_revision: 'cdf4d6581cec27abfa63d80c08aac8af69f4d831'
route: full
route_source: auto
risk: medium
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

**Traces:** E02-REQ-09, E02-REQ-10, E02-REQ-11, E02-REQ-12, E02-REQ-13, E02-REQ-14, INV-1, OKR-3

**Problem:** Telegram replies to task messages currently save a comment without inferring whether the task is done or reopened, `tasks` has no UTC `status_updated_at` column to resolve out-of-order updates (such as backfilled old replies vs newer owner changes), and `PUT /api/tasks/{task_id}/status` accepts any arbitrary string instead of validating `PENDING | DONE`.

**Approach:** Add naive-UTC `status_updated_at` to `tasks` via Alembic migration `0007`, add Pydantic-validated progress inference (`done | not_done | no_change`) in `ai_service` reusing the configured Local LLM + Gemini provider and monthly spend-cap guard, wire reply handling in both `ingest_message` and `ingest_message_buffered` to save the comment and apply inferred status only when the reply's UTC timestamp is strictly later than `status_updated_at`, and enforce `PENDING | DONE` enum validation plus latest-event-wins UTC `status_updated_at` on `PUT /api/tasks/{task_id}/status`.

## Boundaries & Constraints

**Always:**
- `INV-1`: Never send any autonomous Telegram message during progress inference; `telegram_service.send_saved_messages_alert` remains the sole Telethon send call targeting `"me"` across `backend/`.
- `AD-4`: Replies to stored messages become comments (and trigger progress inference if linked to tasks), never duplicate tasks.
- `AD-11`: Normalize all status event times (`tasks.status_updated_at`, Telegram `message.date`, owner request time) to naive UTC; apply a status change only when `event_time > status_updated_at` (or `status_updated_at IS NULL`).
- Reuse Story 3.1 `get_ai_config()`, Local LLM `$0` path, and UTC monthly cloud AI spend cap + once-per-month Saved Messages alert for progress inference.
- Keep `status` as a query parameter on `PUT /api/tasks/{task_id}/status` so existing dashboard calls remain compatible.

**Never:**
- Do not change dashboard UI screens or comment-author UI (belongs to `epic-task-tracking-dashboard`).
- Do not break Story 3.1 Pydantic task extraction, Method C startup recovery, or `$10/month` cloud spend cap.
- Do not crash the listener or alter task status when progress inference returns `no_change`, malformed JSON, invalid classification, or is skipped by the spend cap.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|---|
| E02-REQ-09, E02-REQ-10 | Reply infers `done`, `not_done`, `no_change`, or malformed output | Reply targeting a message linked to tasks ("xong rồi", "chưa xong", unrelated text, malformed JSON / unknown label) | Comment is always saved; `done` → `DONE`, `not_done` → `PENDING`, `no_change` or malformed output leaves `tasks.status` and `status_updated_at` unchanged | Log warning/error on malformed output or LLM failure; return `"no_change"` and keep listener running |
| E02-REQ-09 | Reply targets a stored message with no linked tasks | Reply to a non-task stored message | Comment is saved and `ai_service.infer_task_progress` is not called | No error expected |
| E02-REQ-11 | Alembic upgrade to head (`0007_task_status_updated_at`) | Fresh or existing DB at `0006_ai_monthly_spend` | `tasks.status_updated_at` (`DateTime`, nullable) exists; second upgrade run is idempotent | No error expected |
| E02-REQ-12, E02-REQ-14, OKR-3 | Out-of-order backfilled reply vs owner update vs newer reply | Owner sets `DONE` at `T2`; backfilled reply infers `not_done` at `T1 <= T2`; later reply infers `not_done` at `T3 > T2` | `T1` reply saves comment and keeps `DONE` (`status_updated_at = T2`); `T3` reply saves comment and sets `PENDING` (`status_updated_at = T3`) | Normalize tz-aware Telegram dates to naive UTC before comparing |
| E02-REQ-13 | Owner calls `PUT /api/tasks/{id}/status` | `status=DONE`, `status=PENDING`, invalid `status=INVALID`, or stale request time vs newer `status_updated_at` | `DONE`/`PENDING` return `200` and update `status` + UTC `status_updated_at` when newer (or `NULL`); `INVALID` returns `422`; unknown task returns `404` | FastAPI enum validation rejects invalid values with `422` |
| INV-1, E02-REQ-09 | Progress inference under cloud spend cap | Monthly Gemini spend already `>= AI_MONTHLY_SPEND_CAP_USD` (and no `LOCAL_LLM_URL`) | Gemini progress call is skipped (returns `"no_change"`), comment is still saved, task status unchanged, no autonomous group send | Reuse `ai_service` spend-cap guard and once-per-month Saved Messages alert |

</frozen-after-approval>

## Code Map

- `backend/database.py` -- `Task` ORM model (L57–80). Add `status_updated_at = Column(DateTime, nullable=True)` and a `Task.apply_status_event(new_status: str, event_time: datetime.datetime) -> bool` helper (naive UTC latest-event-wins) usable by both `routers/tasks.py` and `services/telegram_service.py` under `AD-1`.
- `backend/alembic/versions/0007_task_status_updated_at.py` -- New idempotent Alembic migration (`down_revision = "0006_ai_monthly_spend"`) adding/dropping nullable `status_updated_at` (`sa.DateTime()`) on `tasks`.
- `backend/schemas.py` -- Add `TaskStatus(str, Enum)` (`PENDING`, `DONE`) and optional `status_updated_at: Optional[datetime] = None` on `TaskResponse` (L44–59).
- `backend/routers/tasks.py` -- Update `update_task_status` (`PUT /{task_id}/status`, L292–301) to validate `status: schemas.TaskStatus` (returning `422` on invalid values) and apply `task.apply_status_event(status.value, datetime.datetime.utcnow())`; expose `status_updated_at` in `read_tasks` (L96–113).
- `backend/services/ai_service.py` -- Add `ProgressInferenceResult` Pydantic v2 model (`progress: Literal["done", "not_done", "no_change"]`), `_parse_progress_result()`, and `async def infer_task_progress(reply_text: str, tasks: List[Dict[str, Any]], source_message_text: str = "") -> str` reusing `get_ai_config()`, Local LLM (`$0`), Gemini REST + retry + spend tracking/cap + `_notify_spend_cap_reached()`.
- `backend/services/telegram_service.py` -- Add helper `_handle_reply_progress(original_msg, comment_text, reply_sent_at)` that loads linked `Task` rows for `original_msg.id`, calls `ai_service.infer_task_progress(...)` when tasks exist, and updates each task via `apply_status_event` using `_to_naive_utc(reply_sent_at) or datetime.datetime.utcnow()`. Call it from reply branches in both `ingest_message` (L343–353) and `ingest_message_buffered` (L688–701) after `save_comment`.
- `backend/tests/test_e02_story_3_2.py` -- Offline tests covering all I/O matrix rows, Alembic migration `0007`, and `INV-1` AST check.

## Tasks & Acceptance

**Execution:**
- [x] `backend/database.py` & `backend/alembic/versions/0007_task_status_updated_at.py` -- Add `Task.status_updated_at` (`DateTime`, nullable), `Task.apply_status_event(new_status, event_time)` naive-UTC latest-event-wins helper, and idempotent Alembic migration `0007` -- Persists UTC status event time across SQLite and PostgreSQL (`E02-REQ-11`, `AD-11`).
- [x] `backend/schemas.py` & `backend/routers/tasks.py` -- Add `TaskStatus` (`PENDING | DONE`), validate `status: schemas.TaskStatus` on `PUT /api/tasks/{task_id}/status`, apply latest-event-wins UTC `status_updated_at`, and include `status_updated_at` in `TaskResponse` -- Enforces `AD-8` enum validation and `AD-11` on owner updates (`E02-REQ-13`).
- [x] `backend/services/ai_service.py` -- Add Pydantic v2 `ProgressInferenceResult` (`done | not_done | no_change`), `_parse_progress_result()`, and `infer_task_progress()` reusing `get_ai_config()`, Local LLM `$0` path, and Gemini spend-cap enforcement -- Classifies reply progress safely and logs/skips malformed output (`E02-REQ-09`, `E02-REQ-10`).
- [x] `backend/services/telegram_service.py` -- Wire `_handle_reply_progress()` into reply branches of `ingest_message` and `ingest_message_buffered` so replies to task-linked messages save the comment, classify progress, and apply `DONE`/`PENDING` only when reply UTC date `> status_updated_at` -- Satisfies `E02-REQ-09`, `E02-REQ-12`, `E02-REQ-14`, `AD-4`, and `INV-1`.
- [x] `backend/tests/test_e02_story_3_2.py` -- Add offline tests covering every I/O Matrix row, Alembic migration `0007` idempotency, spend-cap interaction, and `INV-1` AST verification -- Proves `E02-REQ-09..14` and `INV-1`.

**Acceptance Criteria:**
- E02-REQ-09, E02-REQ-10 (OKR-3): WHEN a Telegram reply targets a stored message linked to tasks, `telegram_service` shall save the comment and invoke `ai_service.infer_task_progress` validated by Pydantic v2 (`done | not_done | no_change`), leaving task status unchanged and logging any error on malformed output or `no_change`.
- E02-REQ-11: WHEN Alembic upgrades to `head`, `tasks` shall have a nullable UTC `status_updated_at` column compatible with SQLite and PostgreSQL.
- E02-REQ-12, E02-REQ-14 (OKR-3, AD-11): WHEN a reply (live or backfilled) infers `done` or `not_done`, `telegram_service` shall update `tasks.status` and `status_updated_at` only if the reply's normalized naive-UTC date is strictly later than `tasks.status_updated_at` (or `status_updated_at IS NULL`), while always preserving the saved comment.
- E02-REQ-13 (OKR-3, AD-8, AD-11): WHEN the owner calls `PUT /api/tasks/{task_id}/status`, the router shall accept only `PENDING` or `DONE` (returning `422` otherwise) and update `status` and UTC `status_updated_at` only if the request's UTC time is later than `status_updated_at`.
- INV-1: WHEN reply progress inference runs, no new Telethon send call shall be introduced anywhere in `backend/`.

## Implementation Notes

- Implemented `Task.status_updated_at` + `Task.apply_status_event()` + Alembic `0007_task_status_updated_at`, `TaskStatus` enum validation and latest-event-wins on `PUT /api/tasks/{task_id}/status`, Pydantic v2 `ProgressInferenceResult` + `infer_task_progress()` reusing Story 3.1 config & spend cap, and reply progress wiring in `ingest_message`, `ingest_message_buffered`, and `process_session_messages`.
- Addressed the `quick` review finding by preserving reply UTC `created_at` in `save_comment()` and replaying `_handle_reply_progress()` for saved comments on newly created tasks after Method C session flush.
- Verified with `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests -v`: 155 passed, 0 failed.

## Plan Change Log

## Review Triage Log

### Pass 1 (`quick` lens)
- Verdicts: `high`: 1, `medium`: 0, `low`: 0, `false`: 0, `maybe-false`: 0

| Finding | Verdict | Route | Evidence |
|---|---|---|---|
| `backend/services/telegram_service.py` (`ingest_message_buffered`, `_handle_reply_progress`, `process_session_messages`): live replies sent during the Method C session debounce window skip progress inference because `Task` rows are not created until `flush_chat_session` | `high` | `patch` | Verified at L760–774 and L639–660: replies during debounce find `original_msg` in `messages` before tasks exist, so `_handle_reply_progress` sees `linked_tasks == []` and `process_session_messages` never re-evaluates saved comments after creating tasks. Patched by preserving reply UTC `created_at` in `save_comment` and re-running `_handle_reply_progress` for existing comments on source messages whose tasks are newly created in `process_session_messages`. |

## Design Notes

- **Naive UTC normalization (`AD-11`):** Match existing `TelegramMessage.created_at` and `_to_naive_utc` in `telegram_service.py`: convert any tz-aware `datetime` via `.astimezone(datetime.timezone.utc).replace(tzinfo=None)` inside `Task.apply_status_event`. Strict `event_time > current` (when `current is not None`) guarantees equal or older backfilled replies never overwrite a newer owner change (`E02-REQ-14`).
- **Progress inference contract (`E02-REQ-09`, `E02-REQ-10`):** Prompt Local LLM / Gemini to return `{"progress": "done" | "not_done" | "no_change"}` (with Gemini `responseSchema` enum). Normalize case/whitespace in `ProgressInferenceResult`; on `ValidationError`, `JSONDecodeError`, HTTP/network failure, or spend-cap skip, log a warning/error and return `"no_change"` so callers never crash.
- **Reply progress flow (`AD-4`):** In both `ingest_message` and `ingest_message_buffered`, after `save_comment(original_msg.id, comment_text)` and `mark_messages_processed([db_message.id])`, call `_handle_reply_progress(original_msg, comment_text, getattr(message, "date", None))` — skipping AI inference entirely when `original_msg` has no linked `Task` rows or `comment_text` is blank.

## Verification

**Commands:**
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests/test_e02_story_3_2.py backend/tests/test_e02_story_3_1.py backend/tests/test_telegram_backfill.py backend/tests/test_telegram_health_and_relogin.py -v` -- expected: all targeted tests pass, including AST `INV-1` and migration `0007`.
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests -v` -- expected: full offline backend test suite passes with 0 failures.
