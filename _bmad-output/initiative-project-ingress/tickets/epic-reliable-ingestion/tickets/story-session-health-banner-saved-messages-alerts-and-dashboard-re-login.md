---
id: 2
type: story
title: "Session health banner, Saved Messages alerts, and dashboard re-login"
parent: epic-reliable-ingestion
covers: [E01-REQ-10, E01-REQ-11, E01-REQ-12, E01-REQ-13, E01-REQ-14, E01-REQ-15, E01-REQ-16]
okrs: [OKR-4]
invariants: [INV-1]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: [1, "1.1", "1.2"]
refined: true
hitl: true
risk: high
---

# Session health banner, Saved Messages alerts, and dashboard re-login

## Description

The listener verifies session authorization every 2 minutes and publishes a UTC heartbeat, the dashboard polls every 30 seconds to show a red outage banner within 5 minutes, operational alerts use one Saved Messages sender (`INV-1`), and an `ADMIN` can re-login to Telegram purely from the dashboard without a terminal.

## Requirements

- **E01-REQ-10 (OKR-4) — Periodic heartbeat check:** The listener shall verify Telegram connection and authorization at least every 2 minutes and record UTC `last_heartbeat_at` in `telegram_state`.
- **E01-REQ-11 (OKR-4) — Health status API:** WHEN the dashboard calls `GET /api/auth/telegram/status`, the backend shall return `status`, `connected`, `can_submit_code`, `error`, and `last_heartbeat_at`.
- **E01-REQ-12 (OKR-4) — Dashboard outage banner:** The dashboard shall poll `/api/auth/telegram/status` at least every 30 seconds and show a red banner when disconnected or heartbeat exceeds 5 minutes.
- **E01-REQ-13 (INV-1) — Single Saved Messages sender:** Only one function in `telegram_service` shall call a Telethon send method, sending exclusively to Saved Messages (`"me"`).
- **E01-REQ-14 — Alert on operational events:** WHEN the session is authorized and a listener error or recovery occurs, the listener shall send an alert through that Saved Messages function.
- **E01-REQ-15 — Request login code from dashboard:** WHEN an `ADMIN` calls `POST /api/auth/telegram/request-code`, the backend shall request a Telegram login code and set status to `CODE_REQUIRED`.
- **E01-REQ-16 — Dashboard re-login flow:** WHEN the red banner shows `DISCONNECTED` or `CODE_REQUIRED`, the dashboard shall let an `ADMIN` request and submit the code without a terminal.

## Invariants & Boundaries

- Binding invariants: `INV-1` (no autonomous messages — only one function in `telegram_service.py` calls a Telethon send method, and its target is hardcoded to `"me"`).
- Must not change: `AD-6` (`POST /api/auth/telegram/request-code` and `POST /api/auth/telegram/code` remain gated behind `ADMIN`, returning 403 for `USER` and 401 without a valid Access token); Telegram 2FA remains unsupported.
- Out: external PC-off monitors (Cloudflare error page already covers PC-off in E04); task extraction changes belong to `epic-complete-task-extraction`.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E01-REQ-10, 11 | Authorized session; then unauthorized/disconnected session | Heartbeat updates `last_heartbeat_at` (UTC ISO) and `CONNECTED`; dead session transitions to `DISCONNECTED` and `/api/auth/telegram/status` returns it | Automated backend tests |
| E01-REQ-12 (OKR-4) | Status is `DISCONNECTED`, `CODE_REQUIRED`, or `last_heartbeat_at` > 5 min old | Dashboard polls every ≤ 30 s and renders the red outage banner; hides it when `CONNECTED` with fresh heartbeat | Automated frontend Vitest tests |
| E01-REQ-13, 14 (INV-1) | Operational alert triggered while authorized vs while disconnected; AST/code search across `backend/` | Authorized alert calls `client.send_message("me", ...)` only; disconnected alert skips without crashing; code search finds exactly 1 send call targeting `"me"` | Automated unit + static-check test |
| E01-REQ-15 | `POST /api/auth/telegram/request-code` as `ADMIN`, as `USER`, and unauthenticated | `ADMIN` gets 200 and `CODE_REQUIRED`; `USER` gets 403; unauthenticated gets 401 | Automated backend tests |
| E01-REQ-16 | Banner visible on `DISCONNECTED` → click Reconnect / Request Code → enter code | Dashboard requests code, opens code entry, submits code, transitions to `CONNECTED`, and triggers Story 1's checkpoint backfill | Automated frontend + backend integration test, plus owner HITL check on live home PC |

Verify: Revoke the Telegram session on the live home PC: the red banner appears on the dashboard within 5 minutes, the owner clicks reconnect, requests and submits the Telegram code from the dashboard without opening a terminal, and missed messages backfill automatically.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-reliable-ingestion/epic-reliable-ingestion.md, sections Requirements, Done when
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-6, AD-9, AD-12)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (4, 10)

## Notes

- Owner steps (hitl): revoke the Telegram session from the Telegram mobile app, confirm the red banner appears within 5–15 minutes on the live dashboard, complete dashboard-only re-login without a terminal, and confirm Saved Messages receives the recovery alert.
- Assumption: heartbeat interval defaults to 120 seconds (configurable via env for tests) and frontend poll interval is 30 seconds (worst-case 2.5 minutes, clearing OKR-4 Good = 5 minutes).
