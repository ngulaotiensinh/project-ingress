---
title: 'Validated task extraction, config model, and monthly AI spend cap'
type: feature
ticket: 1
created: '2026-12-07'
status: built
baseline_revision: '6364179fcb8cd5b32d0c6970e68568341e5d9040'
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

**Traces:** E02-REQ-01, E02-REQ-02, E02-REQ-03, E02-REQ-04, E02-REQ-05, E02-REQ-06, E02-REQ-07, E02-REQ-08, INV-1, OKR-1, OKR-2

**Problem:** `ai_service` parses single-message and Method C session outputs with ad-hoc dict logic instead of Pydantic validation, unextracted Method C messages (`ai_processed_at IS NULL`) are stranded across listener restarts, and paid Gemini calls have no monthly spend tracking, cap enforcement, or Saved Messages alert.

**Approach:** Add Pydantic v2 validation models to `ai_service` (skipping malformed items safely), ensure all LLM model/endpoint settings come from environment config, link every persisted task to its source `messages.id`, recover unextracted non-reply group messages on listener startup via Method C, and track UTC monthly cloud AI spend in PostgreSQL/SQLite with a configurable \$10/month cap (`AI_MONTHLY_SPEND_CAP_USD`) that skips cloud calls and alerts Saved Messages once per month via `send_saved_messages_alert`.

## Boundaries & Constraints

**Always:**
- `INV-1`: Spend-cap alert must call `telegram_service.send_saved_messages_alert` exclusively; it remains the sole Telethon send call targeting `"me"` across `backend/`.
- Preserve `AD-4` ingestion order (persist message and attachments before reply handling or AI extraction).
- Preserve Story 2.1 groups-only filtering (`_is_group_chat`, `_is_target`), deduplication (`UniqueConstraint(chat_id, telegram_id)`), and checkpoint backfill.
- Preserve Story 2.2 heartbeat loop, `telegram_state`, and dashboard re-login endpoints.
- Local LLM calls record `\$0` spend and remain unaffected when the cloud AI spend cap is reached.

**Never:**
- Do not implement reply progress inference or `status_updated_at` latest-event-wins (belongs to Story 3.2).
- Do not migrate to the OpenAI SDK (keep existing Local LLM + Google Gemini REST stack).
- Do not add any new Telethon send/forward/read-acknowledge calls anywhere in `backend/`.
- Do not fail or crash the listener on malformed AI JSON, invalid fields, or spend-cap exhaustion.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|---|
| E02-REQ-01, E02-REQ-02 | Valid & malformed single-message AI output | JSON with valid task + item missing `title` or invalid `due_date` (e.g. `"tomorrow"`) | Valid task passes Pydantic and persists; malformed item (or unparseable JSON) is logged and skipped; listener keeps running | Log warning/error, skip bad item/response, return valid items or `[]` |
| E02-REQ-01, E02-REQ-02 | Valid & malformed Method C session output | JSON with valid `create`/`update` actions + malformed item (invalid `source_msg_idx`, missing `title`, bad `due_date`) | Valid actions pass Pydantic and apply; malformed actions are logged and skipped without crashing | Log warning/error, skip bad action; return `None` only on transport/unparseable failure |
| E02-REQ-03 | Task persisted from single-message or Method C | Extracted task saved via `save_tasks` or `apply_session_actions` | `tasks.message_id` equals the stored `messages.id` row | Skip persisting task if no valid source `message_id` |
| E02-REQ-04 | Custom LLM env config | `GEMINI_MODEL`, `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL` set in env | Outbound HTTP requests use exact env values instead of hardcoded literals | Fall back to defaults only when env vars are unset/blank |
| E02-REQ-05 | Startup recovery of unextracted messages | Stored non-reply group messages with `ai_processed_at IS NULL` present before listener starts | Startup recovery groups them per chat, flushes via Method C `process_session_messages`, persists tasks linked to `message_id`, and stamps `ai_processed_at` | If extraction fails or cap is hit, leave `ai_processed_at` as `NULL` and keep listener running |
| E02-REQ-06 | Paid Gemini vs Local LLM spend tracking | Successful Gemini response (with or without `usageMetadata`) vs Local LLM response | Gemini increments current UTC `YYYY-MM` row in `ai_monthly_spend`; Local LLM adds `\$0` | Never crash extraction if usage metadata is missing (fallback char-based estimate) |
| E02-REQ-07, E02-REQ-08, INV-1 | Cloud spend reaches `AI_MONTHLY_SPEND_CAP_USD` (default `10.0`) | Monthly UTC spend `>= cap` before or after a Gemini call | Subsequent Gemini calls are skipped (`[]` / `None`), raw messages remain stored in `messages`, and `send_saved_messages_alert` fires exactly once for that UTC month | Alert failure is logged and never blocks message storage; cap resets automatically on next UTC month |

