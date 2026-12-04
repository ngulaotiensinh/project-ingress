---
title: "Telegram Task Ingress — Initiative PRD"
template: prd
label: "Initiative PRD"
version: 1.6.0
status: final
created: "2026-12-04"
updated: "2026-12-04"
sources:
  - ../../../requirement.md
  - ../../../high_level_design.md
  - ../initiative-project-ingress.md
  - ../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md
  - ../architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md
  - codebase (backend/, frontend/) on main at 67ef3b0
---

# Telegram Task Ingress — Initiative PRD

## Table of Contents

- [Problem and users](#problem-and-users) — who has the problem, what the app is
- [OKRs](#okrs) — recall, precision, progress accuracy, outage banner
- [Scope and non-goals](#scope-and-non-goals) — runs on the home PC, Cloudflare login, what never happens
- [Invariants](#invariants) — no autonomous messages, inherited AD rules
- [Shared nouns and seams](#shared-nouns-and-seams) — message, task, comment, session; Telegram, OpenAI, Cloudflare, Postgres
- [Journeys](#journeys) — task appears, progress moves, app recovers, owner gets in
- [Capabilities Matrix](#capabilities-matrix) — CAP-1..CAP-8 to epics and OKRs
- [Epic map](#epic-map) — E01..E04, E04 first
- [Deferred decisions and risks](#deferred-decisions-and-risks) — open questions, findings, risks

## Problem and users

Reader: the owner (sole user) and the coding agents that build the epics. Inputs: [requirement.md](../../../requirement.md), [high_level_design.md](../../../high_level_design.md), the [architecture spine](../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md), the [solution design](../architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md), and the existing code.

- **Problem:** The owner cannot keep control of the work items that come up in Telegram groups.
- **What this is:** A personal app that tracks that work. It tracks every work item mentioned in the groups, whoever assigns it and whoever it is assigned to.
- **Who it serves:** The owner, for personal use.
- **Scale:** the owner is in 217 groups; 70 were active in the last 30 days, with about 260 messages a day (counted 2026-12-04). The app reads every group, never private or bot chats (OQ-3).

## OKRs

Owner's success test: the owner knows which tasks exist and how far along each one is.

**Objective 1 — The owner knows every task in the groups and how far along it is.**

| ID | Measure | Today | Passable | Good | Excellent | How measured, when read | Epics |
|---|---|---|---|---|---|---|---|
| **OKR-1 — Task recall** | Share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | E01, E02 |
| **OKR-2 — Task precision** | Share of tasks on the dashboard that are real work items | Unknown | 70% | 85% | 95% | Same weekly sample | E02 |
| **OKR-3 — Progress accuracy** | Share of open tasks whose status matches reality | Unknown | 70% | 85% | 95% | Same weekly sample | E02, E03 |
| **OKR-4 — Outage shown** | Time from listener stop or session death to a red banner on the dashboard | Never shown (session dead for months) | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | E01 |

Bands proposed by John and accepted by the owner 2026-12-04.

Progress updates: the app infers a task's progress from replies in the group, or the owner updates the progress on the dashboard. When both change a task, the latest update wins. Two statuses are enough: `PENDING` and `DONE`.

Counter-metrics: OKR-2 keeps OKR-1 honest; catching every work item by flooding the dashboard with noise does not count. A monthly OpenAI cost ceiling would also keep OKR-1 honest (OQ-4).

## Scope and non-goals

- **Runs on:** Docker on the owner's home PC, with PostgreSQL in Docker.
- **Login:** the site stays published on the internet behind a login. Cloudflare Tunnel with Cloudflare Access replaces Azure Easy Auth. The router forwards no port. Only the owner's email passes Cloudflare Access. The backend trusts identity only from a verified Cloudflare Access token.
- **Dashboard:** used in a web browser.
- **Downtime:** when the PC was off, the app reads the missed messages when it starts again (backfill).
- **Never:** the app never sends a message on its own to any Telegram chat except the owner's Saved Messages, where it may post alerts. Beyond that, the app may grow in any direction that meets the owner's needs.
- **Later:** sending a message that the owner writes, from the app to a group. Comes in when the owner asks for it.

Change to the existing product:

| Stays | Changes | Added | Must not change |
|---|---|---|---|
| Telethon listener, OpenAI extraction, `messages`/`tasks`/`comments`/`users` tables, dashboard code page for Telegram login, `ADMIN`-only Telegram endpoints | Hosting: Azure → Docker on the home PC; identity: Azure Easy Auth headers → Cloudflare Access token; database: Supabase → PostgreSQL in Docker | Backfill after downtime; session-death banner; Saved Messages alerts; progress inferred from replies | A task always links to its source message (AD-4); replies become comments, not new tasks (AD-4) |

First release: E04 alone closes the security hole before the first deploy, so it ships first and small.

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

Alerts (decided 2026-12-04): the app sends the alerts it can send to the owner's own Saved Messages. When the Telegram session dies, the dashboard shows a red banner (OKR-4). When the PC is off, the site does not load, and the owner reads that as the outage signal. No monitor runs outside the PC.

INV-1 is the only invariant the owner adds. Inherited from the [architecture spine](../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md#invariants--rules): dependency direction (AD-1), single schema owner (AD-2), ingestion pipeline order (AD-4), AI output is untrusted input (AD-5), secrets never in the repo (AD-7), API shape (AD-8). One stateful listener (AD-3) and identity (AD-6) still hold in intent, but their hosting and identity provider change (OQ-1).

## Shared nouns and seams

| Noun | What it is | Major states | Record held by |
|---|---|---|---|
| **Target group** | Any Telegram group the owner is in, including groups joined later; never a private or bot chat | joined, left | Telegram (owner's account) |
| **Message** | One raw Telegram message from a target group | stored | App database, `messages` |
| **Task** | One work item found in a message, linked to that message | `PENDING`, `DONE` | App database, `tasks` |
| **Comment** | A Telegram reply to a captured message, or a note written on the dashboard | stored | App database, `comments` |
| **Telegram session** | The login of the owner's Telegram account, a credential file | `CONNECTED`, `CODE_REQUIRED`, `DISCONNECTED` | Session file on the PC |
| **Read checkpoint** | The last message the app read in each target group, used to backfill after downtime | moves forward | App database; E01 decides the shape |
| **User** | A person allowed in, with role `USER` or `ADMIN`; today only the owner | whitelisted | App database, `users` |

```mermaid
erDiagram
  TARGET_GROUP ||--o{ MESSAGE : "contains"
  MESSAGE ||--o{ TASK : "yields"
  MESSAGE ||--o{ COMMENT : "replies"
  TASK ||--o{ COMMENT : "has"
  TARGET_GROUP ||--|| READ_CHECKPOINT : "tracks"
```

```mermaid
stateDiagram-v2
  [*] --> PENDING: task extracted (E02)
  PENDING --> DONE: reply says done (E02) or owner marks done (E03)
  DONE --> PENDING: later reply or owner reopens; latest update wins
```

| System | What crosses | Owner of the other side |
|---|---|---|
| Telegram (MTProto, owner's account) | Messages in; alerts out to the owner's Saved Messages only (INV-1) | Telegram |
| OpenAI API | Message text out; task JSON in | OpenAI |
| Cloudflare Tunnel and Access | Browser traffic in; signed identity token in | Cloudflare; the owner configures it |
| PostgreSQL | All records | Docker on the owner's PC; the owner runs it |

```mermaid
flowchart LR
  TG[(Telegram)] -->|messages| APP[App in Docker on home PC]
  APP -->|alerts to Saved Messages| TG
  APP -->|message text| OAI[(OpenAI)]
  OAI -->|task JSON| APP
  APP <--> DB[(PostgreSQL in Docker)]
  B[Owner's browser] -->|login| CF[Cloudflare Access + Tunnel]
  CF -->|request + identity token| APP
```

## Journeys

- **UJ-1 — A task appears:** someone posts a work item in a target group → the app stores the message (E01) → the app extracts the task (E02) → the owner sees the task on the dashboard (E03).
- **UJ-2 — Progress moves:** someone replies "done" to the message → the app stores the reply as a comment and sets the task to `DONE` (E02); or the owner changes the status on the dashboard (E03). The latest update wins.
- **UJ-3 — The app recovers:** the session died, or the PC was off → the dashboard shows a red banner, or the site does not load (E01) → the owner logs in to Telegram again from the dashboard (E01) → the app reads the messages it missed (E01).
- **UJ-4 — The owner gets in:** the owner opens the site → Cloudflare Access checks the owner's email → the dashboard opens (E04).

## Capabilities Matrix

| ID | Capability | Owning Epics | OKRs Moved |
|---|---|---|---|
| CAP-1 | **Group capture:** store every message from the target groups | E01 | OKR-1 |
| CAP-2 | **Backfill:** read the messages missed while the PC was off | E01 | OKR-1 |
| CAP-3 | **Session health:** red banner, Saved Messages alerts, re-login from the dashboard | E01 | OKR-4 |
| CAP-4 | **Task extraction:** every work item becomes a validated task linked to its message | E02 | OKR-1, OKR-2 |
| CAP-5 | **Progress inference:** replies set the task status; latest update wins | E02 | OKR-3 |
| CAP-6 | **Task tracking:** list, filter, change status, comment on the dashboard | E03 | OKR-3 |
| CAP-7 | **Personal access:** Cloudflare Tunnel and Access, verified identity token | E04 | — |
| CAP-8 | **Self-hosting:** Docker on the home PC with PostgreSQL; Azure leftovers removed | E04 | OKR-4 |

## Epic map

Agreed with the owner 2026-12-04. **First epic: E04**, because with a forwarded port and no Azure in front, any caller could act as `ADMIN`; the app is not deployed yet, and E04 must land before the first deploy. **Then E01**, because E02 and E03 have nothing to show until the app reads messages again.

### E01: Reliable ingestion

- Owns CAP-1, CAP-2, CAP-3. Moves OKR-1, OKR-4. Needs E04 (hosting and access).
- Delivers, for the owner: the listener stores every message from the target groups while the PC runs, and catches up after downtime.
- Check when done: turn the PC off, post in a group, turn the PC on; the message is stored. Kill the session; the banner shows within 15 minutes.

Saved for this epic:
- When the PC was off, the app reads the missed messages when it starts again.
- The owner could not enter the Telegram login code from the phone; logging in again must not need the terminal.
- Alerts go to the owner's Saved Messages; a dead session shows a red banner on the dashboard.

### E02: Complete task extraction

- Owns CAP-4, CAP-5. Moves OKR-1, OKR-2, OKR-3. Needs E01 (stored messages).
- Delivers, for the owner: every work item mentioned in the groups becomes a task linked to its message, and replies move its status.
- Check when done: the weekly sample reaches at least Passable on OKR-1, OKR-2 and OKR-3.

Saved for this epic:
- Track every work item in the groups, whoever assigns it and whoever it is assigned to.
- Progress comes from replies ("xong rồi"); the latest update wins over the owner's.

### E03: Task tracking dashboard

- Owns CAP-6. Moves OKR-3. Needs E02 (tasks) and E04 (login).
- Delivers, for the owner: one web page to see, filter, close, reopen and comment on tasks.
- Check when done: the owner closes a task in the browser, and the status holds until a later reply changes it.

Saved for this epic:
- The owner uses the dashboard in a web browser.

### E04: Personal access and hosting

- Owns CAP-7, CAP-8. Moves OKR-4 (the site not loading is the PC-off signal). Needs the spine update (OQ-1).
- Delivers, for the owner: the app and PostgreSQL run in Docker on the home PC, reached only through Cloudflare Tunnel and Access.
- Check when done: a request with a forged identity header and no Cloudflare token gets 401; no router port is open.

Saved for this epic:
- The app runs in Docker on the owner's PC; PostgreSQL also runs in Docker.
- The owner chose Cloudflare over Tailscale and over a login built into the app.

## Deferred decisions and risks

| ID | Decision or question | Owner | Needed by |
|---|---|---|---|
| OQ-1 | **Spine update:** change AD-3 (hosting) and AD-6 (identity) to Docker on the home PC and Cloudflare Access | Architect (`bmad-agent-architect`) | Before E04 starts |
| OQ-2 | **Backups:** how PostgreSQL and the Telegram session are backed up | Owner | Before E01 ships |
| OQ-3 | **Scale:** settled 2026-12-04: read every group (217; 70 active, about 260 messages a day), never private or bot chats | Owner | Settled |
| OQ-4 | **AI cost ceiling:** monthly OpenAI cost the owner accepts | Owner | Before E02 ships |
| OQ-5 | **Comment author:** comments record no author today | E03 | During E03 |

Risks:

| Risk | What is being done |
|---|---|
| **Critical:** the backend takes identity from the `X-MS-CLIENT-PRINCIPAL-NAME` header ([auth_service.py](../../../backend/services/auth_service.py)). With a forwarded port and no Azure in front, any caller could pose as `ADMIN`. | Not deployed yet (owner, 2026-12-04); E04 goes first and lands before the first deploy |
| Both Telegram session files were no longer authorized, so no messages were captured, and nothing told the owner. | Owner logged in again (2026-12-04); E01 adds the banner |
| Today an empty `TARGET_GROUPS` makes the listener read every chat, private ones included, and send them to OpenAI ([telegram_service.py](../../../backend/services/telegram_service.py)). | E01 reads groups only; the listener stays off until then |
| The database and the session live only on the home PC; a disk failure loses every task. | OQ-2 |
| Saved Messages alerts come from the owner's own account, so Telegram may not ring the phone. | Accepted by the owner; the dashboard banner covers session death |
