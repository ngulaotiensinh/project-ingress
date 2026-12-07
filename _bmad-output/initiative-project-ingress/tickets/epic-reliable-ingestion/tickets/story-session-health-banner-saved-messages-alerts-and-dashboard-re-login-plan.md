---
title: 'Session health banner, Saved Messages alerts, and dashboard re-login'
type: feature
ticket: 2
created: '2026-12-07'
status: built
baseline_revision: '0a7a1c90f197a24ce88ee19c30c409df525e4547'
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

**Traces:** E01-REQ-10, E01-REQ-11, E01-REQ-12, E01-REQ-13, E01-REQ-14, E01-REQ-15, E01-REQ-16, INV-1, OKR-4

**Problem:** A dead or disconnected Telegram session currently goes unnoticed because the listener has no periodic authorization heartbeat, `GET /api/auth/telegram/status` omits `last_heartbeat_at`, the dashboard never polls session health or renders an outage banner, operational errors/recoveries send no Saved Messages alerts, and `ADMIN` users cannot request a fresh Telegram login code from the dashboard without a terminal.

**Approach:** Add a periodic UTC heartbeat loop and a single Saved Messages alert helper in `telegram_service.py`, expose `last_heartbeat_at` on `GET /api/auth/telegram/status` and add `ADMIN`-gated `POST /api/auth/telegram/request-code`, and add 30-second status polling plus a red outage banner with inline `ADMIN` code-request and code-submission controls on `TaskDashboard`.

## Boundaries & Constraints

**Always:**
- `INV-1` (`AD-9`): Only one function in `backend/services/telegram_service.py` may call a Telethon send method, and its target must be hardcoded to `"me"` (Saved Messages) with no caller-supplied recipient.
- `AD-6`: `POST /api/auth/telegram/request-code` and `POST /api/auth/telegram/code` remain gated behind `require_admin` (`403` for `USER`, `401` when unauthenticated).
- `AD-12` (`OKR-4`): Heartbeat check interval defaults to `120` seconds (configurable via env for tests) recording UTC ISO `last_heartbeat_at`; dashboard polls every `30` seconds and flags outages when not `CONNECTED` or heartbeat exceeds 5 minutes.
- Successful dashboard re-login must call `_on_connected()` so Story 2.1's checkpoint backfill runs automatically.

**Never:**
- Do not add Telegram 2FA support (explicitly unsupported per Solution Design risk 10).
- Do not add external PC-off monitors (covered by Cloudflare error page in E04) or alter task extraction/progress inference (`epic-complete-task-extraction`).
- Do not alter Story 2.1's `_is_group_chat`, `get_chat_checkpoint`, `backfill_recent_messages`, or `AD-4` ingestion order, nor Story 1.1/1.2's Cloudflare Access JWT verification and `apiClient` interceptors.
- Do not add new frontend npm test dependencies unless strictly necessary; keep Vitest tests runnable in the existing Node Vitest setup.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E01-REQ-10, E01-REQ-11 | Healthy heartbeat | Client connected and `is_user_authorized()` is `True` | Heartbeat sets `status="CONNECTED"`, clears `error`, writes UTC ISO `last_heartbeat_at`; `GET /api/auth/telegram/status` returns `status`, `connected`, `can_submit_code`, `error`, `last_heartbeat_at` | No error expected |
| E01-REQ-10, E01-REQ-11 | Dead or revoked session | Client disconnected, `is_user_authorized()` is `False`, or check raises exception | Heartbeat transitions `status` to `"DISCONNECTED"` (preserving `"CODE_REQUIRED"` / `"2FA_REQUIRED"` if mid-login), records `error`, does not advance `last_heartbeat_at`; status API reflects `"DISCONNECTED"` | Logged; heartbeat loop keeps running |
| E01-REQ-12, OKR-4 | Dashboard outage banner visibility | `status !== "CONNECTED"`, `connected !== true`, or `last_heartbeat_at` missing / > 5 min old vs `CONNECTED` with fresh heartbeat | Dashboard polls `/api/auth/telegram/status` every 30 s; renders red outage banner when unhealthy/stale and hides it when `CONNECTED` with heartbeat ≤ 5 min old | Network error from `getTelegramStatus()` falls back to `DISCONNECTED` and shows banner |
| E01-REQ-13, E01-REQ-14, INV-1 | Saved Messages operational alerts | Listener error or recovery occurs while session is authorized vs disconnected; AST/static scan of `backend/` | Authorized alert calls `client.send_message("me", ...)` once and returns `True`; disconnected/unauthorized skips and returns `False`; AST scan finds exactly 1 Telethon send call across `backend/` targeting `"me"` | Send exceptions are caught, logged, and never crash listener |
| E01-REQ-15 | Request login code auth & behavior | `POST /api/auth/telegram/request-code` as `ADMIN`, `USER`, or unauthenticated | `ADMIN` gets `200`, backend calls `send_code_request(PHONE)`, sets `status="CODE_REQUIRED"` and `phone_code_hash`; `USER` gets `403`; unauthenticated gets `401` | If already authorized, transitions to `CONNECTED` and runs `_on_connected()`; Telethon errors set `DISCONNECTED` + `error` |
| E01-REQ-16 | Dashboard re-login flow | Red banner visible on `DISCONNECTED` or `CODE_REQUIRED`; `ADMIN` clicks Request Code and submits code | Calls `POST /api/auth/telegram/request-code`, shows code input, calls `POST /api/auth/telegram/code`, transitions to `CONNECTED`, triggers `_on_connected()` checkpoint backfill and recovery alert, and hides banner; non-`ADMIN` sees banner without re-login buttons | Invalid/expired code shows inline error and keeps code entry open |

