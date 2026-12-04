---
id: 2
type: story
title: "The app runs on the home PC behind Cloudflare"
parent: epic-personal-access-and-hosting
covers: [E04-REQ-10, E04-REQ-11, E04-REQ-12, E04-REQ-13, E04-REQ-14, E04-REQ-15, E04-REQ-16, E04-REQ-17, E04-REQ-18, E04-REQ-19, E04-REQ-20, E04-REQ-21]
okrs: [OKR-4]
invariants: [INV-1]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [1]
refined: true
hitl: true
risk: high
---

# The app runs on the home PC behind Cloudflare

## Description

The app, PostgreSQL and cloudflared run in one Docker Compose project on the home PC that starts on boot, keeps its state on volumes, and is reachable only through Cloudflare, with Azure leftovers gone; it deploys story 1's identity check and extends its test suite. The owner sets up the Cloudflare tunnel and Access policy, checks the router, rotates the old secrets, and runs the PC off/on check.

## Requirements

- **E04-REQ-10 — One compose project:** The compose project shall run the app, PostgreSQL and `cloudflared` as its only services.
- **E04-REQ-11 — No published port:** The compose project shall publish no app or PostgreSQL port to the host.
- **E04-REQ-11 — Tunnel is the way in:** WHEN `cloudflared` receives a request for the hostname, `cloudflared` shall forward it to the app over the compose network.
- **E04-REQ-12 — Dashboard served:** WHEN the browser requests a non-`/api` path on the hostname, the app shall serve the built dashboard.
- **E04-REQ-12 — Relative API calls:** The dashboard shall call the backend at the relative path `/api`.
- **E04-REQ-13 — CORS off:** IF `ENV` is not `local`, THEN the backend shall send no CORS headers.
- **E04-REQ-14 — One listener process:** The app container shall run one process with one Uvicorn worker.
- **E04-REQ-15 — Session kept:** WHEN the compose project restarts, the app shall read the Telegram session file from a named volume.
- **E04-REQ-15 — Data kept:** WHEN the compose project restarts, PostgreSQL shall keep its data on a named volume.
- **E04-REQ-16 — Start on boot:** WHEN Docker starts after the PC boots, the compose project shall start every service without owner action.
- **E04-REQ-17 — Schema by migration:** WHEN the app starts outside `ENV=local`, the app shall bring the PostgreSQL schema to the latest migration.
- **E04-REQ-17 — Failed migration stops start:** IF a migration fails, THEN the app shall exit with the error logged.
- **E04-REQ-18 — Clean image:** The app image shall contain no `.env`, `*.session`, `*.db` or `local.settings.json` file.
- **E04-REQ-19 — Secrets outside git:** The compose project shall read every secret, the tunnel token included, from an env file outside git.
- **E04-REQ-20 — Azure removed:** The repo shall hold no `function_app.py`, `host.json`, `azure-functions` dependency or Azure deploy script.
- **E04-REQ-20 — No Azure branches:** The backend shall hold no `FUNCTIONS_WORKER_RUNTIME` branch.
- **E04-REQ-20 — No Azure login:** The dashboard and backend shall make no `/.auth/` call or redirect.
- **E04-REQ-21 (OKR-4) — PC off shows:** IF the app is unreachable, THEN the hostname shall show a Cloudflare error page, never a cached dashboard.

## Invariants & Boundaries

- Binding invariants: `INV-1` (no autonomous messages); the `telegram_service` changes here add no Telegram send path.
- Must not change: story 1's token check, whitelist and test suite; the Telegram listener's message handling.
- Out: the red banner and session health (epic-reliable-ingestion); backups of the volumes (PRD OQ-2).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E04-REQ-10, 11 | `docker compose ps` on the home PC | Three services; no host port on the app or PostgreSQL | Owner runs the command |
| E04-REQ-11 | Router admin page | No port forward to the PC | Owner checks |
| E04-REQ-12, 13 | Open the hostname, pass Access | Dashboard loads; its API calls go to `/api` on the same host; responses carry no `Access-Control-*` header | Owner in the browser, devtools Network tab |
| E04-REQ-12 | `curl` the hostname with a forged `X-MS-CLIENT-PRINCIPAL-NAME` and no Access cookie | Cloudflare Access login page or 401, never task data | Owner runs the command |
| E04-REQ-14 | Process list in the app container | One Uvicorn process, one worker | `docker compose top app` |
| E04-REQ-15, 16 | Restart the PC, wait for Docker | All services up without owner action; session file still on the volume; tasks still listed | Owner restarts the PC |
| E04-REQ-17 | Start the app on an empty PostgreSQL; start with a broken migration | Schema at the latest migration; on the broken one, the app exits with the error in its log | Automated test or owner run |
| E04-REQ-18 | List files in the built image | None of the forbidden files | Script in the test suite |
| E04-REQ-19 | `git status` and the compose file | The env file is ignored by git; no secret value in tracked files | Owner checks; code search |
| E04-REQ-20 | Code search for `FUNCTIONS_WORKER_RUNTIME`, `azure`, `/.auth/` | No match outside docs | Code search |
| E04-REQ-21 (OKR-4) | Turn the PC off, open the hostname | Cloudflare error page | Owner checks |

Verify: The owner opens the Cloudflare hostname, passes Access, and the dashboard opens; after a PC restart it opens again with the Telegram session file and tasks kept; with the PC off, the hostname shows a Cloudflare error page.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-personal-access-and-hosting/epic-personal-access-and-hosting.md, sections Requirements, Done when, Notes
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-2, AD-3, AD-7, AD-13, Structural Seed, Stack)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (2, 3, 7)

## Notes

- Owner steps (hitl): create the tunnel and put its token in the env file; create the Access application with an email policy for the owner only; confirm the router forwards no port; set Docker to start when the PC starts; rotate the secrets that were in `.env` and the deploy scripts (Solution Design risk 2); run the restart and PC-off checks.
- Assumption: Alembic is the migration tool, and the first migration matches the current models (epic Notes).
- Assumption: the PostgreSQL and `cloudflared` image versions are pinned here (spine Stack).
- Decision (2026-12-04): the app starts with an empty PostgreSQL; no tasks or messages move from Supabase.
- Extra check for high risk: after the deploy, the owner repeats story 1's forged-header and no-token requests against the live hostname.
