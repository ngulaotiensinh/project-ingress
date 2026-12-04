# Solution Design — Telegram Task Ingress

Audience: team and stakeholders. Binding rules are in `architecture-project-ingress-2026-11-05.md` (AD-1..AD-8).

## 1. Business
- **Problem:** tasks assigned in Telegram groups get lost in the chat flow.
- **Solution:** the system reads group messages, uses an LLM to keep only real task assignments, and shows them on a web dashboard with status and comments.
- **Users:** whitelisted internal users (`USER`, `ADMIN`).

## 2. Model
- `messages` (raw Telegram message) → `tasks` (0..n per message). `comments` come from Telegram replies or from the dashboard. `users` is the access whitelist.
- Task states: `PENDING` → `DONE`.

## 3. Architecture

```mermaid
sequenceDiagram
  participant TG as Telegram
  participant L as Listener (Telethon)
  participant AI as OpenAI
  participant DB as Postgres
  participant UI as Dashboard
  TG->>L: NewMessage
  L->>DB: save message
  alt reply to a known message
    L->>DB: save comment
  else new message
    L->>AI: extract_tasks(text)
    AI-->>L: tasks JSON
    L->>DB: save tasks
  end
  UI->>DB: GET /api/tasks (via API)
```

| Component | Hosting | Notes |
| --- | --- | --- |
| React SPA | Azure Static Web Apps | Easy Auth (AAD) |
| FastAPI + listener | Azure App Service (Linux) | One instance only (AD-3) |
| DB | Supabase Postgres | SQLite for local dev |

## 4. Risks and decisions

| # | Risk | Severity | Action |
| --- | --- | --- | --- |
| 1 | Live secrets (OpenAI key, DB password, Telegram `API_HASH`, phone number) are in `.env` and `deploy_code.sh` | **Critical** | Rotate all of them. Move to App Settings or Key Vault. Add `.gitignore` before any `git init` |
| 2 | `X-Dev-User` header accepted in every environment, so anyone can impersonate any whitelisted email | **Critical** | Gate on `ENV=local` (AD-6) |
| 3 | `anon.session` (Telegram account credential) is in the project tree and in the deploy zip | High | Store it on persistent storage outside the repo. Exclude it from the zip |
| 4 | App Service F1 free tier idles the app, so the listener stops | High | Use a Basic or higher plan with Always On, or a container worker |
| 5 | Azure Functions legacy files (`function_app.py`, `host.json`, env branches) remain | Medium | Delete them. App Service is the only target |
| 6 | No migrations, no message dedup, `print` logging, no real tests | Medium | See Deferred in the spine |
| 7 | `status` and `due_date` are unvalidated strings; the `PUT /status` endpoint accepts any value | Medium | AD-8 |
| 8 | Telegram 2FA is unsupported (accepted); the ingestion account must have 2FA off | Accepted | The session file is therefore high-value (see #3) |

## 5. Assumptions (to confirm)
- A single group of users, with low message volume.
- Azure App Service is the only target (confirmed). Azure Functions is no longer used.
- Telegram 2FA is not supported (confirmed).
- Package versions come from the lock/pin files and were not re-verified against the web.
