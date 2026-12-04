---
title: 'Only a verified Cloudflare Access identity gets in'
type: feature
ticket: '1'
created: '2026-12-04'
status: built
baseline_revision: '779a275f8b52c09deeab21de63239a98795b55a8'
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

**Traces:** E04-REQ-01, E04-REQ-02, E04-REQ-03, E04-REQ-04, E04-REQ-05, E04-REQ-06, E04-REQ-07, E04-REQ-08, E04-REQ-09, E04-REQ-22

**Problem:** The backend takes identity from the forgeable `X-MS-CLIENT-PRINCIPAL-NAME` header, so without Azure in front any caller can pose as `ADMIN` (Solution Design risk 1); there is no owner seeding, no Access logout, and no automated test suite.

**Approach:** Every `/api` route except `/api/health` passes one router-level check that verifies the `Cf-Access-Jwt-Assertion` token against the team's Access keys (signature, audience, expiry) and takes the role from `users`; startup seeds `OWNER_EMAIL` as `ADMIN` on an empty table; dashboard logout goes to `/cdn-cgi/access/logout`; pytest runs it all offline with one command.

## Boundaries & Constraints

**Always:** Fail closed: any verification, key-fetch, config or DB error yields 401, never a user. Telegram admin endpoints keep answering 403 to a verified `USER` (AD-6); an `ADMIN` keeps every access a `USER` has. Tests never reach Telegram, OpenAI, Cloudflare or the `DB_URL` in the repo's `.env`.

**Never:** No Azure removal beyond what auth needs: `function_app.py`, `host.json`, `FUNCTIONS_WORKER_RUNTIME` branches, CORS, Azure login in `checkAuth`/`getLoginUrl`, `/api/auth/login` and `/api/auth/logout` routes stay for story 1.2 (E04-REQ-20). No Docker, compose, Alembic or frontend serving (story 1.2). No HS256 or `alg: none`; no app-built login.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E04-REQ-01 | Valid owner token | Token signed by Access key, right `aud`, unexpired, owner email in `users` as `ADMIN`; `GET /api/auth/me` | 200 with owner email and role `ADMIN` | No error expected |
| E04-REQ-01 | No token, any route | Each `/api` route in the app's route list, no headers | 401 everywhere; `/api/health` answers 200 | 401 before body/query validation |
| E04-REQ-02 | Bad token | Expired; wrong `aud`; signed by another key; garbage string | 401 each | Logged at warning |
| E04-REQ-03 | Keys unreachable | Key fetch raises | 401 | Exactly one error log naming the key fetch failure |
| E04-REQ-05 | Not whitelisted | Valid token, email not in `users` | 401 | Logged at warning |
| E04-REQ-06 | Forged Azure header | `X-MS-CLIENT-PRINCIPAL-NAME: owner@…` or `x-ms-client-principal` blob, no token | 401 | Header ignored |
| E04-REQ-07 | Dev header | `X-Dev-User: owner@…`, no token; `ENV` unset, then `ENV=local` | 401; then 200 as owner | Ignored outside local |
| E04-REQ-08 | Owner seed | Start with empty `users` and `OWNER_EMAIL` set; start again with rows | One `ADMIN` row for owner; second start changes nothing | `OWNER_EMAIL` unset → warning, no row |

</frozen-after-approval>

## Code Map

