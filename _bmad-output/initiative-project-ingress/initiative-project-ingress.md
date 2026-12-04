---
type: initiative
title: "Tasks assigned in Telegram groups are captured and tracked on a dashboard"
sources: [requirement.md, high_level_design.md]
companions: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: []
risk: medium
---

# Tasks assigned in Telegram groups are captured and tracked on a dashboard

## Description

Messages from configured Telegram groups are read by a user-account client, an LLM keeps only real task assignments, and the resulting tasks are stored with their source message and shown to whitelisted users on a web dashboard with status and comments (`requirement.md`; solution design, section Business).

## Outcome

Team members stop losing tasks assigned in Telegram chat flow: every real assignment appears on one dashboard where it can be tracked to done.

## Invariants

The binding architecture decisions live in the spine; each is held here by handle.

- **AD-1 — Dependency direction:** routers → services → database → shared.
- **AD-2 — Single database, single schema owner:** models only in `database.py`.
- **AD-3 — One stateful Telegram listener:** exactly one process holds the Telethon session.
- **AD-4 — Ingestion pipeline order:** filter → persist message → reply becomes comment → extract → persist tasks.
- **AD-5 — AI output is untrusted input:** validate before persist.
- **AD-6 — Identity via Azure Easy Auth plus DB whitelist:** `X-Dev-User` only when `ENV=local`; Telegram admin endpoints require `ADMIN`.
- **AD-7 — Secrets never in the repo or scripts.**
- **AD-8 — API shape:** all routes under `/api`, enum status, ISO dates, paginated lists.

## Done when

Drafted from `requirement.md`; to be confirmed when a PRD exists.

- Messages posted in the configured Telegram groups are stored, and the real task assignments among them become tasks linked to their source message.
- Informational messages, questions and status reports produce no task.
- A reply to a captured message appears as a comment on its task.
- Whitelisted users see the tasks on the dashboard, mark them done, and add comments.

## References

- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, sections Invariants & Rules (AD-1..AD-8)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, sections Business and Risks and decisions
- source — requirement.md
- source — high_level_design.md, sections Components and Data Flow

## Notes

- Open question: there is no PRD yet, so this initiative has no numbered Requirements, OKRs or epics; John (`bmad-agent-pm`) writes the PRD and Sofia (`bmad-agent-po`) slices it into epics and stories. Owner: the user.
- Assumption: "Done when" above is drafted from `requirement.md` and stands until the PRD sets measurable goals.
