---
name: 'Telegram Task Ingress'
title: 'Telegram Task Ingress — Architecture Spine'
type: architecture-spine
purpose: build-substrate
altitude: initiative
paradigm: 'Layered modular monolith (routers → services → data) with one stateful ingestion worker'
scope: 'Whole system: FastAPI backend, Telethon ingestion, OpenAI extraction, Postgres/SQLite, React dashboard, Azure deployment'
status: final
created: '2026-11-05'
updated: '2026-11-05'
binds: []
sources: ['high_level_design.md', 'requirement.md', 'codebase scan']
companions: ['SOLUTION-DESIGN.md']
---

# Architecture Spine — Telegram Task Ingress

## Design Paradigm

Layered modular monolith. The backend is one deployable. Dependencies point downward only. The Telegram listener is a long-lived background task inside the backend process.

```mermaid
flowchart TD
  FE[frontend React SPA] -->|HTTPS /api| R[routers/ tasks, auth]
  R --> S[services/ auth, ai, telegram]
  R --> D[database.py + schemas.py]
  S --> D
  D --> U[shared/db_utils engine and session]
  S -->|Telethon| TG[(Telegram)]
  S -->|openai| AI[(OpenAI)]
  U --> DB[(Postgres prod / SQLite dev)]
```

## Invariants & Rules

### AD-1 — Dependency direction [ADOPTED]
- **Binds:** backend
- **Prevents:** routers holding business logic; services importing routers; circular imports.
- **Rule:** `routers → services → database → shared`. Routers do HTTP and validation only. Only `shared/db_utils` creates engines and sessions.

### AD-2 — Single database, single schema owner [ADOPTED]
- **Binds:** all persistence
- **Prevents:** two components with divergent table shapes; implicit schema drift.
- **Rule:** Models live only in `database.py`. `DB_URL` selects Postgres (`postgresql+pg8000`) or the SQLite dev fallback. `users` is an externally managed whitelist table. Schema changes go through migrations (Deferred: tool choice). `create_all` is for dev only.

### AD-3 — One stateful Telegram listener [ADOPTED]
- **Binds:** ingestion, deployment
- **Prevents:** two listeners on one session (Telegram session conflict, duplicate tasks); running ingestion on stateless compute.
- **Rule:** Exactly one process holds the Telethon session. Azure Functions is not a target. It runs on App Service, which is the only hosting target. Remove `function_app.py`, `host.json` and the `FUNCTIONS_WORKER_RUNTIME` branches. The listener always starts with the app. The session file lives on persistent storage. The API may scale out only if the listener is split into its own worker.

### AD-4 — Ingestion pipeline order [ADOPTED]
- **Binds:** `telegram_service`, `ai_service`
- **Prevents:** lost messages; orphan tasks; replies becoming duplicate tasks.
- **Rule:** (1) filter by `TARGET_GROUPS` → (2) persist the `messages` row → (3) if it replies to a known message, store a `comments` row and stop → (4) otherwise call `extract_tasks` → (5) persist `tasks` with `message_id`. A task always links to its source message.

### AD-5 — AI output is untrusted input
- **Binds:** `ai_service`, `Task`
- **Prevents:** malformed or hostile LLM output reaching the DB or the UI.
- **Rule:** The contract is `{"tasks":[{title, description, assignee, due_date(YYYY-MM-DD|null)}]}`. Validate it with pydantic before persist. Failures are logged and the message is skipped, never crashing the listener. Model name comes from config, not a literal. Frontend renders task text as plain text only.

### AD-6 — Identity via Azure Easy Auth plus DB whitelist [ADOPTED]
- **Binds:** all `/api` routes except health
- **Prevents:** unauthenticated access; header spoofing.
- **Rule:** Identity comes only from Azure-injected `X-MS-CLIENT-PRINCIPAL*`, then a `users` lookup (role `USER|ADMIN`). `X-Dev-User` is honored only when `ENV=local`. It is currently unconditional, which is a defect. `/auth/telegram/code` and other Telegram admin endpoints require `ADMIN`.

### AD-7 — Secrets never in the repo or scripts
- **Binds:** all
- **Prevents:** credential leakage (Telegram session, API hash, OpenAI key, DB password).
- **Rule:** Secrets come from environment, Key Vault or App Settings only. `.env`, `*.session`, `*.db` and `local.settings.json` are git-ignored. Deploy scripts reference secret stores, not literals. Telegram 2FA is unsupported by design: the ingestion account must have 2FA disabled, so its session file is high-value. The `.session` is a credential for the user account and is treated like a password.

### AD-8 — API shape
- **Binds:** routers, frontend `api/`
- **Prevents:** per-endpoint inconsistency.
- **Rule:** All routes sit under `/api`. Task `status` is an enum (`PENDING|DONE`) validated at the router. `due_date` is ISO `YYYY-MM-DD` (currently a free string). Errors use FastAPI `HTTPException` with `detail`. Lists are paginated with `skip` and `limit`.

## Consistency Conventions

| Concern | Convention |
| --- | --- |
| Naming | Python snake_case modules; tables are plural lowercase (`tasks`, `messages`, `comments`, `users`); React components PascalCase `.jsx` |
| Data & formats | Integer PKs; UTC timestamps (`datetime.utcnow`); `chat_id` and `telegram_id` as external ids, not PKs |
| State & cross-cutting | Listener status in the module-level `telegram_state`; use `logging` not `print`; config via env; one session per request, closed in `finally` |

## Stack

| Name | Version |
| --- | --- |
| Python / FastAPI | fastapi 0.109.0 (pinned; not web-verified) |
| Telethon | 1.34.0 |
| SQLAlchemy / pg8000 | 2.0.25 / 1.30.1 |
| OpenAI SDK | `>=1.12.0` (unpinned — pin it) |
| React / Vite / Tailwind | 19.2 / 7.2 / 3.4 |
| Datastore | Postgres (Supabase) prod, SQLite dev |
| Hosting | Azure App Service only (Linux, F1 in scripts) + Static Web Apps |

## Structural Seed

```mermaid
flowchart LR
  U[User] --> SWA[Azure Static Web Apps: React + Easy Auth]
  SWA -->|/api| APP[Azure App Service: FastAPI + Telethon listener]
  APP --> PG[(Supabase Postgres)]
  APP --> TG[(Telegram MTProto)]
  APP --> OAI[(OpenAI API)]
```

```mermaid
erDiagram
  messages ||--o{ tasks : "yields"
  messages ||--o{ comments : "replies"
  tasks ||--o{ comments : "has"
  users
```

```text
backend/  main.py  database.py  schemas.py  routers/  services/  shared/
frontend/src/  components/  hooks/  api/
```

## Deferred

| Item | Why it can wait / revisit when |
| --- | --- |
| Migration tool (Alembic) | Needed before the first prod schema change after go-live |
| Message dedup and idempotency (unique `chat_id` + `telegram_id`) | Add when the listener restarts or backfills |
| Split listener into a separate worker | When the API needs more than 1 instance |
| Observability (structured logs, metrics, alerts on `telegram_state`) | Before relying on it operationally |
| AI cost and rate limiting, retries | When message volume grows |
| Test strategy | Currently only ad-hoc scripts |
