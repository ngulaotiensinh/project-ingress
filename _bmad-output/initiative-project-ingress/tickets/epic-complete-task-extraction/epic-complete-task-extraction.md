---
type: epic
title: "Complete task extraction"
parent: initiative-project-ingress
covers: [E02, CAP-4, CAP-5]
okrs: [OKR-1, OKR-2, OKR-3]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [epic-reliable-ingestion]
refined: false
risk: medium
---

# Complete task extraction

## Description

Every work item mentioned in the target groups becomes a validated task linked to its message, whoever assigns it and whoever it is assigned to. Replies move the task status, and the change with the latest event time wins ([PRD](../../prd-project-ingress/prd-project-ingress.md#e02-complete-task-extraction); spine AD-4, AD-5, AD-10, AD-11, AI boundaries).

## Outcome

The owner finds every real work item from the groups as a task with the right status, at least at Passable on OKR-1, OKR-2 and OKR-3.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Task recall: share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | — |
| OKR-2 | Task precision: share of tasks on the dashboard that are real work items | Unknown | 70% | 85% | 95% | Same weekly sample | — |
| OKR-3 | Progress accuracy: share of open tasks whose status matches reality | Unknown | 70% | 85% | 95% | Same weekly sample | — |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

## Done when

- The weekly sample reaches at least 80% recall (OKR-1), 70% precision (OKR-2) and 70% progress accuracy (OKR-3).
- Malformed AI output is logged and skipped, and the listener keeps running (AD-5).
- A backfilled reply older than the owner's last change does not override that change (AD-11).
- The model name comes from config, and a monthly spend cap is in place.

## Boundaries

- Non-goal: the dashboard screens belong to epic-task-tracking-dashboard.
- Touch point: OpenAI API — extraction and progress inference; owner: this epic.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E02)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E02)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules, Capability map

## Notes

- Saved from the PRD: track every work item in the groups, whoever assigns it and whoever it is assigned to.
- Saved from the PRD: progress comes from replies ("xong rồi"); the latest update wins over the owner's.
- Open question: number of target groups and messages per day (PRD OQ-3). Owner: the user, after the Telegram login works; before this epic starts.
- Open question: monthly OpenAI cost ceiling (PRD OQ-4). Owner: the user; before this epic ships.