- `backend/services/auth_service.py` -- `validate_user(req)` reads Azure headers then `X-Dev-User` (already ENV-gated by `is_local_env`); `require_role` unused elsewhere. Rewrite identity source here; keep `is_local_env` and the `users` lookup SQL.
- `backend/main.py` -- `api_router = APIRouter(prefix="/api")` mounts `tasks` and `auth`; `/api/health` is on `app` directly (stays open). `startup_event` calls `init_db()` then the Telegram listener — add owner seeding after `init_db`.
- `backend/routers/auth.py`, `backend/routers/tasks.py` -- endpoints call `validate_user(request)` themselves and raise 401/403; keep those calls (403 logic for `/auth/telegram/code` and `get_current_admin` unchanged).
- `backend/database.py` -- `User` model (`email` PK, `role`), `init_db()` = `create_all`.
- `backend/shared/db_utils.py` -- engine built at import from `DB_URL` (default `sqlite:///./tasks.db`); `load_dotenv()` walks up to the repo `.env`, which holds a real `DB_URL` — tests must set every env var they rely on before importing app modules (dotenv never overrides set vars).
- `backend/services/ai_service.py` -- builds `AsyncOpenAI` at import; needs a dummy `OPENAI_API_KEY` in tests.
- `frontend/src/api/auth.js` -- `logout()`; called via `hooks/useAuth.js`.
- `.env.example` -- root; lists env keys.

## Tasks & Acceptance

**Execution:**
- [x] `backend/requirements.txt` -- add pinned `PyJWT[crypto]==2.10.1` -- JWKS client plus RS256 (spine Stack).
- [x] `backend/services/auth_service.py` -- token verification from `Cf-Access-Jwt-Assertion` via a cached `jwt.PyJWKClient` on `https://{CF_ACCESS_TEAM_DOMAIN}/cdn-cgi/access/certs`; `algorithms=["RS256"]`, `audience=CF_ACCESS_AUD`, issuer `https://{team domain}`, require `exp`, `aud`, `email`; read env at call time; drop Azure header reading; dev header only with no token and `ENV=local`; case-insensitive email lookup; memoize the result on `request.state`; add `require_user` dependency (401 on `None`) and `seed_owner()` -- one verified identity path.
- [x] `backend/main.py` -- `APIRouter(prefix="/api", dependencies=[Depends(require_user)])`; call `seed_owner()` after `init_db()` -- every current and future `/api` route is gated.
- [x] `frontend/src/api/auth.js` -- `logout()`: clear `dev_user`; `import.meta.env.DEV` → reload, else `window.location.href = '/cdn-cgi/access/logout'` -- E04-REQ-09.
- [x] `.env.example` -- add `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `OWNER_EMAIL` with one-line comments.
- [x] `backend/requirements-dev.txt`, `backend/pytest.ini`, `backend/tests/conftest.py`, `backend/tests/test_auth.py`, `backend/tests/test_owner_seed.py` -- `-r requirements.txt` plus pinned pytest; `pythonpath = .`, `testpaths = tests`; conftest sets env (temp SQLite `DB_URL`, `ENV=test`, dummy OpenAI/Telegram vars, test team domain and aud) before imports, generates an RSA test key, patches the JWKS fetch, stubs the Telegram listener; tests cover every matrix row.

**Acceptance Criteria:**
- E04-REQ-22: WHEN `uv run --python 3.11 --with-requirements backend/requirements-dev.txt pytest backend/tests` runs from the repo root on a machine with no Telegram, OpenAI or Cloudflare access, the suite shall pass.
- E04-REQ-04: WHEN a verified `USER` calls `POST /api/auth/telegram/code`, the backend shall answer 403.
- E04-REQ-01: WHEN a new route is added under `api_router`, the router dependency shall gate it without per-route code.

## Implementation Notes

- Key lookup uses `PyJWKClient.get_signing_keys()` and matches the token's `kid` (one refresh on miss) instead of `get_signing_key_from_jwt`. Reason: that call raises the same `PyJWKClientError` for "unknown kid" (a bad token, warning) and for "keys unreachable" (error). Any exception while fetching or reading the key set is the key-fetch failure (one `logging.error`); an unmatched `kid` is a bad token (warning).
- `iss` is also in the required claims; `CF_ACCESS_TEAM_DOMAIN` tolerates a leading `https://` and a trailing slash.
- Tests also refuse outbound sockets (autouse guard in `conftest.py`) so "no network" is enforced, not assumed.

