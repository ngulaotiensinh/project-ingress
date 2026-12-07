---
type: epic
title: "Personal access and hosting"
parent: initiative-project-ingress
covers: [E04, CAP-7, CAP-8]
okrs: [OKR-4]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: []
refined: true
status: done
risk: high
---

# Personal access and hosting

## Description

The app (backend, listener and built dashboard) and PostgreSQL run in one Docker Compose project on the owner's home PC. The only way in is Cloudflare Tunnel behind Cloudflare Access, and the backend takes identity only from a verified Access token. This epic closes the identity-header hole before the first deploy ([PRD](../../prd-project-ingress/prd-project-ingress.md#e04-personal-access-and-hosting); spine AD-2, AD-3, AD-6, AD-7, AD-13).

## Outcome

The owner reaches the dashboard only through Cloudflare Access, and nobody without a valid Access token reaches the app.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-4 | Outage shown: time from listener stop or session death to a red banner on the dashboard | Never shown | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | 2 |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

AD-2, AD-3, AD-6, AD-7 and AD-13 in the [spine](../../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md#invariants--rules) bind this epic.

## Requirements

Personal access (CAP-7, AD-6):

- **E04-REQ-01 — Verified token:** WHEN a request reaches an `/api` route other than health, the backend shall verify the Cloudflare Access token's signature, audience and expiry.
- **E04-REQ-02 — Reject unverified:** IF the Access token is missing, malformed, expired, for another audience, or signed by an unknown key, THEN the backend shall answer 401.
- **E04-REQ-03 — Keys unreachable:** IF the backend cannot fetch the Cloudflare Access signing keys, THEN the backend shall answer 401 and log the failure.
- **E04-REQ-04 — Role from whitelist:** WHEN the token verifies, the backend shall take the role from the `users` row whose email matches the token's email.
- **E04-REQ-05 — Not whitelisted:** IF the verified email has no `users` row, THEN the backend shall answer 401.
- **E04-REQ-06 — Azure headers ignored:** The backend shall ignore every `X-MS-CLIENT-PRINCIPAL*` header.
- **E04-REQ-07 — Dev header local only:** IF `ENV` is not `local`, THEN the backend shall ignore the `X-Dev-User` header.
- **E04-REQ-08 — Owner on a fresh database:** WHEN the `users` table is empty at start, the app shall add the configured owner email with role `ADMIN`.
- **E04-REQ-09 — Logout:** WHEN the owner logs out on the dashboard, the dashboard shall end the owner's Cloudflare Access session.

Self-hosting (CAP-8, AD-2, AD-3, AD-7, AD-13):

- **E04-REQ-10 — One compose project:** The compose project shall run the app, PostgreSQL and `cloudflared` on the owner's home PC.
- **E04-REQ-11 — No published port:** The compose project shall publish no app port to the host, so only `cloudflared` reaches the app.
- **E04-REQ-12 — One origin:** WHEN the browser loads the Cloudflare hostname, the app shall serve the built dashboard and `/api` from that origin.
- **E04-REQ-13 — CORS off:** IF `ENV` is not `local`, THEN the backend shall send no CORS headers.
- **E04-REQ-14 — One listener process:** The app container shall run one process with one Uvicorn worker.
- **E04-REQ-15 — State survives restart:** WHEN the compose project restarts, the app shall keep the Telegram session file and PostgreSQL data from named volumes.
- **E04-REQ-16 — Start on boot:** WHEN Docker starts after the PC boots, the compose project shall start every service without owner action.
- **E04-REQ-17 — Schema by migration:** WHEN the app starts outside `ENV=local`, the app shall bring the PostgreSQL schema to the latest migration.
- **E04-REQ-18 — Clean image:** The app image shall contain no `.env`, `*.session`, `*.db` or `local.settings.json` file.
- **E04-REQ-19 — Secrets outside git:** The compose project shall read every secret from an env file outside git.
- **E04-REQ-20 — Azure removed:** The repo shall hold no Azure Functions files, `FUNCTIONS_WORKER_RUNTIME` branches, `azure-functions` dependency, Azure deploy scripts or Azure login calls.
- **E04-REQ-21 (OKR-4) — PC off shows:** IF the app is unreachable, THEN the Cloudflare hostname shall show an error page, never a cached dashboard.
- **E04-REQ-22 — Tests run alone:** The repo shall run the backend's automated tests with one command, without Telegram, OpenAI or Cloudflare.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **1** | Only a verified Cloudflare Access identity gets in | E04-REQ-01..09, E04-REQ-22 | — | — |
| **2** | The app runs on the home PC behind Cloudflare | E04-REQ-10..21 | INV-1 | OKR-4 |

## Done when

- A request with a forged `X-MS-CLIENT-PRINCIPAL-NAME` header and no Access token gets 401, and so does one with an expired or wrong-audience token (E04-REQ-01..07).
- The router forwards no port, and `docker compose ps` shows no host port on the app container (AD-13).
- The owner opens the site, passes Cloudflare Access, and the dashboard opens (UJ-4); after a PC restart it opens again with the Telegram session and tasks kept.
- The image holds no `.env`, `*.session`, `*.db` or `local.settings.json` file, and a code search finds no Azure leftovers (AD-3, AD-7).
- With the PC off, the site shows a Cloudflare error page, which is the owner's outage signal (OKR-4).
- The owner has rotated the secrets that were in `.env` and the deploy scripts (Solution Design risk 2), and the backend tests pass with one command.

## Boundaries

- Non-goal: no monitor outside the home PC.
- Non-goal: banner and session health belong to epic-reliable-ingestion.
- Non-goal: backups of the session and pgdata volumes stay with the owner (PRD OQ-2, before E01 ships).
- Touch point: Cloudflare Tunnel and Access — the owner configures them; owner: this epic.
- Touch point: frontend `api/` and `TaskDashboard` API base — this epic makes them call `/api` by relative path and drops Azure login; owner: epic-task-tracking-dashboard.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E04)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, sections Scope and non-goals, Epic map (E04), Deferred decisions and risks
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules (AD-2, AD-3, AD-6, AD-7, AD-13), Stack, Deferred
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (1, 2, 3, 7)
- code — backend/services/auth_service.py, backend/main.py, backend/Dockerfile, backend/routers/auth.py, frontend/src/api/auth.js

