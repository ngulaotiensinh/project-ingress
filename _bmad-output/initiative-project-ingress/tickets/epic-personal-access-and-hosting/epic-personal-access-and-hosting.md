---
type: epic
title: "Personal access and hosting"
parent: initiative-project-ingress
covers: [E04, CAP-7, CAP-8]
okrs: [OKR-4]
invariants: [INV-1]
sources: [_bmad-output/initiative-project-ingress/initiative-project-ingress.md, _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: []
refined: false
risk: high
---

# Personal access and hosting

## Description

The app (backend, listener and built dashboard) and PostgreSQL run in one Docker Compose project on the owner's home PC. The only way in is Cloudflare Tunnel behind Cloudflare Access, and the backend takes identity only from a verified Access token. This epic closes the identity-header hole before the first deploy ([PRD](../../prd-project-ingress/prd-project-ingress.md#e04-personal-access-and-hosting); spine AD-2, AD-3, AD-6, AD-7, AD-13).

## Outcome

The owner reaches the dashboard only through Cloudflare Access, and nobody without a valid Access token reaches the app.

## OKRs

| ID | Measure | Baseline | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-4 | Outage shown: time from listener stop or session death to a red banner on the dashboard | Never shown | 15 min | 5 min | 1 min | Banner timestamp against the last listener heartbeat, read on each outage | — |

## Invariants

- **INV-1 — No autonomous messages:** IF the owner did not write a message, THEN the app shall not send that message to any Telegram chat except the owner's Saved Messages.

## Done when

- A request with a forged identity header and no Cloudflare Access token gets 401.
- The router forwards no port, and the app container publishes no port to the host (AD-13).
- The owner opens the site, passes Cloudflare Access, and the dashboard opens (UJ-4).
- The image holds no `.env`, `*.session`, `*.db` or `local.settings.json` file (AD-7).
- The Azure Functions leftovers and Azure deploy scripts are gone (AD-3).
- With the PC off, the site does not load, which is the owner's outage signal (OKR-4).

## Boundaries

- Non-goal: no monitor outside the home PC.
- Touch point: Cloudflare Tunnel and Access — the owner configures them; owner: this epic.
- Non-goal: banner and session health belong to epic-reliable-ingestion.

## References

- parent — _bmad-output/initiative-project-ingress/initiative-project-ingress.md, section Capabilities (E04)
- prd — _bmad-output/initiative-project-ingress/prd-project-ingress/prd-project-ingress.md, section Epic map (E04)
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules, Capability map

## Notes

- Saved from the PRD: the app runs in Docker on the owner's PC; PostgreSQL also runs in Docker.
- Saved from the PRD: the owner chose Cloudflare over Tailscale and over a login built into the app.
- Saved from the spine: the migration tool (Alembic) and the test strategy are settled here (spine Deferred).
