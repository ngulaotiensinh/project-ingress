---
title: 'The app runs on the home PC behind Cloudflare'
type: feature
ticket: '2'
created: '2026-12-07'
status: built
baseline_revision: 'ef6b59c625721482e6eb3c1d0b7284b090545b80'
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

**Traces:** E04-REQ-10, E04-REQ-11, E04-REQ-12, E04-REQ-13, E04-REQ-14, E04-REQ-15, E04-REQ-16, E04-REQ-17, E04-REQ-18, E04-REQ-19, E04-REQ-20, E04-REQ-21, INV-1, OKR-4

**Problem:** Most of E04's Docker Compose, multi-stage Dockerfile, Alembic migration, SPA-serving, and Azure-removal work is already on `main`, but three concrete gaps block clean local verification and production-build hardening: (1) a built production dashboard served on localhost still exposes the local dev-login prompt and sends `X-Dev-User` on 401 (deferred from Story 1.1); (2) the offline backend test suite fails on Windows (`conftest.py` references `socket.AF_UNIX` and blocks `ProactorEventLoop`'s loopback self-pipe; `test_e04_hosting_checks.py` normalizes `.dockerignore` patterns with OS backslashes); and (3) the route-auth test only substitutes `{task_id}`, missing `{attachment_id}` and future path params.

**Approach:** Gate frontend dev-login UI and `X-Dev-User` header injection behind `import.meta.env.DEV` in addition to localhost, fix the Windows portability bugs in the E04/shared backend test harness without weakening the no-network guard, generalize path-parameter substitution in the route-auth test, and verify every automated and owner-run hosting/Cloudflare check for E04-REQ-10..21.

## Boundaries & Constraints

**Always:** `INV-1` (no autonomous messages: add no Telegram send path; leave `backend/services/telegram_service.py` untouched). Preserve Story 1.1's verified Cloudflare Access token check, whitelist, and test suite. Keep `docker-compose.yml` limited to `db`, `app`, and `cloudflared` with no published host ports on `app`/`db`, pinned `postgres:16.16-alpine` and `cloudflare/cloudflared:2026.12.0`, `restart: unless-stopped`, one Uvicorn worker, CORS off outside `ENV=local`, `Cache-Control: no-store` on `index.html`, and Alembic migrations running on startup outside `ENV=local`. Keep existing working-tree feature changes (`attachments`, `ai_processed_at`, `telegram_files` volume, `0003`/`0004` migrations) intact.

**Never:** No Telegram session-health banner or Saved Messages alerts (`epic-reliable-ingestion`, E01). No automated volume backup scripts (owner responsibility, PRD OQ-2). No Supabase data migration. No publishing host ports in `docker-compose.yml`. No disabling the offline no-network socket guard in `backend/tests/conftest.py` for non-`socketpair` connects (accidental connects to local Postgres must still fail).

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| E04-REQ-12 | Built dashboard on localhost (`DEV=false`) | `import.meta.env.DEV` is `false`, `window.location.hostname === 'localhost'`, `dev_user` set in `localStorage` | `canUseLocalDevLogin()` returns `false` (LandingPage shows Cloudflare Access notice, not Dev Login); `apiClient` does not attach `X-Dev-User` | 401 renders Access message, never dev-login prompt |
| E04-REQ-12 | Vite dev server on localhost (`DEV=true`) | `import.meta.env.DEV` is `true`, `hostname === 'localhost'` or `'127.0.0.1'` | `canUseLocalDevLogin()` returns `true`; `apiClient` attaches `X-Dev-User` when `dev_user` is stored | No error expected |
| E04-REQ-18 | `.dockerignore` check on Windows and POSIX | `FORBIDDEN_SAMPLES` (`.env`, `backend/anon.session`, `backend/local.settings.json`, `tasks.db`, etc.) tested on Windows | `_dockerignore_rules()` uses POSIX normalization and excludes every forbidden sample | Assertion fails if any forbidden file matches build context |
| E04-REQ-22 | Offline backend tests on Windows | `pytest backend/tests` on Windows Python 3.11 with `ProactorEventLoop` | `socket.socketpair()` succeeds for asyncio self-pipe while any outbound `socket.connect` (including `127.0.0.1:5432`) raises `RuntimeError` | Outbound socket connect raises `RuntimeError("Network access attempted in tests: ...")` |
| E04-REQ-01 | Unauthenticated call to parameterized `/api` routes | Every `/api` route except `/api/health`, including `/api/tasks/attachments/{attachment_id}` | Each route returns 401 before handler execution | Any non-401 fails the route-coverage test |
| E04-REQ-17 | Startup migration on empty or broken DB | Empty DB (`ENV=production`); then a broken migration revision | Schema migrates to Alembic `head` and seeds owner; broken migration logs `Database migration failed.` and aborts startup | Startup raises and exits non-zero |