## Notes

- Saved from the PRD: the app runs in Docker on the owner's PC; PostgreSQL also runs in Docker.
- Saved from the PRD: the owner chose Cloudflare over Tailscale and over a login built into the app.
- Decision (2026-12-04): no epic PRD; the parent PRD, the spine and saved notes settle E04 at personal stakes.
- Decision (2026-12-04): no UX or architecture companion offered; personal stakes, and the spine fixes E04's contracts.
- Decision (2026-12-04): two stories, access first then hosting (`after = [1]`); story 2 is the first deploy and must not precede the identity fix; image, compose and migrations stay in one story because only one deploy proves them.
- Decision (2026-12-04): the app starts with an empty PostgreSQL; no Supabase data moves (story 2).
- Assumption: Alembic is the migration tool (spine Deferred names it); E04 adds it.
- Assumption: pytest is the test runner; the ad-hoc scripts in `test_scripts/` and `test_extraction.py` are replaced or kept as manual checks.
- Assumption: the owner email for E04-REQ-08 comes from an env setting such as `OWNER_EMAIL`.
- Assumption: logout sends the browser to Cloudflare's Access logout path (`/cdn-cgi/access/logout`).
- Assumption: the owner creates the tunnel, the Access application and the email policy in the Cloudflare dashboard; this step needs a person.
- Decision (2026-12-07): owner confirmed all live home-PC and Cloudflare Done-when checks (no port forwarding/published ports, 1 Uvicorn worker, Access login and reboot persistence, PC-off Cloudflare error page, old secrets rotated) and chose to skip the retrospective; epic closed as done.
