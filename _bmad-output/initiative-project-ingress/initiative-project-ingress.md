---
type: initiative
title: "Tasks assigned in Telegram groups are captured and tracked on a dashboard"
okrs: [OKR-1, OKR-2, OKR-3, OKR-4]
sources: [_bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, requirement.md, high_level_design.md]
companions: [_bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: []
status: in-progress
risk: high
---

# Tasks assigned in Telegram groups are captured and tracked on a dashboard

## Description

A personal app reads every Telegram group the owner is in, turns every work item mentioned there into a task linked to its message, infers progress from replies, and shows the tasks on a web dashboard. It runs in Docker on the owner's home PC behind Cloudflare Tunnel and Access ([PRD](prd-project-ingress/prd-project-ingress.md); [spine](architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md)).

## Outcome

The owner knows which tasks exist in the groups and how far along each one is, at Good on OKR-1 to OKR-4.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Children |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 | Task recall: share of real work items in the groups that appear as tasks | Unknown; 0 while the session is dead | 80% | 90% | 97% | Owner compares one day of group messages with the dashboard, weekly | E01, E02 |
| OKR-2 | Task precision: share of tasks on the dashboard that are real work items | Unknown | 70% | 85% | 95% | Same weekly sample | E02 |
| OKR-3 | Progress accuracy: share of open tasks whose status matches reality | Unknown | 70% | 85% | 95% | Same weekly sample | E02, E03 |
| OKR-4 | Outage shown: time from listener stop or session death to a red banner on the dashboard | Never shown | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | E01 |

## Capabilities

| ID | Capability / Workstream | Owning Children | OKRs Moved |
| --- | --- | --- | --- |
| CAP-1 | **Group capture:** store every message from the target groups | E01 | OKR-1 |
| CAP-2 | **Backfill:** read the messages missed while the PC was off | E01 | OKR-1 |
| CAP-3 | **Session health:** red banner, Saved Messages alerts, re-login from the dashboard | E01 | OKR-4 |
| CAP-4 | **Task extraction:** every work item becomes a validated task linked to its message | E02 | OKR-1, OKR-2 |
| CAP-5 | **Progress inference:** replies set the task status; latest update wins | E02 | OKR-3 |
| CAP-6 | **Task tracking:** list, filter, change status, comment on the dashboard | E03 | OKR-3 |
| CAP-7 | **Personal access:** Cloudflare Tunnel and Access, verified identity token | E04 | — |
| CAP-8 | **Self-hosting:** Docker on the home PC with PostgreSQL; Azure leftovers removed | E04 | OKR-4 |
| E01 | **Reliable ingestion:** CAP-1, CAP-2, CAP-3 | epic-reliable-ingestion | OKR-1, OKR-4 |
| E02 | **Complete task extraction:** CAP-4, CAP-5 | epic-complete-task-extraction | OKR-1, OKR-2, OKR-3 |
| E03 | **Task tracking dashboard:** CAP-6 | epic-task-tracking-dashboard | OKR-3 |
| E04 | **Personal access and hosting:** CAP-7, CAP-8 | epic-personal-access-and-hosting | OKR-4 |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

Architecture rules AD-1..AD-13 bind every epic; they live in the [spine](architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md#invariants--rules).

## Done when

- The owner's weekly sample reaches at least Passable on OKR-1 (80%), OKR-2 (70%) and OKR-3 (70%).
- With the Telegram session revoked, the dashboard shows the red banner within 15 minutes (OKR-4).
- A message posted while the PC was off appears as stored after the PC starts again.
- A request without a valid Cloudflare Access token gets 401, and the router forwards no port.
- A code search finds one Telegram send function, and it sends only to Saved Messages (INV-1).

## Boundaries

- Non-goal: the app sends no message on its own to any chat except the owner's Saved Messages.
- Non-goal: no monitor runs outside the home PC; the site not loading is the PC-off signal.
- Parked: sending a message the owner writes, from the app to a group; comes in when the owner asks for it.
- Touch point: Telegram (MTProto, owner's account) — messages in, alerts out; owner: E01.
- Touch point: OpenAI API — extraction and progress inference; owner: E02.
- Touch point: Cloudflare Tunnel and Access — configured by the owner; owner: E04.

## References

- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, sections OKRs, Capabilities Matrix, Epic map
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules (AD-1..AD-13), Capability map
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions
- source — requirement.md
- source — high_level_design.md, sections Components and Data Flow

## Notes

- Decision (2026-12-04): the spine update the PRD asked for (OQ-1) is settled by the merged spine; AD-2, AD-3, AD-6 amended, AD-9..AD-13 added.
- Decision (2026-12-04): epics adopted verbatim from the PRD Epic map; build order E04, E01, E02, E03.
- Decision (2026-12-07): PRD OQ-2 settled; the owner handles PostgreSQL and Telegram session backups outside the app.
- Decision (2026-12-04): PRD OQ-3 settled; the app reads every group the owner is in, including groups joined later, never private or bot chats; 217 groups, 70 active, about 260 messages a day.
- Open question: monthly OpenAI cost ceiling (PRD OQ-4). Owner: the user; before E02 ships.
- Open question: comment author (PRD OQ-5). Owner: E03.
