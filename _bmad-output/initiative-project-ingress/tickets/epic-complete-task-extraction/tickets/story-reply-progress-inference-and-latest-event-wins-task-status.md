---
id: 2
type: story
title: "Reply progress inference and latest-event-wins task status"
parent: epic-complete-task-extraction
covers: [E02-REQ-09, E02-REQ-10, E02-REQ-11, E02-REQ-12, E02-REQ-13, E02-REQ-14]
okrs: [OKR-3]
invariants: [INV-1]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [1, "2.1"]
refined: true
hitl: false
risk: medium
---

# Reply progress inference and latest-event-wins task status

## Description

Telegram replies to task messages infer progress (`done`, `not_done`, `no_change`) with Pydantic validation and update task status only when their UTC message date is later than `status_updated_at`, enforcing the same latest-event-wins rule (`AD-11`) and `PENDING | DONE` validation (`AD-8`) on owner updates.

## Requirements

- **E02-REQ-09 (OKR-3) — Infer progress from Telegram replies:** WHEN a reply targets a message linked to tasks, `telegram_service` shall save the comment and call `ai_service` to classify progress (`done`, `not_done`, `no_change`).
- **E02-REQ-10 — Validate progress classification with Pydantic:** IF progress inference returns malformed output or `no_change`, THEN `ai_service` shall log any error and leave task status unchanged.
- **E02-REQ-11 — Persist UTC status event time:** The database shall store UTC `status_updated_at` on `tasks` via an Alembic migration.
- **E02-REQ-12 (OKR-3) — Latest-event-wins on reply updates:** WHEN a reply infers `done` or `not_done`, `telegram_service` shall apply the status only if the reply's UTC date is later than `status_updated_at`.
- **E02-REQ-13 (OKR-3) — Latest-event-wins on owner updates:** WHEN the owner calls `PUT /api/tasks/{task_id}/status`, the router shall validate `PENDING | DONE` and update `status` and UTC `status_updated_at` if newer.
- **E02-REQ-14 — Preserve status on stale backfilled replies:** IF a backfilled reply's UTC date is older than or equal to `status_updated_at`, THEN the listener shall store the comment without changing `tasks.status`.

## Invariants & Boundaries

- Binding invariants: `INV-1` (no autonomous Telegram messages sent during progress inference); `AD-4` (replies become comments, never duplicate tasks); `AD-11` (all status event times normalized to UTC).
- Must not change: Story 3.1 Pydantic task extraction and \$10/month cloud spend cap (progress inference reuses the same configured LLM provider and spend-cap guard); dashboard UI screens (belong to `epic-task-tracking-dashboard`).
- Out: dashboard filtering/comment-author UI changes (`epic-task-tracking-dashboard`).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E02-REQ-09, 10 | Reply ("xong rồi" / "chưa xong" / unrelated / malformed AI JSON) targeting a task's source message | Comment is saved; `done` → `DONE`, `not_done` → `PENDING`, `no_change` or malformed output leaves status unchanged and logs error without crashing | Automated backend tests |
| E02-REQ-11 | Alembic upgrade to `head` on SQLite and PostgreSQL schema | `tasks` table has `status_updated_at` column compatible with both engines | Automated migration test |
| E02-REQ-12, 14 (OKR-3) | Owner sets `DONE` at T2; backfilled reply says `not_done` at T1 (< T2); later reply says `not_done` at T3 (> T2) | T1 reply saves comment and preserves `DONE` (`status_updated_at = T2`); T3 reply updates status to `PENDING` (`status_updated_at = T3`) | Automated backend tests |
| E02-REQ-13 (AD-8) | `PUT /api/tasks/{id}/status` with `DONE`, `PENDING`, and invalid string `"INVALID"` | `DONE`/`PENDING` return `200` and stamp UTC `status_updated_at`; invalid status returns `422` | Automated API tests |

Verify: Run offline backend tests confirming reply progress inference moves tasks between `PENDING` and `DONE`, stale backfilled replies cannot overwrite a newer owner status change, and invalid status values are rejected with `422`.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-complete-task-extraction/epic-complete-task-extraction.md, sections Requirements, Done when
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-4, AD-5, AD-8, AD-11)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section 2. Model

## Notes

- Assumption: normalize both `tasks.status_updated_at` and Telegram `message.date` to naive UTC (matching `_to_naive_utc` and existing `DateTime` columns in `backend/database.py`) so SQLite and PostgreSQL comparisons never hit tz-aware/naive `TypeError`.