</frozen-after-approval>

## Code Map

- `frontend/src/api/auth.js` -- `isLocalHost()` (L7-8), `apiClient` request interceptor attaching `X-Dev-User` (L17-23), `canUseLocalDevLogin()` (L91-93). Gate dev-login capability and `X-Dev-User` header on `import.meta.env.DEV && isLocalHost()`. Keep `logout()` and `reloadOnExpiredAccessSession()` hostname-based so local Docker testing and existing tests stay intact.
- `frontend/src/components/LandingPage.jsx` -- calls `canUseLocalDevLogin()` (L9) to toggle between Cloudflare Access notice (L44-48) and Dev Login UI (L51-83). No edit needed once `canUseLocalDevLogin()` checks `import.meta.env.DEV`.
- `frontend/src/api/auth.test.js` -- Vitest suite for `auth.js`. Add tests for `canUseLocalDevLogin()` and `X-Dev-User` interceptor under `DEV=true` vs `DEV=false` on `localhost` and production hostnames.
- `backend/tests/conftest.py` -- `no_network` autouse fixture (L13-22). Fails on Windows because `socket.AF_UNIX` is missing and `ProactorEventLoop` calls `socket.socketpair()` over `AF_INET`. Use `getattr(socket, "AF_UNIX", None)` and wrap `socket.socketpair` with a thread-local bypass flag so only internal socketpairs pass while all other connects (including `127.0.0.1`) still fail.
- `backend/tests/test_e04_hosting_checks.py` -- `_dockerignore_rules()` (L26-35) calls `os.path.normpath(...)` (L33), producing `\` on Windows. Replace with `posixpath.normpath(...)`. Already covers E04-REQ-12, 15, 17, 18, 21.
- `backend/tests/test_e04_auth_and_hosting.py` -- `test_every_api_route_requires_auth_except_health` (L98-112) only replaces `{task_id}` (L109). Generalize with `re.sub(r"\{[^}]+\}", "1", route.path)`. Already covers E04-REQ-13, 17, 20.
- Already compliant (do not modify): `docker-compose.yml` (E04-REQ-10, 11, 15, 16, 19), `backend/Dockerfile` (E04-REQ-12, 14), `.dockerignore` (E04-REQ-18), `backend/main.py` (E04-REQ-12, 13, 17, 20, 21), `backend/database.py` + `backend/alembic/` (E04-REQ-17), `backend/services/telegram_service.py` (E04-REQ-15, `INV-1`), `.gitignore` + `.env.example` (E04-REQ-19).

## Tasks & Acceptance

**Execution:**
- [x] `frontend/src/api/auth.js` -- define `isLocalDev = () => Boolean(import.meta.env.DEV) && isLocalHost()`, use it in `canUseLocalDevLogin()` and the `X-Dev-User` request interceptor -- closes Story 1.1's deferred finding so a built production bundle never exposes dev login or sends `X-Dev-User` on localhost (E04-REQ-12, E04-REQ-20).
- [x] `frontend/src/api/auth.test.js` -- add Vitest cases for `canUseLocalDevLogin()` and the `X-Dev-User` request interceptor with `DEV=true` vs `DEV=false` on `localhost`, `127.0.0.1`, and a Cloudflare hostname -- covers the frontend I/O matrix rows.
- [x] `backend/tests/conftest.py` -- fix `no_network` for Windows by guarding `AF_UNIX` with `getattr` and allowing only `socket.socketpair()` via a thread-local flag, plus add a regression test confirming an outbound `127.0.0.1` connect is still blocked -- makes the offline suite pass on the owner's Windows home PC without weakening the guard (E04-REQ-22).
- [x] `backend/tests/test_e04_hosting_checks.py` -- switch `_dockerignore_rules()` line 33 from `os.path.normpath` to `posixpath.normpath` -- fixes the 11 Windows `.dockerignore` test failures (E04-REQ-18).
- [x] `backend/tests/test_e04_auth_and_hosting.py` -- replace `route.path.replace("{task_id}", "1")` with `re.sub(r"\{[^}]+\}", "1", route.path)` -- ensures `/api/tasks/attachments/{attachment_id}` and future parameterized routes are tested with real path values (E04-REQ-01).

**Acceptance Criteria:**
- E04-REQ-10, E04-REQ-11, E04-REQ-14, E04-REQ-15, E04-REQ-16, E04-REQ-19: WHEN `docker-compose.yml`, `backend/Dockerfile`, `.gitignore`, and `.env.example` are verified by the automated hosting suite and on the home PC, the compose project shall run only `db`, `app` (one Uvicorn worker), and `cloudflared`, publish no host ports on `app`/`db`, mount named volumes for Postgres and the Telegram session, set `restart: unless-stopped`, and read all secrets from an untracked `.env`.
- E04-REQ-12, E04-REQ-13, E04-REQ-17, E04-REQ-18, E04-REQ-20, E04-REQ-22: WHEN the backend (`pytest backend/tests`) and frontend (`npm test` and `npm run build`) verification commands run offline on Windows, every test and the production build shall pass with zero Azure leftovers and zero dev-login exposure in production builds.
- E04-REQ-21 (OKR-4): WHEN the home PC or app container is stopped, requests to the Cloudflare hostname shall return a Cloudflare error page and never a cached dashboard (`Cache-Control: no-store` on `index.html`).

## Implementation Notes

- 2026-12-07: Implemented all 5 tasks; `pytest backend/tests` passes (111/111 offline on Windows Python 3.11), `frontend` Vitest passes (15/15), and `npm run build` compiles `isLocalDev` to `()=>!1` so production bundles never expose Dev Login or send `X-Dev-User`.
- Left `docker-compose.yml`, `backend/Dockerfile`, `.dockerignore`, `backend/services/telegram_service.py`, and pre-existing working-tree changes untouched.

## Plan Change Log

## Review Triage Log

**Pass 1 (quick lens):** high 0, medium 0, low 0, false 0, maybe-false 0. No findings.

## Design Notes

- `conftest.py` thread-local `socketpair` bypass: Python's `socket.socketpair()` on Windows creates a temporary listening socket on `127.0.0.1` and connects to it internally. Setting a `threading.local()` flag only for the duration of `real_socketpair(...)` lets `asyncio.ProactorEventLoop` start cleanly on Windows while still rejecting any direct `socket.connect(("127.0.0.1", 5432))` from app or test code.
- Frontend `import.meta.env.DEV`: Vite statically replaces `import.meta.env.DEV` with `false` in production builds (`npm run build`), while Vitest allows stubbing it via `vi.stubEnv('DEV', false)` (or reading `import.meta.env.DEV` cleanly).

## Verification

**Commands:**
- `uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests` -- expected: all backend tests pass offline on Windows with zero failures.
- `cd frontend && npm ci && npm test && npm run build` -- expected: all Vitest tests pass and production bundle builds cleanly.

**Manual checks (owner HITL on the home PC):**
- E04-REQ-10, 11, 14: `docker compose ps` shows only `db`, `app`, `cloudflared` with no host ports on `app`/`db`; `docker compose top app` shows 1 Uvicorn process/worker; router admin page has no port forward to the PC.
- E04-REQ-12, 13: Open Cloudflare hostname, pass Access; dashboard loads, Network tab shows `/api/...` on same origin with no `Access-Control-*` headers; `curl` with forged `X-MS-CLIENT-PRINCIPAL-NAME` and no Access cookie gets Access login page or 401.
- E04-REQ-15, 16: Restart the PC; Docker starts all 3 services automatically, Telegram session and tasks persist.
- E04-REQ-19: Secrets that were previously in `.env` / deploy scripts are rotated; `git status` confirms `.env` is ignored.
- E04-REQ-21 (OKR-4): Turn PC off and open the hostname; Cloudflare error page appears (no cached dashboard).