- 2026-12-04, merge with `main` (`cc5240a`, story 1.2 self-hosting): `main` carried its own Cloudflare Access implementation. The owner chose to keep `main`'s (`services/auth_service.py` with `httpx` key download and the `CF_Authorization` cookie fallback, `require_user` in `routers/auth.py`, `database.seed_owner_user`, hostname-based local check in `auth.js`) and port this story's review hardening onto it: 60 s clock-skew leeway, lowercase team domain, at most one forced key refresh per 60 s, key-fetch failure and missing config logged as errors, a token (valid or not) always beating `X-Dev-User`, `cryptography` pinned. This story's tests were rewritten onto `main`'s fixtures as `backend/tests/test_auth_hardening.py`; `backend/tests/conftest.py` keeps only the no-network guard; `requirements-dev.txt` is gone because `main` pins pytest in `requirements.txt`.

## Plan Change Log

## Review Triage Log

**Pass 1 (quick lens):** high 0, medium 0, low 4, false 0, maybe-false 0; 1 rejected as plan-only.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | `jwt.decode` has no `leeway`; a PC clock behind Cloudflare's rejects fresh tokens (`iat`/`nbf` in the future) | low | patch | Real: PyJWT 2.10.1 compares `iat`/`nbf` to local time with zero leeway; only the first seconds after login are hit on an NTP-synced clock. Fix is one kwarg: `leeway` of 60 s. |
| 2 | Malformed JSON body with no token gets 422/400, not 401 | low | rejected | Real: FastAPI 0.109 parses the JSON body before running dependencies. No data or action is exposed, only the parse error; the matrix row's input is "no headers" (no body), which is 401. A fix needs middleware (new structure) for a case unlikely in normal use. |
| 3 | `_team_domain()` keeps case, so an uppercase `CF_ACCESS_TEAM_DOMAIN` fails the exact `iss` compare on every token with only warnings | low | patch | Real: PyJWT compares `issuer` by exact string, while Cloudflare's `iss` is lowercase. Fix: lowercase in `_team_domain()`. |
| 4 | Case-insensitive lookup with `fetchone()` picks an arbitrary role if `Bob@x` and `bob@x` both exist | low | rejected | Real only if the owner adds two case variants of one address, which is unlikely; Cloudflare already authenticated that person for either row. A fix adds ordering or duplicate checks. |
| 5 | Design Notes still describe `get_signing_key_from_jwt` | — | rejected | Plan text only; names no defect in the code (Implementation Notes record the change). |

## Design Notes

- Gate at the router, not per endpoint: the high-risk review asks that every route goes through the check; a router dependency makes that structural. Endpoints keep their own `validate_user` calls for the user dict and 403s; memoizing on `request.state` stops a second key/DB lookup. The Azure `/auth/login` and `/auth/logout` routes become gated too (dead until story 1.2 deletes them).
- FastAPI resolves router dependencies before query validation, so `POST /api/auth/telegram/code` with no token and no body is 401, not 422. A malformed JSON body is parsed before dependencies run, so it gets 422 without a token (accepted in review).
- Keys come from `PyJWKClient.get_signing_keys()` matched on the token's `kid` (not `get_signing_key_from_jwt`, which reports "unknown kid" and "keys unreachable" the same way). Any failure fetching or reading the key set is a key-fetch failure: `logging.error` once, return `None`. An unknown `kid` forces one refresh, at most once per 60 s per certs URL; otherwise it is a bad token (warning). Missing `CF_ACCESS_TEAM_DOMAIN` or `CF_ACCESS_AUD` outside local: log error, 401.
- PyJWT is pinned at 2.15.1 because a failed fetch must not wipe the cached key set (2.10.1 did); `cryptography` is pinned with it.
- Tests patch `PyJWKClient.fetch_data` to return a JWKS built from the test public key (or raise `PyJWKClientError` / `URLError`), so no network is touched.
- Frontend "local" is the Vite dev server (`import.meta.env.DEV`); the built dashboard is what Cloudflare serves.

## Verification