</frozen-after-approval>

## Code Map

- `backend/services/telegram_service.py` (lines 47-51, 707-756, 850-937) -- Reuse `telegram_state`, `ensure_client()`, `_on_connected()`, `init_telegram_connection()`, `submit_verification_code()`, `stop_telegram_listener()`, `get_telegram_status()`. Add `"last_heartbeat_at": None` to `telegram_state`, heartbeat loop (`check_telegram_heartbeat()`, `_heartbeat_loop()`, started in `start_telegram_listener()`/`_on_connected()`, cancelled in `stop_telegram_listener()`), `send_saved_messages_alert(message)` (sole `"me"` sender), and `request_login_code()`. Do not alter `_is_group_chat`, `get_chat_checkpoint`, `backfill_recent_messages`, or `ingest_message*` pipeline order.
- `backend/routers/auth.py` (lines 13-63) -- Reuse `require_user`, `require_admin`, `telegram_status` (`GET /api/auth/telegram/status`), `submit_telegram_code` (`POST /api/auth/telegram/code`). Add `POST /api/auth/telegram/request-code` gated by `Depends(require_admin)`.
- `backend/tests/test_e04_auth_and_hosting.py` & `backend/tests/test_telegram_backfill.py` -- Reference `isolated_app`/`_add_user` and `tg`/`FakeClient` patterns. Add new `backend/tests/test_telegram_health_and_relogin.py` covering E01-REQ-10, 11, 13, 14, 15, 16 and AST INV-1 verification.
- `frontend/src/api/auth.js` (lines 61-74) -- Reuse `apiClient`, `getTelegramStatus()`, `submitTelegramCode(code)`. Add `requestTelegramCode()` (`POST /auth/telegram/request-code`). Do not alter `apiClient` interceptors or `logout()`.
- `frontend/src/hooks/useAuth.js` (lines 5-91) -- Reuse `telegramStatus`, `refreshTelegramStatus()`, `isLoggedIn`. Add 30-second polling interval (`TELEGRAM_STATUS_POLL_MS = 30000`) while `isLoggedIn` is true with cleanup on unmount/logout.
- `frontend/src/App.jsx` (lines 7-47) -- Pass `telegramStatus` and `refreshTelegramStatus` into `TaskDashboard` instead of hijacking the entire screen with `TelegramCodePage` when `needsTelegramCode` is true, so the red outage banner and inline re-login controls operate directly on the dashboard.
- `frontend/src/components/TaskDashboard.jsx` (lines 12-17, 128, 270-333) -- Accept `telegramStatus` and `onRefreshTelegramStatus` props and render `<TelegramHealthBanner />` directly below the sticky header. Do not alter task polling, sidebar filtering, or task drawer behavior.
- `frontend/src/utils/telegramHealth.js` & `frontend/src/components/TelegramHealthBanner.jsx` -- New pure health/staleness evaluator (`isTelegramOutage`, `getOutageReason`, `HEARTBEAT_STALE_MS = 5 * 60 * 1000`) and red banner component with inline `ADMIN` Request Code + Submit Code flow.
- `frontend/src/utils/telegramHealth.test.js` -- New Vitest suite testing staleness/outage evaluation, 30 s polling behavior, `requestTelegramCode()` API client call, and `TelegramHealthBanner` rendering for `DISCONNECTED`, `CODE_REQUIRED`, stale heartbeat, `ADMIN` vs `USER`, and healthy `CONNECTED`.

