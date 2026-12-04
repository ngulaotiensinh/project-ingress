---
type: epic
title: "Task tracking dashboard"
parent: initiative-project-ingress
covers: [E03, CAP-6]
okrs: [OKR-3]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [epic-complete-task-extraction]
refined: false
risk: low
---

# Task tracking dashboard

## Description

One web page, served by the backend on the Cloudflare origin, where the owner sees, filters, closes, reopens and comments on tasks ([PRD](../../prd-project-ingress/prd-project-ingress.md#e03-task-tracking-dashboard); spine AD-8, AD-11, AD-12, AD-13).

## Outcome

The owner tracks every task to done from a web browser.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 | Progress accuracy: share of open tasks whose status matches reality | Unknown | 70% | 85% | 95% | Same weekly sample | — |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

## Done when

- The owner closes a task in the browser, and the status holds until a later reply changes it (AD-11).
- Task status is validated as `PENDING|DONE`, and lists are paginated (AD-8).
- Task text renders as plain text only (AD-5).
- The weekly sample reaches at least 70% progress accuracy (OKR-3).

## Boundaries

- Non-goal: sending messages from the dashboard is parked until the owner asks for it.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E03)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E03)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules, Capability map

## Notes

- Saved from the PRD: the owner uses the dashboard in a web browser.
- Open question: comment author; comments record no author today (PRD OQ-5). Owner: this epic.
