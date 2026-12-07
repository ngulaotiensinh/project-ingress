---
type: epic
title: "Complete task extraction"
parent: initiative-project-ingress
covers: [E02, CAP-4, CAP-5]
okrs: [OKR-1, OKR-2, OKR-3]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [epic-reliable-ingestion]
refined: true
status: done
risk: medium
---

# Complete task extraction

## Description

Every work item mentioned in the target groups becomes a Pydantic-validated task linked to its message using the configured Local LLM and Gemini providers under a \$10/month cloud spend cap. Replies infer task progress, and the status update with the latest UTC event time wins ([PRD](../../prd-project-ingress/prd-project-ingress.md#e02-complete-task-extraction); spine AD-4, AD-5, AD-8, AD-11, AI boundaries).

## Outcome

The owner finds every real work item from the groups as a validated task with accurate progress, at least at Passable on OKR-1, OKR-2 and OKR-3, while paid cloud AI spend never exceeds \$10/month.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Task recall: share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | 1 |
| OKR-2 | Task precision: share of tasks on the dashboard that are real work items | Unknown | 70% | 85% | 95% | Same weekly sample | 1 |
| OKR-3 | Progress accuracy: share of open tasks whose status matches reality | Unknown | 70% | 85% | 95% | Same weekly sample | 2 |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

AD-1, AD-2, AD-4, AD-5, AD-8, AD-9, and AD-11 in the [spine](../../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md#invariants--rules) bind this epic.

## Requirements

Validated task extraction, config model, Method C recovery, and monthly AI spend cap (CAP-4, AD-4, AD-5, OKR-1, OKR-2):

- **E02-REQ-01 (OKR-1, OKR-2) — Validate extracted tasks with Pydantic:** WHEN AI extraction returns single-message or session output, `ai_service` shall validate it with Pydantic models before persisting.
- **E02-REQ-02 — Skip malformed AI output safely:** IF AI output fails JSON parsing or Pydantic validation, THEN `ai_service` shall log the error, skip the malformed item, and keep running.
- **E02-REQ-03 (OKR-1) — Link every task to its source message:** WHEN `telegram_service` persists an extracted task, it shall link `tasks.message_id` to the stored source row in `messages`.
- **E02-REQ-04 — Config-driven LLM provider and model:** `ai_service` shall read model and endpoint settings (`GEMINI_MODEL`, `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL`) from environment config rather than code literals.
- **E02-REQ-05 — Recover unextracted Method C messages on startup:** WHEN the listener starts, it shall flush stored non-reply group messages with `ai_processed_at IS NULL` through Method C extraction.
- **E02-REQ-06 — Track monthly cloud AI spend:** WHEN `ai_service` completes a paid Gemini request, it shall record estimated UTC monthly USD spend in the database (`$0` for local LLM).
- **E02-REQ-07 — Enforce \$10 monthly spend cap:** IF current UTC month cloud AI spend reaches `AI_MONTHLY_SPEND_CAP_USD` (default `10.0`), THEN `ai_service` shall skip cloud AI calls while messages stay stored.
- **E02-REQ-08 (INV-1) — Alert Saved Messages on spend cap:** WHEN monthly cloud AI spend first reaches the cap in a month, the app shall send one alert via `send_saved_messages_alert`.

Reply progress inference and latest-event-wins task status (CAP-5, AD-5, AD-8, AD-11, OKR-3):

- **E02-REQ-09 (OKR-3) — Infer progress from Telegram replies:** WHEN a reply targets a message linked to tasks, `telegram_service` shall save the comment and call `ai_service` to classify progress (`done`, `not_done`, `no_change`).
- **E02-REQ-10 — Validate progress classification with Pydantic:** IF progress inference returns malformed output or `no_change`, THEN `ai_service` shall log any error and leave task status unchanged.
- **E02-REQ-11 — Persist UTC status event time:** The database shall store UTC `status_updated_at` on `tasks` via an Alembic migration.
- **E02-REQ-12 (OKR-3) — Latest-event-wins on reply updates:** WHEN a reply infers `done` or `not_done`, `telegram_service` shall apply the status only if the reply's UTC date is later than `status_updated_at`.
- **E02-REQ-13 (OKR-3) — Latest-event-wins on owner updates:** WHEN the owner calls `PUT /api/tasks/{task_id}/status`, the router shall validate `PENDING | DONE` and update `status` and UTC `status_updated_at` if newer.
- **E02-REQ-14 — Preserve status on stale backfilled replies:** IF a backfilled reply's UTC date is older than or equal to `status_updated_at`, THEN the listener shall store the comment without changing `tasks.status`.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **1** | Validated task extraction, config model, and monthly AI spend cap | E02-REQ-01..08 | INV-1 | OKR-1, OKR-2 |
| **2** | Reply progress inference and latest-event-wins task status | E02-REQ-09..14 | INV-1 | OKR-3 |

## Done when

- The weekly sample reaches at least 80% recall (OKR-1), 70% precision (OKR-2) and 70% progress accuracy (OKR-3).
- Malformed AI output is logged and skipped, and the listener keeps running (AD-5).
- Unprocessed Method C messages (`ai_processed_at IS NULL`) recover automatically after a restart.
- A backfilled reply older than the owner's last change does not override that change (AD-11).
- Local LLM and Gemini model names come from env config, and a \$10/month cloud spend cap with Saved Messages alert is enforced.

## Boundaries

- Non-goal: the dashboard screens and comment author UI belong to `epic-task-tracking-dashboard`.
- Non-goal: OpenAI SDK migration is out of scope — the app keeps its existing Local LLM + Gemini stack.
- Touch point: Local LLM (`LOCAL_LLM_URL`) and Google Gemini REST API (`GEMINI_API_KEY`) — extraction and progress inference; owner: this epic.
- Touch point: `PUT /api/tasks/{task_id}/status` in `backend/routers/tasks.py` — this epic adds enum validation (`AD-8`) and UTC `status_updated_at` (`AD-11`); dashboard UI stays in `epic-task-tracking-dashboard`.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E02)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E02)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections AI and probabilistic boundaries, Invariants & Rules (AD-4, AD-5, AD-8, AD-9, AD-11), Capability map
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section 2. Model, section 3. Architecture
- code — backend/services/ai_service.py, backend/services/telegram_service.py, backend/database.py, backend/routers/tasks.py, backend/requirements.txt

## Notes

- Saved from the PRD: track every work item in the groups, whoever assigns it and whoever it is assigned to.
- Saved from the PRD: progress comes from replies ("xong rồi"); the latest update wins over the owner's.
- Saved from the owner (2026-12-04): volume is about 260 messages a day across 70 active groups (PRD OQ-3); size the monthly AI spend cap from it.
- Source conflict (2026-12-07): `backend/services/ai_service.py` uses Local LLM (`LOCAL_LLM_URL`) + Google Gemini REST API (`GEMINI_API_KEY`, `GEMINI_MODEL`) rather than the OpenAI SDK named in the earlier PRD/spine.
- Source conflict (2026-12-07): live ingestion uses Method C conversation-session batching (`ingest_message_buffered` + `extract_tasks_from_session`) rather than strictly per-message extraction in AD-4, leaving buffered messages unprocessed on restart.
- Decision (2026-12-07): owner chose to keep Local LLM + Gemini (no OpenAI SDK migration) and keep Method C session extraction while adding startup recovery for `ai_processed_at IS NULL` and Pydantic validation across both paths.
- Decision (2026-12-07): PRD OQ-4 settled — monthly cloud AI spend cap defaults to \$10/month (`AI_MONTHLY_SPEND_CAP_USD=10.0`); local LLM calls count as \$0; hitting the cap skips cloud calls and alerts Saved Messages once per month.
- Decision (2026-12-07): no epic PRD, UX companion, or architecture companion needed at personal stakes; sliced into two sequential stories (`after = [1]`) sharing `ai_service.py` and `telegram_service.py`.
- Decision (2026-12-07): owner closed Epic 3 (`done`) after verifying all 14 requirements, `INV-1`, migrations `0006`/`0007`, and 155/155 offline backend tests; weekly live OKR sampling (OKR-1/2/3) deferred to post-deploy verification.
