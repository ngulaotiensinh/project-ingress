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
refined: false
risk: high
---

# Reliable ingestion

## Description

The listener stores every message from the target groups while the PC runs, reads the messages it missed while the PC was off, and makes a dead Telegram session visible. The owner logs in to Telegram again from the dashboard, without a terminal ([PRD](../../prd-project-ingress/prd-project-ingress.md#e01-reliable-ingestion); spine AD-3, AD-4, AD-9, AD-10, AD-12).

## Outcome

The owner sees every target-group message stored, even after downtime, and sees a red banner within 15 minutes when the session dies.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Task recall: share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | — |
| OKR-4 | Outage shown: time from listener stop or session death to a red banner on the dashboard | Never shown | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | — |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

## Done when

- Turn the PC off, post in a target group, turn the PC on: the message is stored once (AD-10).
- Revoke the Telegram session: the red banner shows within 15 minutes, target 5 minutes (OKR-4).
- The owner logs in to Telegram again from the dashboard, with no terminal (UJ-3).
- A code search finds one Telegram send function, and it sends only to Saved Messages (INV-1, AD-9).
- Every stored message links to its target group, so the weekly sample can measure recall (OKR-1).

## Boundaries

- Non-goal: task extraction and progress inference belong to epic-complete-task-extraction.
- Touch point: Telegram (MTProto, owner's account) — messages in, alerts out to Saved Messages; owner: this epic.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E01)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E01)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules, Capability map

## Notes

- Saved from the PRD: when the PC was off, the app reads the missed messages when it starts again.
- Saved from the PRD: the owner could not enter the Telegram login code from the phone; logging in again must not need the terminal.
- Saved from the PRD: alerts go to the owner's Saved Messages; a dead session shows a red banner on the dashboard.
- Saved from the owner (2026-12-04): read every group the owner is in, including groups joined later; never read private chats or bot chats. Today an empty `TARGET_GROUPS` makes the listener read every chat, private ones included ([telegram_service.py](../../../../backend/services/telegram_service.py)).
- Open question: backups of PostgreSQL and the Telegram session (PRD OQ-2). Owner: the user; before this epic ships.