</frozen-after-approval>

## Code Map

- `backend/database.py` -- ORM models (`TelegramMessage` L23-41 with `ai_processed_at`, `Task` L57-80 with `message_id`). Add `AIMonthlySpend` (`ai_monthly_spend`) table keyed by UTC `year_month` (`YYYY-MM`).
- `backend/alembic/versions/0006_ai_monthly_spend.py` -- New Alembic migration (`down_revision = "0005_unique_message_chat_telegram_id"`) creating `ai_monthly_spend` idempotently.
- `backend/services/ai_service.py` -- Single-message (`extract_tasks`, `_parse_json_tasks`, `_extract_with_local_llm`) and Method C (`extract_tasks_from_session`, `_parse_session_actions`). Add Pydantic v2 validation models, config helper reading `GEMINI_MODEL`/`LOCAL_LLM_URL`/`LOCAL_LLM_MODEL`/`AI_MONTHLY_SPEND_CAP_USD`, monthly spend DB tracking, cap enforcement, and lazy call to `telegram_service.send_saved_messages_alert`.
- `backend/services/telegram_service.py` -- Reuse `send_saved_messages_alert(message: str)` (L75-89, sole Telethon send call). Add `recover_unprocessed_messages()` for `ai_processed_at IS NULL` non-reply group messages, call it from `_on_connected()` (L833-840), and ensure `ingest_message` (L302-366) stamps `ai_processed_at` on handled replies/skipped/processed messages while leaving failed/cap-skipped ones `NULL`.
- `.env.example` -- Document `AI_MONTHLY_SPEND_CAP_USD=10.0` alongside existing `LOCAL_LLM_*` and `GEMINI_*` settings.
- `backend/tests/test_ai_service.py`, `backend/tests/test_session_extraction.py`, `backend/tests/test_telegram_health_and_relogin.py` -- Existing unit & AST `INV-1` test suites (keep green); add `backend/tests/test_e02_story_3_1.py` covering all I/O matrix cases and `INV-1`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/database.py` & `backend/alembic/versions/0006_ai_monthly_spend.py` -- Add `AIMonthlySpend` ORM model (`year_month` PK, `input_tokens`, `output_tokens`, `estimated_cost_usd`, `cap_alert_sent_at`, `updated_at`) and idempotent Alembic migration `0006` -- Persists UTC monthly cloud AI spend and once-per-month alert state across restarts.
- [x] `backend/services/ai_service.py` -- Add Pydantic v2 schemas for single-message tasks (`ExtractedTask`, strict `YYYY-MM-DD` or `None` `due_date`) and Method C actions (`SessionCreateAction`, `SessionUpdateAction`), validate items individually while logging/skipping malformed ones, centralize env config reads (`GEMINI_MODEL`, `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL`, `AI_MONTHLY_SPEND_CAP_USD`), record Gemini spend (`$0` for local LLM), skip Gemini when monthly spend `>= cap`, and trigger one `send_saved_messages_alert` per month -- Satisfies E02-REQ-01, 02, 04, 06, 07, 08 and INV-1.
- [x] `backend/services/telegram_service.py` -- Add `recover_unprocessed_messages()` to flush stored non-reply group messages with `ai_processed_at IS NULL` via Method C (`split_messages_into_sessions` + `process_session_messages`), trigger it on listener startup in `_on_connected()`, ensure `ingest_message` stamps `ai_processed_at` on replies/skipped/extracted messages and links `tasks.message_id` cleanly -- Satisfies E02-REQ-03 and E02-REQ-05 without altering AD-4, Story 2.1, or Story 2.2.
- [x] `.env.example` -- Document `AI_MONTHLY_SPEND_CAP_USD=10.0` (and optional pricing rate env vars) -- Keeps operator configuration explicit.
- [x] `backend/tests/test_e02_story_3_1.py` -- Add offline automated tests covering every row of the I/O & Edge-Case Matrix plus Alembic migration `0006` upgrade and `INV-1` AST verification -- Proves E02-REQ-01..08 and INV-1 without network access.

**Acceptance Criteria:**
- E02-REQ-01, E02-REQ-02 (OKR-1, OKR-2): WHEN AI extraction returns valid or malformed single-message or Method C output, `ai_service` shall validate each item with Pydantic v2, persist only valid items, log and skip malformed items, and never raise unhandled exceptions into the listener.
- E02-REQ-03 (OKR-1): WHEN `telegram_service` persists any extracted task (single-message or Method C), the stored row shall have `tasks.message_id` set to an existing `messages.id`.
- E02-REQ-04: WHEN `GEMINI_MODEL`, `LOCAL_LLM_URL`, or `LOCAL_LLM_MODEL` are configured in the environment, `ai_service` shall send requests to those exact configured targets.
- E02-REQ-05: WHEN the listener starts with stored non-reply group messages having `ai_processed_at IS NULL`, it shall recover and flush them through Method C extraction and stamp `ai_processed_at` upon completion.
- E02-REQ-06, E02-REQ-07, E02-REQ-08 (INV-1): WHEN paid Gemini calls run, UTC monthly USD spend shall accumulate in `ai_monthly_spend` (`\$0` for local LLM); once spend reaches `AI_MONTHLY_SPEND_CAP_USD` (default `10.0`), cloud calls shall be skipped while messages continue to save, and `send_saved_messages_alert` shall fire exactly once that UTC month.

## Implementation Notes

- Implemented `AIMonthlySpend` + Alembic `0006_ai_monthly_spend`, Pydantic v2 per-item validation (`ExtractedTask`, `SessionCreateAction`, `SessionUpdateAction`), env-driven LLM config (`get_ai_config()`), UTC monthly cloud spend cap + once-per-month `send_saved_messages_alert` (`INV-1`), and Method C startup recovery (`recover_unprocessed_messages()`).
- Addressed all 4 `quick` review findings (serialized recovery/backfill & `_pending_sessions` exclusion, event-loop-scoped lock on spend-cap alert, `math.isfinite` guard on float env vars, DB isolation in `test_ai_service.py`).
- Verified with `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests -v`: 144 passed, 0 failed.

## Plan Change Log

## Review Triage Log

### Pass 1 (`quick` lens)
- Verdicts: `high`: 1, `medium`: 3, `low`: 0, `false`: 0, `maybe-false`: 0

| Finding | Verdict | Route | Evidence |
|---|---|---|---|
| `backend/services/telegram_service.py` (`_on_connected`, `recover_unprocessed_messages`, `ingest_message`, `ingest_message_buffered`): concurrent `_backfill_task`, `_recovery_task`, and `_pending_sessions` can double-extract `ai_processed_at IS NULL` messages | `high` | `patch` | Verified at L942–955 and L777–853: `_on_connected` starts both tasks concurrently and `recover_unprocessed_messages` queries `ai_processed_at IS NULL` without `_ingest_lock` or excluding `_pending_sessions` IDs. Patched by snapshotting under `_ingest_lock`, excluding `_pending_sessions` IDs, and awaiting `_recovery_task` before backfill. |
| `backend/services/ai_service.py` (`_notify_spend_cap_reached`, `extract_tasks`, `extract_tasks_from_session`): concurrent coroutines hitting spend cap can send duplicate Saved Messages alerts | `medium` | `patch` | Verified at L402–418: `send_saved_messages_alert` is awaited before `_mark_spend_cap_alert_sent` with no lock. Patched with an async lock and re-check of `cap_alert_sent_at` inside `_notify_spend_cap_reached`. |
| `backend/services/ai_service.py` (`_parse_non_negative_float`): `nan`/`inf` passes `val < 0` check and disables spend cap or corrupts spend | `medium` | `patch` | Verified at L36–48: `math.isfinite(val)` is not checked, so `AI_MONTHLY_SPEND_CAP_USD=nan` makes `>= cap_usd` always False. Patched to require `math.isfinite(val)`. |
| `backend/tests/test_ai_service.py` (`gemini` fixture): standalone runs read/write ambient `tasks.db` `ai_monthly_spend` | `medium` | `patch` | Verified at L26–43: `gemini` fixture does not isolate DB spend helpers, so `extract_tasks()` hits ambient `SessionLocal()`. Patched `gemini` fixture to stub `_get_monthly_spend_status` and `_record_ai_spend`. |

## Design Notes

- **Pydantic v2 per-item validation:** Validate each raw item inside `_parse_json_tasks` and `_parse_session_actions` with `model_validate` inside a `try/except ValidationError` loop so one malformed item (e.g., bad `due_date` or missing `title`) is logged and dropped without discarding valid sibling items in the same LLM response. Normalize `"null"`/`""` `due_date` to `None`, then enforce `YYYY-MM-DD` (valid calendar date) via a Pydantic field validator; an invalid date string rejects that item (or can be rejected by `ValidationError` per E02-REQ-01/02 verification table: "invalid due_date / missing title").
- **Spend estimation & cap enforcement:** Compute Gemini USD cost from `response["usageMetadata"]` (`promptTokenCount`, `candidatesTokenCount`) using configurable rates (`GEMINI_INPUT_COST_PER_1M_USD` default `0.10`, `GEMINI_OUTPUT_COST_PER_1M_USD` default `0.40`), falling back to `len(text) // 4` when `usageMetadata` is omitted. Check `current_spend >= cap` before every Gemini HTTP call; if already at/over cap, skip the call and send the once-per-month alert if `cap_alert_sent_at IS NULL`. After a paid Gemini call records cost and crosses `>= cap`, also send the once-per-month alert immediately so the owner is notified on the call that trips the cap.
- **Avoiding circular imports (`AD-1`, `INV-1`):** `ai_service._notify_spend_cap_reached()` lazily imports `send_saved_messages_alert` from `services.telegram_service` inside the function body and awaits it. If `send_saved_messages_alert` returns `True`, stamp `cap_alert_sent_at` in `ai_monthly_spend` so duplicate alerts never fire in the same UTC month.
- **Startup recovery scope (`E02-REQ-05`):** `recover_unprocessed_messages()` queries `TelegramMessage` rows with `ai_processed_at IS NULL` ordered by `(chat_id, created_at, id)`, skips messages that already have tasks linked, groups by `chat_id`, splits via `split_messages_into_sessions`, and calls `process_session_messages`. Invoked via background task in `_on_connected()` regardless of `_backfill_days()`.

## Verification

**Commands:**
- `python -m pytest backend/tests/test_e02_story_3_1.py backend/tests/test_ai_service.py backend/tests/test_session_extraction.py backend/tests/test_telegram_health_and_relogin.py -v` -- expected: all tests pass, including AST `INV-1` check.
- `python -m pytest backend/tests -v` -- expected: full offline backend suite passes with 0 failures.
