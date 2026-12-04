# Solution Design — Telegram Task Ingress

Audience: the owner and the coding agents. Binding rules are in `architecture-project-ingress-2026-11-05.md` (AD-1..AD-13). Product decisions are in the [Initiative PRD](../prd-project-ingress/prd-project-ingress.md). Updated 2026-12-04 for self-hosting.

## 1. Business
- **Problem:** the owner loses track of work items assigned in Telegram groups.
- **Solution:** the system reads group messages, uses an LLM to keep every real work item, infers progress from replies, and shows the tasks on a web dashboard with status and comments.
- **Users:** the owner, for personal use; the `users` whitelist keeps roles `USER` and `ADMIN`.

## 2. Model
- `messages` (raw Telegram message, unique per chat and message id) → `tasks` (0..n per message). `comments` come from Telegram replies or from the dashboard. `users` is the access whitelist. A read checkpoint per target group drives backfill.
- Task states: `PENDING` ⇄ `DONE`; the change with the latest event time wins (AD-11).

## 3. Architecture

```mermaid
sequenceDiagram
  participant TG as Telegram
  participant L as Listener (Telethon)
  participant AI as OpenAI
  participant DB as PostgreSQL
  participant UI as Dashboard (via Cloudflare)
  Note over L: on start: backfill each group after its checkpoint
  TG->>L: NewMessage
  L->>DB: save message (skip duplicate)
  alt reply to a known message
    L->>DB: save comment
    L->>AI: infer progress
    L->>DB: set status if event is newer
  else new message
    L->>AI: extract_tasks(text)
    AI-->>L: tasks JSON (validated)
    L->>DB: save tasks
  end
  UI->>DB: GET /api/tasks (via API)
```

| Component | Hosting | Notes |
| --- | --- | --- |
| React SPA | Served by the backend container | Same origin as `/api` (AD-13) |
| FastAPI + listener | Docker on the owner's home PC | One process, one worker (AD-3); no published port |
| cloudflared | Docker on the owner's home PC | Only route in; Cloudflare Access in front (AD-6) |
| DB | PostgreSQL in Docker | Named volume; SQLite for local dev |

## 4. Risks and decisions

| # | Risk | Severity | Action |
| --- | --- | --- | --- |
| 1 | Without Azure in front, the `X-MS-CLIENT-PRINCIPAL-NAME` header can be forged, so any caller can pose as `ADMIN` | **Critical** | AD-6: verify the Cloudflare Access token; E04 lands before the first deploy |
| 2 | Live secrets were in `.env` and `deploy_code.sh` | **Critical** | Rotate them; keep secrets in the env file outside git (AD-7); delete the Azure deploy scripts (AD-3) |
| 3 | `Dockerfile` runs `COPY . .` with no `.dockerignore`, so `anon.session`, `local.settings.json` and `tasks.db` enter the image | High | AD-7: add `.dockerignore`; session on a named volume (AD-3) |
| 4 | Both Telegram session files are no longer authorized; nothing captured, nothing reported | High | Owner logs in again; AD-12 banner |
| 5 | The PC is off for hours, so messages are missed | Medium | AD-10 backfill from the read checkpoint |
| 6 | Session and database live only on the home PC | Medium | Owner decides backups (PRD OQ-2) |
| 7 | Azure Functions leftovers (`function_app.py`, `host.json`, env branches) remain | Medium | Delete them (AD-3, E04) |
| 8 | No migrations, `print` logging, no real tests | Medium | See Deferred in the spine |
| 9 | `status` and `due_date` are unvalidated strings | Medium | AD-8 |
| 10 | Telegram 2FA is unsupported (accepted); the ingestion account must have 2FA off | Accepted | The session file is a credential (AD-7) |
| — | `X-Dev-User` accepted in every environment | Fixed | Gated on `ENV=local` (merged in PR #1) |

## 5. Assumptions
- One owner, low message volume.
- Docker Compose on the home PC is the only target (confirmed 2026-12-04). Azure is no longer used.
- Telegram 2FA is not supported (confirmed).
- Package versions come from the pin files and were not re-verified against the web.
