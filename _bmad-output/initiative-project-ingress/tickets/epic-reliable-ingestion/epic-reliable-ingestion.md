---
type: epic
title: "Reliable ingestion"
parent: initiative-project-ingress
covers: [E01, CAP-1, CAP-2, CAP-3]
okrs: [OKR-1, OKR-4]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [epic-personal-access-and-hosting]
status: done
refined: true
risk: high
---

# Reliable ingestion

## Description

The listener stores every message from the owner's Telegram groups while the PC runs, reads the messages it missed while the PC was off without duplicates, and makes a dead Telegram session visible on the dashboard. The owner logs in to Telegram again from the dashboard without a terminal ([PRD](../../prd-project-ingress/prd-project-ingress.md#e01-reliable-ingestion); spine AD-3, AD-4, AD-9, AD-10, AD-12).

## Outcome

The owner sees every target-group message stored once, even after downtime, and sees a red banner within 15 minutes (target 5 minutes) when the session dies, with terminal-free re-login from the dashboard.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Task recall: share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | 1 |
| OKR-4 | Outage shown: time from listener stop or session death to a red banner on the dashboard | Never shown | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | 2 |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

AD-3, AD-4, AD-9, AD-10 and AD-12 in the [spine](../../architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md#invariants--rules) bind this epic.

## Requirements

Group capture and idempotent backfill (CAP-1, CAP-2, AD-4, AD-10, OKR-1):

- **E01-REQ-01 — Groups only:** WHEN a Telegram message arrives, the listener shall accept messages only from groups and supergroups.
- **E01-REQ-02 — Exclude private and bot chats:** IF a chat is a private conversation, a bot chat, or a broadcast channel, THEN the listener shall ignore its messages.
- **E01-REQ-03 — Auto-include new groups:** WHILE `TARGET_GROUPS` is empty, the listener shall read every group and supergroup the owner belongs to, including newly joined groups.
- **E01-REQ-04 — Explicit group filter:** WHILE `TARGET_GROUPS` is non-empty, the listener shall read only groups whose ID or username matches `TARGET_GROUPS`.
- **E01-REQ-05 — Database deduplication:** The database shall enforce a unique constraint on `(chat_id, telegram_id)` in `messages` via an Alembic migration.
- **E01-REQ-06 — Skip duplicates safely:** IF the listener inserts a `(chat_id, telegram_id)` already in `messages`, THEN the listener shall skip it without error.
- **E01-REQ-07 (OKR-1) — Per-group read checkpoint:** WHEN the listener starts or reconnects, it shall read each target group's messages after its highest stored `telegram_id`, oldest first.
- **E01-REQ-08 — Initial window fallback:** IF a target group has no stored messages yet, THEN backfill shall read the last `TELEGRAM_BACKFILL_DAYS` days, oldest first.
- **E01-REQ-09 — Reconnect backfill:** WHEN the listener reconnects after an outage or re-login within the same process, it shall run checkpoint backfill again.

Session health, Saved Messages alerts and dashboard re-login (CAP-3, AD-9, AD-12, INV-1, OKR-4):

- **E01-REQ-10 (OKR-4) — Periodic heartbeat check:** The listener shall verify Telegram connection and authorization at least every 2 minutes and record UTC `last_heartbeat_at` in `telegram_state`.
- **E01-REQ-11 (OKR-4) — Health status API:** WHEN the dashboard calls `GET /api/auth/telegram/status`, the backend shall return `status`, `connected`, `can_submit_code`, `error`, and `last_heartbeat_at`.
- **E01-REQ-12 (OKR-4) — Dashboard outage banner:** The dashboard shall poll `/api/auth/telegram/status` at least every 30 seconds and show a red banner when disconnected or heartbeat exceeds 5 minutes.
- **E01-REQ-13 (INV-1) — Single Saved Messages sender:** Only one function in `telegram_service` shall call a Telethon send method, sending exclusively to Saved Messages (`"me"`).
- **E01-REQ-14 — Alert on operational events:** WHEN the session is authorized and a listener error or recovery occurs, the listener shall send an alert through that Saved Messages function.
- **E01-REQ-15 — Request login code from dashboard:** WHEN an `ADMIN` calls `POST /api/auth/telegram/request-code`, the backend shall request a Telegram login code and set status to `CODE_REQUIRED`.
- **E01-REQ-16 — Dashboard re-login flow:** WHEN the red banner shows `DISCONNECTED` or `CODE_REQUIRED`, the dashboard shall let an `ADMIN` request and submit the code without a terminal.

## Story Coverage Matrix

| Story | Chunky Vertical Slice | Requirements Covered | Binding Invariants | OKRs Moved |
| --- | --- | --- | --- | --- |
| **1** | Groups-only idempotent capture and checkpoint backfill | E01-REQ-01..09 | INV-1 | OKR-1 |
| **2** | Session health banner, Saved Messages alerts, and dashboard re-login | E01-REQ-10..16 | INV-1 | OKR-4 |

## Done when

- Turn the PC off, post in a target group, turn the PC on: the message is stored once (AD-10).
- Private DMs and bot chats are never stored even when `TARGET_GROUPS` is empty.
- Revoke the Telegram session: the red banner shows within 15 minutes, target 5 minutes (OKR-4).
- The owner logs in to Telegram again from the dashboard, with no terminal (UJ-3), and missed messages backfill automatically.
- A code search finds one Telegram send function, and it sends only to Saved Messages (INV-1, AD-9).
- Every stored message links to its target group, so the weekly sample can measure recall (OKR-1).

## Boundaries

- Non-goal: task extraction and progress inference belong to epic-complete-task-extraction.
- Non-goal: PostgreSQL and Telegram session backups stay with the owner outside the app (PRD OQ-2, settled 2026-12-07).
- Non-goal: Telegram 2FA remains unsupported (Solution Design risk 10).
- Touch point: Telegram (MTProto, owner's account) — messages in, alerts out to Saved Messages; owner: this epic.
- Touch point: `TaskDashboard.jsx` header/banner area — this epic adds the red Telegram outage banner and re-login trigger; owner: epic-task-tracking-dashboard.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E01)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E01)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules (AD-3, AD-4, AD-9, AD-10, AD-12), Capability map
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (4, 5, 6, 10)
- code — backend/services/telegram_service.py, backend/database.py, backend/routers/auth.py, frontend/src/hooks/useAuth.js, frontend/src/components/TaskDashboard.jsx, frontend/src/components/TelegramCodePage.jsx

## Notes

- Saved from the PRD: when the PC was off, the app reads the missed messages when it starts again.
- Saved from the PRD: the owner could not enter the Telegram login code from the phone; logging in again must not need the terminal.
- Saved from the PRD: alerts go to the owner's Saved Messages; a dead session shows a red banner on the dashboard.
- Saved from the owner (2026-12-04): read every group the owner is in, including groups joined later; never read private chats or bot chats.
- Decision (2026-12-07): PRD OQ-2 settled — the owner handles PostgreSQL and Telegram session backups outside the app; no backup script in E01.
- Decision (2026-12-07): no epic PRD, UX companion, or architecture companion needed; parent PRD, spine (AD-3, AD-4, AD-9, AD-10, AD-12), and saved notes settle E01 at personal stakes.
- Decision (2026-12-07): sliced into two sequential stories (`after = [1]`) sharing `telegram_service.py` — story 1 hardens groups-only capture and checkpoint backfill; story 2 adds heartbeat/banner, Saved Messages alert helper, and dashboard-only re-login that triggers story 1's backfill.
