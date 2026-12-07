---
id: 1
type: story
title: "Groups-only idempotent capture and checkpoint backfill"
parent: epic-reliable-ingestion
covers: [E01-REQ-01, E01-REQ-02, E01-REQ-03, E01-REQ-04, E01-REQ-05, E01-REQ-06, E01-REQ-07, E01-REQ-08, E01-REQ-09]
okrs: [OKR-1]
invariants: [INV-1]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: ["1.2"]
refined: true
hitl: false
risk: high
---

# Groups-only idempotent capture and checkpoint backfill

## Description

The listener captures messages exclusively from Telegram groups and supergroups (never private or bot chats), enforces database-level deduplication on `(chat_id, telegram_id)`, and backfills each group from its highest stored message on start and on reconnect.

## Requirements

- **E01-REQ-01 — Groups only:** WHEN a Telegram message arrives, the listener shall accept messages only from groups and supergroups.
- **E01-REQ-02 — Exclude private and bot chats:** IF a chat is a private conversation, a bot chat, or a broadcast channel, THEN the listener shall ignore its messages.
- **E01-REQ-03 — Auto-include new groups:** WHILE `TARGET_GROUPS` is empty, the listener shall read every group and supergroup the owner belongs to, including newly joined groups.
- **E01-REQ-04 — Explicit group filter:** WHILE `TARGET_GROUPS` is non-empty, the listener shall read only groups whose ID or username matches `TARGET_GROUPS`.
- **E01-REQ-05 — Database deduplication:** The database shall enforce a unique constraint on `(chat_id, telegram_id)` in `messages` via an Alembic migration.
- **E01-REQ-06 — Skip duplicates safely:** IF the listener inserts a `(chat_id, telegram_id)` already in `messages`, THEN the listener shall skip it without error.
- **E01-REQ-07 (OKR-1) — Per-group read checkpoint:** WHEN the listener starts or reconnects, it shall read each target group's messages after its highest stored `telegram_id`, oldest first.
- **E01-REQ-08 — Initial window fallback:** IF a target group has no stored messages yet, THEN backfill shall read the last `TELEGRAM_BACKFILL_DAYS` days, oldest first.
- **E01-REQ-09 — Reconnect backfill:** WHEN the listener reconnects after an outage or re-login within the same process, it shall run checkpoint backfill again.

## Invariants & Boundaries

- Binding invariants: `INV-1` (no autonomous messages — this story adds no Telegram send call).
- Must not change: `AD-4` pipeline order (messages stored before extraction; replies stay linked to parent messages), existing attachment/session-extraction behavior, and Story 1.1/1.2 auth & hosting tests.
- Out: heartbeat loop, dashboard red banner, Saved Messages alert helper, and dashboard re-login belong to Story 2.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E01-REQ-01, 02, 03 | `TARGET_GROUPS` empty; live and backfilled messages from a group, a supergroup, a DM, a bot, and a broadcast channel | Only group and supergroup messages are stored; DM, bot, and broadcast channel messages are ignored | Automated tests in `backend/tests/test_telegram_backfill.py` |
| E01-REQ-04 | `TARGET_GROUPS` set to one group ID/username; messages in two groups | Only the configured group's messages are stored | Automated test |
| E01-REQ-05, 06 | Run Alembic migration to `head`; insert duplicate `(chat_id, telegram_id)` via DB and via listener | Unique constraint rejects raw duplicate; listener skips duplicate cleanly without error or duplicate tasks | Automated migration & ingestion tests |
| E01-REQ-07 (OKR-1) | Group already has stored message `telegram_id=100`; newer messages `101`, `102` exist on Telegram | Backfill fetches only `min_id=100` (`101` then `102`) oldest-first | Automated backfill test |
| E01-REQ-08 | Newly joined group with 0 stored messages; `TELEGRAM_BACKFILL_DAYS=7` | Backfill falls back to the 7-day window oldest-first | Automated backfill test |
| E01-REQ-09 | Listener connects, completes backfill, disconnects, and calls `_on_connected()` again in same process | Second connection runs checkpoint backfill again without being blocked by stale `_backfill_task` | Automated reconnect test |

Verify: Run the offline backend test suite: private/bot/channel messages are never stored even when `TARGET_GROUPS` is empty, Alembic creates the unique `(chat_id, telegram_id)` constraint, and both startup and reconnect backfill each group from its highest stored message oldest-first.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-reliable-ingestion/epic-reliable-ingestion.md, sections Requirements, Done when
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-4, AD-10)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (5)

## Notes

- Assumption: per-group checkpoint is computed directly as `MAX(telegram_id)` per `chat_id` from `messages` (no extra table needed unless an empty-group cursor is required).
- Assumption: the Alembic migration deduplicates any pre-existing duplicate `(chat_id, telegram_id)` rows before creating the unique constraint so upgrading existing Postgres databases succeeds cleanly.
