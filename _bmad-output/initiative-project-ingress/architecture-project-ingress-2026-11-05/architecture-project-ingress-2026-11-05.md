---
name: 'Telegram Task Ingress'
title: 'Telegram Task Ingress — Architecture Spine'
type: architecture-spine
template: arch-spine
version: 1.0.0
purpose: build-substrate
altitude: initiative
paradigm: 'Layered modular monolith (routers → services → data) with one stateful ingestion worker, self-hosted in Docker behind Cloudflare'
scope: 'Whole system: FastAPI backend serving the React dashboard, Telethon ingestion, OpenAI extraction, PostgreSQL, Docker Compose on the owner''s home PC, Cloudflare Tunnel and Access'
status: final
created: '2026-11-05'
updated: '2026-12-04'
binds: []
sources: ['../prd-project-ingress/prd-project-ingress.md', '../initiative-project-ingress.md', '../../../high_level_design.md', '../../../requirement.md', 'codebase scan (main at 85de730)']
companions: ['SOLUTION-DESIGN.md']
---

# Architecture Spine — Telegram Task Ingress

## Table of Contents

- [Context and inherited invariants](#context-and-inherited-invariants) — PRD, OKR bounds, INV-1
- [Coupling radar](#coupling-radar) — cross-epic signals from the PRD's saved notes
- [Design Paradigm](#design-paradigm) — layers, compose topology, dependency direction
- [AI and probabilistic boundaries](#ai-and-probabilistic-boundaries) — extraction and progress inference
- [Invariants & Rules](#invariants--rules) — AD-1..AD-13
- [Consistency Conventions](#consistency-conventions) — naming, formats, cross-cutting
- [Stack](#stack) — pinned and to-pin versions
- [Structural Seed](#structural-seed) — deployment, operations, ERD
- [Capability map](#capability-map) — epics to modules and ADs
- [Deferred](#deferred) — what waits for an epic

## Context and inherited invariants

Driven by the [Initiative PRD](../prd-project-ingress/prd-project-ingress.md) of the [initiative](../initiative-project-ingress.md). Update of 2026-12-04 settles the PRD's spine update (OQ-1): hosting moves from Azure to Docker on the owner's home PC, and identity moves from Azure Easy Auth to Cloudflare Access.

| PRD item | Bound the spine must clear |
|---|---|
| Task recall (OKR-1) | Passable 80%, Good 90% |
| Task precision (OKR-2) | Passable 70%, Good 85% |
| Progress accuracy (OKR-3) | Passable 70%, Good 85% |
| Outage shown (OKR-4) | Passable 15 min, Good 5 min from listener stop or session death to the red banner |
| No autonomous messages (INV-1) | Binary: the app sends nothing except owner-written messages and alerts to the owner's Saved Messages |

Shared nouns come from the PRD: target group, message, task, comment, Telegram session, read checkpoint, user. Brownfield conventions below are ratified from the code.

## Coupling radar

Swept from the PRD's `Saved for this epic` notes; only signals more than one epic touches.

| Signal | Epics | Settled by |
|---|---|---|
| Owner identity and the `ADMIN` role gate both the dashboard and the Telegram re-login | E01, E03, E04 | AD-6 |
| Backfill and live capture write the same messages; duplicates would double tasks | E01, E02 | AD-10 |
| Status changes come from replies and from the owner, in any arrival order | E02, E03 | AD-11 |
| Session health drives both the banner and the Saved Messages alerts | E01, E03 | AD-12 |
| The only outbound Telegram path | E01, later owner-written sends | AD-9 |
| Frontend and API share one origin behind Cloudflare | E03, E04 | AD-13 |

## Design Paradigm

Layered modular monolith. The backend is one deployable that also serves the built React dashboard. Dependencies point downward only. The Telegram listener is a long-lived background task inside the backend process.

```mermaid
flowchart TD
  FE[React SPA, served by the backend] -->|same origin /api| R[routers/ tasks, auth]
  R --> S[services/ auth, ai, telegram]
  R --> D[database.py + schemas.py]
  S --> D
  D --> U[shared/db_utils engine and session]
  S -->|Telethon| TG[(Telegram)]
  S -->|openai| AI[(OpenAI)]
  U --> DB[(PostgreSQL in Docker / SQLite dev)]
```

Auth backbone: Cloudflare Access authenticates; `auth_service` verifies the Access token and looks up the `users` whitelist for the role (AD-6). Telemetry hooks for the OKRs: `telegram_state` with a heartbeat timestamp (OKR-4); `messages` and `tasks` linked by `message_id` for the weekly recall and precision sample (OKR-1, OKR-2); status event times on tasks (OKR-3).

## AI and probabilistic boundaries

- **Probabilistic steps:** (1) task extraction from a new message (E02); (2) progress inference from a reply: "done", "not done" or "no change" (E02).
- **Deterministic code keeps control:** auth, persistence, status commits (AD-11), and every Telegram send (AD-9). The LLM never chooses a recipient or triggers a send.
- **Contract and validation:** AD-5. Malformed output: log and skip the message; the listener keeps running. Inference with no clear answer: no status change.
- **Model routing:** one model name from config (`OPENAI_MODEL`), no literal in code. No fallback model; on OpenAI outage the message stays stored and E02 decides whether to re-extract later.
- **Eval gate:** the PRD's weekly sample is the regression check; a prompt or model change ships only if the next sample stays at or above Passable on OKR-1, OKR-2 and OKR-3.
- **Spend:** the monthly cap waits for the owner's AI cost ceiling (PRD OQ-4); E02 adds the cap before it ships. Backfill after long downtime is the main spend spike.
- **Data out:** message text goes to OpenAI; the owner accepted this (PRD invariants name no restriction).

## Invariants & Rules

### AD-1 — Dependency direction [ADOPTED]
- **Binds:** backend
- **Prevents:** routers holding business logic; services importing routers; circular imports.
- **Rule:** `routers → services → database → shared`. Routers do HTTP and validation only. Only `shared/db_utils` creates engines and sessions.

### AD-2 — Single database, single schema owner [ADOPTED, amended 2026-12-04]
- **Binds:** all persistence
- **Prevents:** two components with divergent table shapes; implicit schema drift.
- **Rule:** Models live only in `database.py`. `DB_URL` selects PostgreSQL (`postgresql+pg8000`, the Postgres container in the compose project) or the SQLite dev fallback. Supabase is no longer used. `users` is a whitelist table the owner manages. Schema changes go through migrations (Deferred: tool choice). `create_all` is for dev only.

### AD-3 — One stateful Telegram listener on the home PC [ADOPTED, amended 2026-12-04]
- **Binds:** ingestion, deployment (E01, E04)
- **Prevents:** two listeners on one session (session conflict, duplicate tasks); a session file baked into an image.
- **Rule:** One Docker Compose project on the owner's PC runs the app (backend, listener and dashboard), PostgreSQL and `cloudflared`. The app runs one process with one Uvicorn worker, so exactly one process holds the Telethon session. The session file and the database live on named volumes, never in the image. Azure is not a target: remove `function_app.py`, `host.json`, `local.settings.json`, the `FUNCTIONS_WORKER_RUNTIME` branches, `azure-functions` and the Azure deploy scripts.
- **Why:** the PRD fixes self-hosting on the home PC; one worker keeps the single-session rule without a separate worker service.

### AD-4 — Ingestion pipeline order [ADOPTED]
- **Binds:** `telegram_service`, `ai_service`
- **Prevents:** lost messages; orphan tasks; replies becoming duplicate tasks.
- **Rule:** (1) filter by `TARGET_GROUPS` → (2) persist the `messages` row → (3) if it replies to a known message, store a `comments` row, run progress inference (AI boundaries), and stop → (4) otherwise call `extract_tasks` → (5) persist `tasks` with `message_id`. A task always links to its source message. Backfilled messages take the same path.

### AD-5 — AI output is untrusted input
- **Binds:** `ai_service`, `Task` (E02)
- **Prevents:** malformed or hostile LLM output reaching the DB or the UI.
- **Rule:** The extraction contract is `{"tasks":[{title, description, assignee, due_date(YYYY-MM-DD|null)}]}`. Validate it with pydantic before persist. Failures are logged and the message is skipped, never crashing the listener. The model name comes from config, not a literal. The frontend renders task text as plain text only.

### AD-6 — Identity via Cloudflare Access plus DB whitelist [ADOPTED, amended 2026-12-04]
- **Binds:** all `/api` routes except health (E01, E03, E04)
- **Prevents:** header spoofing; access by anyone who reaches the app without passing Cloudflare.
- **Rule:** `auth_service` reads the `Cf-Access-Jwt-Assertion` header and verifies the token signature against the team's Cloudflare Access keys, plus its audience and expiry. The email in the verified token is looked up in `users` for the role (`USER|ADMIN`). `auth_service` ignores every `X-MS-CLIENT-PRINCIPAL*` header. `X-Dev-User` is honored only when `ENV=local`. `/auth/telegram/code` and other Telegram admin endpoints require `ADMIN`.
- **Why:** owner's choice: Cloudflare authenticates, the whitelist stays as a second gate if a Cloudflare policy is misconfigured.

### AD-7 — Secrets never in the repo, scripts or images
- **Binds:** all
- **Prevents:** credential leakage (Telegram session, API hash, OpenAI key, DB password, Cloudflare tunnel token).
- **Rule:** Secrets come from an env file outside git, passed to the compose project. `.env`, `*.session`, `*.db` are git-ignored. A `.dockerignore` excludes `.env`, `*.session`, `*.db`, `local.settings.json` and `__pycache__` from every image. Telegram 2FA is unsupported by design: the ingestion account must have 2FA disabled, so the session file is treated like a password.

### AD-8 — API shape
- **Binds:** routers, frontend `api/`
- **Prevents:** per-endpoint inconsistency.
- **Rule:** All routes sit under `/api`. Task `status` is an enum (`PENDING|DONE`) validated at the router. `due_date` is ISO `YYYY-MM-DD` (currently a free string). Errors use FastAPI `HTTPException` with `detail`. Lists are paginated with `skip` and `limit`.

### AD-9 — One outbound Telegram path
- **Binds:** `telegram_service` (E01, later owner-written sends)
- **Prevents:** any code path sending a message the owner did not write (INV-1).
- **Rule:** Only one function in `telegram_service` may call a Telethon send method. Until an owner-written-send feature exists, that function sends only to the owner's Saved Messages (`"me"`). No other module calls Telethon send methods.

### AD-10 — Idempotent capture and backfill
- **Binds:** `telegram_service`, `messages` (E01, E02)
- **Prevents:** duplicate messages and duplicate tasks when live capture and backfill overlap; gaps after downtime.
- **Rule:** A message is unique by (`chat_id`, `telegram_id`), enforced by a database constraint; a duplicate insert is skipped, not an error. Each target group has a read checkpoint: the highest `telegram_id` stored. On start, the listener reads each group's messages after its checkpoint, oldest first, through the AD-4 pipeline, before it relies on live events.

### AD-11 — Task status: latest event wins
- **Binds:** `tasks`, `ai_service`, routers (E02, E03)
- **Prevents:** a backfilled old reply overwriting a newer owner decision; arrival order deciding status.
- **Rule:** Each task stores its status and the event time of the change that set it. A change applies only if its event time is later than the stored one. Event time of a reply: the Telegram message date. Event time of an owner change: the time of the owner's request. All times UTC.

### AD-12 — Session health is observable
- **Binds:** `telegram_service`, status endpoint, dashboard (E01, E03)
- **Prevents:** a dead session going unnoticed (OKR-4).
- **Rule:** The listener checks authorization at least every 2 minutes and records the result and a heartbeat time in `telegram_state`. The status endpoint returns that state. The dashboard polls it at least every 30 seconds and shows the red banner when the state is not `CONNECTED` or the heartbeat is older than 5 minutes. The listener sends an alert to Saved Messages (AD-9) only when the session still works.
- **Why:** 2 min + 30 s worst case clears OKR-4 Good (5 min).

### AD-13 — One origin, no published port
- **Binds:** deployment, frontend (E03, E04)
- **Prevents:** CORS and cookie mismatches; a path to the app that skips Cloudflare.
- **Rule:** The backend serves the built React app and `/api` from one origin, one Cloudflare hostname. The app container publishes no port to the host; only `cloudflared` on the compose network reaches it. The frontend calls `/api` by relative path. CORS stays off outside `ENV=local`.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Python snake_case modules; tables are plural lowercase (`tasks`, `messages`, `comments`, `users`); React components PascalCase `.jsx` |
| Data & formats | Integer PKs; UTC timestamps; `chat_id` and `telegram_id` as external ids, not PKs; status event times in UTC (AD-11) |
| State & cross-cutting | Listener status and heartbeat in the module-level `telegram_state`; use `logging` not `print`; config via env; one session per request, closed in `finally`; Telegram sends only through the AD-9 function |

## Stack

| Name | Version |
| --- | --- |
| Python / FastAPI | Python 3.11 image; fastapi 0.109.0 (pinned; not web-verified) |
| Telethon | 1.34.0 |
| SQLAlchemy / pg8000 | 2.0.25 / 1.30.1 |
| OpenAI SDK | `>=1.12.0` (unpinned — pin it in E02) |
| React / Vite / Tailwind | 19.2 / 7.2 / 3.4 |
| Datastore | PostgreSQL container (prod), SQLite (dev); image version pinned in E04, not yet web-verified |
| Edge | Cloudflare Tunnel (`cloudflared` container) and Cloudflare Access; version pinned in E04, not yet web-verified |
| JWT verification | A JWT library with JWKS support, chosen and pinned in E04 |
| Hosting | Docker Compose on the owner's home PC |

## Structural Seed

```mermaid
flowchart LR
  U[Owner's browser] --> CFA[Cloudflare Access]
  CFA --> CFT[Cloudflare Tunnel]
  subgraph PC[Owner's home PC — Docker Compose]
    CFD[cloudflared] --> APP[app: FastAPI + React + Telethon listener]
    APP --> PG[(PostgreSQL)]
    V1[(volume: session)] --- APP
    V2[(volume: pgdata)] --- PG
  end
  CFT --> CFD
  APP --> TG[(Telegram MTProto)]
  APP --> OAI[(OpenAI API)]
```

```mermaid
erDiagram
  messages ||--o{ tasks : "yields"
  messages ||--o{ comments : "replies"
  tasks ||--o{ comments : "has"
  read_checkpoints ||--o{ messages : "marks per group"
  users
```

Operations:
- **Environments:** `local` (SQLite or the compose Postgres, `X-Dev-User` allowed) and the home PC compose project (no `ENV=local`).
- **Envelope:** one owner, low message volume; no scaling. The PC being off is planned downtime, covered by backfill (AD-10).
- **Backups:** owner's call (PRD OQ-2); the session and pgdata volumes are what must be backed up.
- **Cost:** OpenAI is the only metered dependency; cap waits on PRD OQ-4.

```text
backend/  main.py  database.py  schemas.py  routers/  services/  shared/  Dockerfile  .dockerignore
frontend/src/  components/  hooks/  api/
docker-compose.yml   (E04)
```

## Capability map

| Epic | Module or location | Governing ADs |
|---|---|---|
| E01 Reliable ingestion | `services/telegram_service.py`, status endpoint in `routers/auth.py` | AD-3, AD-4, AD-9, AD-10, AD-12 |
| E02 Complete task extraction | `services/ai_service.py`, `database.py` | AD-4, AD-5, AD-10, AD-11 |
| E03 Task tracking dashboard | `frontend/src/`, `routers/tasks.py` | AD-8, AD-11, AD-12, AD-13 |
| E04 Personal access and hosting | `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `services/auth_service.py`, `main.py` | AD-2, AD-3, AD-6, AD-7, AD-13 |

## Deferred

| Item | Owner | Why it can wait / revisit when |
| --- | --- | --- |
| Migration tool (Alembic) | E04 | Needed before the first schema change after the first deploy; AD-10 and AD-11 add columns |
| Read checkpoint storage shape | E01 | Table or column; AD-10 fixes only the behavior |
| Exact status-event columns | E02 | AD-11 fixes only the rule |
| Re-extraction of messages skipped during an OpenAI outage | E02 | When outages show up in the logs |
| AI spend cap | E02 | After the owner sets the cost ceiling (PRD OQ-4) |
| Backups of the session and pgdata volumes | Owner | PRD OQ-2, before E01 ships |
| Comment author | E03 | PRD OQ-5 |
| Observability beyond the heartbeat (structured logs, metrics) | E01 | When the owner relies on it daily |
| Test strategy | E04 | Currently only ad-hoc scripts; set before E01 |