## Tasks & Acceptance

**Execution:**
- [x] `backend/services/telegram_service.py` -- Add `last_heartbeat_at` to `telegram_state` and `get_telegram_status()`; implement `check_telegram_heartbeat()` and periodic `_heartbeat_loop()` (env `TELEGRAM_HEARTBEAT_INTERVAL_SECONDS`, default `120`) started on listener start/connect and cancelled on `stop_telegram_listener()`; add sole Saved Messages sender `send_saved_messages_alert(message)` targeting `"me"` and invoke it on operational errors (backfill/handler errors) and session recovery; add `request_login_code()` for dashboard-initiated re-login -- implements E01-REQ-10, E01-REQ-11, E01-REQ-13, E01-REQ-14, E01-REQ-15, and recovery backfill hook for E01-REQ-16.
- [x] `backend/routers/auth.py` -- Add `POST /api/auth/telegram/request-code` with `Depends(require_admin)` delegating to `telegram_service.request_login_code()` -- exposes dashboard code request behind `AD-6` `ADMIN` guard (E01-REQ-15).
- [x] `backend/tests/test_telegram_health_and_relogin.py` -- Add offline unit, integration, and AST static-check tests covering heartbeat updates/disconnect transitions, `GET /api/auth/telegram/status` 5-field payload, `send_saved_messages_alert` authorized vs disconnected + AST `INV-1` scan across `backend/`, `POST /api/auth/telegram/request-code` RBAC (200/403/401), and full `DISCONNECTED -> request-code -> submit-code -> CONNECTED + backfill + recovery alert` flow -- verifies E01-REQ-10, 11, 13, 14, 15, 16 and `INV-1`.
- [x] `frontend/src/api/auth.js` & `frontend/src/hooks/useAuth.js` -- Add `requestTelegramCode()` calling `POST /auth/telegram/request-code`, and add 30-second polling of `getTelegramStatus()` in `useAuth` while logged in with cleanup -- implements polling and API wiring for E01-REQ-12, 15, 16.
- [x] `frontend/src/utils/telegramHealth.js`, `frontend/src/components/TelegramHealthBanner.jsx`, `frontend/src/components/TaskDashboard.jsx`, & `frontend/src/App.jsx` -- Implement pure outage/staleness evaluation (> 5 min heartbeat or non-`CONNECTED`), render the red banner with inline `ADMIN` Request Code and Submit Code flow in `TaskDashboard`, and wire `telegramStatus`/`refreshTelegramStatus` from `App.jsx` -- implements E01-REQ-12 and E01-REQ-16.
- [x] `frontend/src/utils/telegramHealth.test.js` -- Add Vitest unit and static-markup tests covering outage/staleness rules, 30 s polling interval, `requestTelegramCode()` API call, and banner rendering for `DISCONNECTED`, `CODE_REQUIRED`, stale heartbeat, `ADMIN` vs `USER`, and healthy `CONNECTED` -- verifies E01-REQ-12 and E01-REQ-16.