**Commands:**
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests` -- expected: all pass, no network calls.
- `cd frontend && npm run build` -- expected: build succeeds.
- `cd frontend && npm test` -- expected: the logout tests pass (E04-REQ-09).

**Manual checks (if no CLI):**
- E04-REQ-09: in the built dashboard, logout sends the browser to `/cdn-cgi/access/logout`; with `npm run dev` it reloads to the landing page.
- High-risk extra: list `app.routes` and confirm each `/api` route except `/api/health` carries the `require_user` dependency.

## Code Review

### 2026-12-04

**Code review complete.** 2 `decision-needed` (resolved to patches: 1a, 2a), 10 `patch`, 1 `defer`, 17 rejected. Lenses: blind-hunter, edge-case-hunter, verification-gap, intent-alignment.

- [x] [Review][Patch] Cap forced key refresh on an unknown kid to one per 60 s, otherwise treat the token as bad (decision: option a) [backend/services/auth_service.py:_signing_key_for]
- [x] [Review][Patch] Add vitest to frontend with src/api/auth.test.js covering both logout branches and an npm test script (decision: option a) [frontend/src/api/auth.js:75]
- [x] [Review][Patch] PyJWT 2.10.1 drops cached Access keys when a refresh fetch fails; pin PyJWT[crypto]==2.15.1 [backend/requirements.txt:12]
- [x] [Review][Patch] Key-rotation path (refresh finds the new kid) untested [backend/tests/test_auth.py]
- [x] [Review][Patch] One-command test run documented only in the plan; add backend/README.md [backend/README.md]
- [x] [Review][Patch] Missing security regression tests: RSA-PEM HS256 key confusion, token beats X-Dev-User in local, non-string email [backend/tests/test_auth.py]
- [x] [Review][Patch] Test harness leaks a temp dir per run [backend/tests/conftest.py:17]
- [x] [Review][Patch] conftest leaves FRONTEND_URL / ALLOWED_ORIGINS to the repo .env [backend/tests/conftest.py:23]
- [x] [Review][Patch] cryptography unpinned; pin cryptography==51.0.1 [backend/requirements.txt:12]
- [x] [Review][Patch] Stale "Azure Easy Auth" docstrings [backend/routers/auth.py:1]
- [x] [Review][Patch] Redundant try/except around seed_owner() [backend/main.py:55]
- [x] [Review][Patch] Plan Design Notes contradict the code (key lookup, 422 before auth) [plan Design Notes]
- [x] [Review][Defer] Built dashboard shows the dev-user prompt on 401 [frontend/src/components/LandingPage.jsx:9] — deferred: pre-existing; owned by story 1.2's Azure login removal (E04-REQ-20).

**Rejected**
- No negative caching while certs are down (low): certs down means Access/tunnel is down too; fix adds failure-cache state.
- seed_owner race across workers (false): one uvicorn worker by default and by E04-REQ-14.
- init_db failure hidden by seeding error (false): both messages are emitted.
- Frozen matrix "401 before body validation" (rejected): fix edits the intent section.
- High-risk change got a light review (false): this multi-lens review is that review.
- Service tokens rejected without a stated decision (false): required by E04-REQ-05.
- Logout keyed on Vite DEV, not backend ENV (low): approved plan decision; worked around; fix adds API surface.
- Future-route test uses a copy app (false): router dependencies copy onto routes at include time.
- Failed refresh after unknown kid logged as key-fetch error (false, three reports): the fetch did fail; E04-REQ-03 asks for the error log.
- ADMIN-keeps-USER-access tested only on GET (low): write routes share the same dependency.
- test_scripts/test_backend.py lacks .state (low): manual script, already broken on imports, pre-existing.
- OWNER_EMAIL typo blocks later seeding (low): required "non-empty table unchanged" behaviour; rare.
- Non-ASCII email lower() mismatch on SQLite (low): production is PostgreSQL; rare.
- Removed Azure logout branch (false): the Azure deployment already 401s everything by design.
- Unknown /api paths 404/405/422 before auth (low): reveals only route shape behind Access; fix needs middleware.
