---
id: 1
type: story
title: "Validated task extraction, config model, and monthly AI spend cap"
parent: epic-complete-task-extraction
covers: [E02-REQ-01, E02-REQ-02, E02-REQ-03, E02-REQ-04, E02-REQ-05, E02-REQ-06, E02-REQ-07, E02-REQ-08]
okrs: [OKR-1, OKR-2]
invariants: [INV-1]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: ["2.1"]
refined: true
hitl: false
risk: medium
---

# Validated task extraction, config model, and monthly AI spend cap

## Description

Task extraction validates single-message and Method C session outputs with Pydantic, recovers unextracted Method C messages on startup, reads Local LLM and Gemini models from environment config, and enforces a \$10/month cloud AI spend cap with a Saved Messages alert (`INV-1`).

## Requirements

- **E02-REQ-01 (OKR-1, OKR-2) — Validate extracted tasks with Pydantic:** WHEN AI extraction returns single-message or session output, `ai_service` shall validate it with Pydantic models before persisting.
- **E02-REQ-02 — Skip malformed AI output safely:** IF AI output fails JSON parsing or Pydantic validation, THEN `ai_service` shall log the error, skip the malformed item, and keep running.
- **E02-REQ-03 (OKR-1) — Link every task to its source message:** WHEN `telegram_service` persists an extracted task, it shall link `tasks.message_id` to the stored source row in `messages`.
- **E02-REQ-04 — Config-driven LLM provider and model:** `ai_service` shall read model and endpoint settings (`GEMINI_MODEL`, `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL`) from environment config rather than code literals.
- **E02-REQ-05 — Recover unextracted Method C messages on startup:** WHEN the listener starts, it shall flush stored non-reply group messages with `ai_processed_at IS NULL` through Method C extraction.
- **E02-REQ-06 — Track monthly cloud AI spend:** WHEN `ai_service` completes a paid Gemini request, it shall record estimated UTC monthly USD spend in the database (`$0` for local LLM).
- **E02-REQ-07 — Enforce \$10 monthly spend cap:** IF current UTC month cloud AI spend reaches `AI_MONTHLY_SPEND_CAP_USD` (default `10.0`), THEN `ai_service` shall skip cloud AI calls while messages stay stored.
- **E02-REQ-08 (INV-1) — Alert Saved Messages on spend cap:** WHEN monthly cloud AI spend first reaches the cap in a month, the app shall send one alert via `send_saved_messages_alert`.

## Invariants & Boundaries

- Binding invariants: `INV-1` (spend-cap alert must use `telegram_service.send_saved_messages_alert`, keeping it the sole Telethon send call targeting `"me"`).
- Must not change: `AD-4` ingestion order (persist message and attachments before AI extraction); Story 2.1 groups-only filtering and checkpoint backfill; Story 2.2 heartbeat and dashboard re-login.
- Out: reply progress inference and `status_updated_at` latest-event-wins belong to Story 3.2; OpenAI SDK migration is out of scope (owner chose Local LLM + Gemini).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E02-REQ-01, 02 | Valid vs malformed JSON / invalid due_date / missing title in single-message and Method C responses | Valid items pass Pydantic and persist; malformed items are logged and skipped without raising or crashing listener | Automated backend tests |
| E02-REQ-03 | Extracted task persisted via single-message or Method C session flush | `tasks.message_id` points to a stored `messages.id` row | Automated backend tests |
| E02-REQ-04 | Env vars `GEMINI_MODEL`, `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL` set to custom values | Requests use configured model/URL values rather than hardcoded literals | Automated backend tests |
| E02-REQ-05 | Stored non-reply group messages with `ai_processed_at IS NULL` before listener start | Startup recovery flushes them through Method C extraction and stamps `ai_processed_at` | Automated backend tests |
| E02-REQ-06, 07, 08 (INV-1) | Paid Gemini call vs local LLM call; spend reaches `AI_MONTHLY_SPEND_CAP_USD` (default `10.0`) | Gemini increments UTC monthly USD spend; local LLM records `$0`; at cap, Gemini calls are skipped, raw messages still save, and `send_saved_messages_alert` fires once that month | Automated backend + AST `INV-1` tests |

Verify: Run offline backend tests confirming Pydantic validation skips malformed AI output safely, unprocessed Method C messages recover on startup, model settings come from env, and hitting the \$10/month cloud cap pauses Gemini calls while alerting Saved Messages once.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-complete-task-extraction/epic-complete-task-extraction.md, sections Requirements, Done when
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-4, AD-5, AD-9)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section 3. Architecture

## Notes

- Decision (2026-12-07): keep Local LLM + Gemini stack and Method C session batching with startup recovery for `ai_processed_at IS NULL`.
- Decision (2026-12-07): default monthly cloud AI spend cap is \$10/month (`AI_MONTHLY_SPEND_CAP_USD=10.0`); local LLM calls are \$0 and unaffected by the cloud cap.