**Acceptance Criteria:**
- E01-REQ-10, E01-REQ-11 (OKR-4): WHEN the listener runs, it shall verify Telegram connection and authorization at least every 2 minutes, record UTC `last_heartbeat_at` in `telegram_state`, and `GET /api/auth/telegram/status` shall return `status`, `connected`, `can_submit_code`, `error`, and `last_heartbeat_at`.
- E01-REQ-12 (OKR-4): WHILE an authenticated user is on the dashboard, it shall poll `/api/auth/telegram/status` every 30 seconds and display a red outage banner whenever status is not `CONNECTED` or `last_heartbeat_at` is older than 5 minutes.
- E01-REQ-13, E01-REQ-14 (INV-1): Across `backend/`, exactly one function in `telegram_service.py` shall call a Telethon send method, targeting `"me"` exclusively, and operational errors or session recoveries shall send alerts through it only when authorized.
- E01-REQ-15, E01-REQ-16 (AD-6): WHEN an `ADMIN` triggers re-login from the red banner, the dashboard shall call `POST /api/auth/telegram/request-code` (`403` for `USER`, `401` unauthenticated) and `POST /api/auth/telegram/code`, transitioning back to `CONNECTED` and triggering Story 2.1's checkpoint backfill without a terminal.

## Implementation Notes

## Plan Change Log

## Review Triage Log

### Pass 1 (`quick`)
- Verdicts: high=0, medium=1, low=1, false=0, maybe-false=0
- `frontend/src/components/TelegramHealthBanner.jsx` (stale local state across outage → healthy → outage): **medium** → **patch** — `TelegramHealthBanner` stays mounted while returning `null` when healthy, so `feedback`, `actionError`, `code`, and `codeRequested` persist into a later outage. Reset local state via `useEffect` when `!outage`.
- `frontend/src/components/TelegramHealthBanner.jsx` (`handleSubmitCode` skips `onRefreshTelegramStatus` on non-success): **low** → **patch** — Non-success `submitTelegramCode` can still transition backend status (e.g. `2FA_REQUIRED` or `DISCONNECTED` after expired code), leaving the banner stale for up to 30 s. Call `onRefreshTelegramStatus()` after non-success responses as well, matching `handleRequestCode`.

## Design Notes

- **Heartbeat state transitions:** `check_telegram_heartbeat()` records `datetime.now(timezone.utc).isoformat()` into `telegram_state["last_heartbeat_at"]` only when `client` is connected and `await client.is_user_authorized()` is `True`. If disconnected or unauthorized while status is `CODE_REQUIRED` or `2FA_REQUIRED`, the heartbeat leaves that status intact so an active dashboard re-login is not interrupted; otherwise it sets `status = "DISCONNECTED"` and preserves the previous `last_heartbeat_at` so staleness age stays accurate.
- **Recovery detection:** Track a module-level `_had_outage` (or compare previous status != `"CONNECTED"`) so transitioning from `DISCONNECTED`/`CODE_REQUIRED` back to `CONNECTED` (via `submit_verification_code`, `request_login_code`, or `check_telegram_heartbeat`) sends a Saved Messages recovery alert without spamming on every healthy 2-minute heartbeat.
- **Single Saved Messages sender (`INV-1`):** `send_saved_messages_alert(message: str) -> bool` takes only `message` (no chat/target parameter) and hardcodes `await client.send_message("me", message)`. No other function in `backend/` calls `send_message`, `send_file`, or any Telethon messaging method.
- **Dashboard banner vs `TelegramCodePage`:** Removing the full-page `TelegramCodePage` hijack in `App.jsx` keeps tasks visible during an outage and satisfies E01-REQ-16 directly from the red banner. `TelegramCodePage.jsx` is left intact on disk (unreferenced) rather than deleted to minimize churn.

## Verification

**Commands:**
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests/test_telegram_health_and_relogin.py` -- expected: all heartbeat, status API, Saved Messages/AST `INV-1`, RBAC, and re-login backfill tests pass.
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests` -- expected: full offline backend suite passes with 0 failures.
- `npm --prefix frontend test` -- expected: all Vitest tests (including `auth.test.js` and `telegramHealth.test.js`) pass with 0 failures.
- `npm --prefix frontend run build` -- expected: production Vite bundle builds cleanly with 0 errors.

**Manual checks (if no CLI):**
- Owner HITL check (post-merge on live home PC): revoke the Telegram session from Telegram mobile app, confirm the red banner appears on the dashboard within 5 minutes, complete Request Code + Submit Code from the dashboard without a terminal, and confirm Saved Messages receives the recovery alert and missed messages backfill automatically.
