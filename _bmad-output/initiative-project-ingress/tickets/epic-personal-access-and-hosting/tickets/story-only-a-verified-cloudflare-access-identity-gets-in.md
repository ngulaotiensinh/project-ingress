---
id: 1
type: story
title: "Only a verified Cloudflare Access identity gets in"
parent: epic-personal-access-and-hosting
covers: [E04-REQ-01, E04-REQ-02, E04-REQ-03, E04-REQ-04, E04-REQ-05, E04-REQ-06, E04-REQ-07, E04-REQ-08, E04-REQ-09, E04-REQ-22]
context: [_bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md, _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md]
after: []
refined: true
hitl: false
risk: high
---

# Only a verified Cloudflare Access identity gets in

## Description

The backend admits a request only with a valid Cloudflare Access token for a whitelisted email, the owner is seeded as ADMIN on an empty database, and logout ends the Access session. It also sets up the one-command backend test suite that story 2 reuses.

## Requirements

- **E04-REQ-01 — Verified token:** WHEN a request reaches an `/api` route other than `/api/health`, the backend shall verify the `Cf-Access-Jwt-Assertion` token's signature, audience and expiry.
- **E04-REQ-01 — Health stays open:** WHEN a request reaches `/api/health`, the backend shall answer 200 without a token.
- **E04-REQ-02 — Reject unverified:** IF the token is missing, malformed, expired, for another audience, or signed by an unknown key, THEN the backend shall answer 401.
- **E04-REQ-03 — Keys unreachable:** IF the backend cannot fetch the Cloudflare Access signing keys, THEN the backend shall answer 401.
- **E04-REQ-03 — Keys failure logged:** IF the backend cannot fetch the Cloudflare Access signing keys, THEN the backend shall log the failure.
- **E04-REQ-04 — Role from whitelist:** WHEN the token verifies, the backend shall take the role from the `users` row whose email matches the token's email.
- **E04-REQ-05 — Not whitelisted:** IF the verified email has no `users` row, THEN the backend shall answer 401.
- **E04-REQ-06 — Azure headers ignored:** The backend shall ignore every `X-MS-CLIENT-PRINCIPAL*` header.
- **E04-REQ-07 — Dev header local only:** IF `ENV` is not `local`, THEN the backend shall ignore the `X-Dev-User` header.
- **E04-REQ-07 — Dev header in local mode:** WHILE `ENV` is `local`, the backend shall accept `X-Dev-User` in place of a token.
- **E04-REQ-08 — Owner on a fresh database:** WHEN the app starts with an empty `users` table, the app shall add the configured owner email with role `ADMIN`.
- **E04-REQ-08 — Existing users kept:** WHEN the app starts with a non-empty `users` table, the app shall leave the table unchanged.
- **E04-REQ-09 — Logout:** WHEN the owner clicks logout outside `ENV=local`, the dashboard shall send the browser to the Cloudflare Access logout path.
- **E04-REQ-22 — Tests run alone:** The repo shall run the backend's automated tests with one command, without Telegram, OpenAI or Cloudflare.

## Invariants & Boundaries

- Binding invariants: none beyond the epic; this story sends no Telegram message.
- Must not change: Telegram admin endpoints (`/api/auth/telegram/code`) answer 403 for a verified `USER` (AD-6).
- Must not change: a whitelisted `ADMIN` keeps the access a `USER` has.
- Out: Azure login and Azure leftovers in the frontend and `main.py` belong to story 2 (E04-REQ-20).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| E04-REQ-01 | Valid token, owner email in `users` as `ADMIN`, `GET /api/auth/me` | 200 with the owner's email and role `ADMIN` | Automated test with a test signing key |
| E04-REQ-01 | Each `/api` route, no token | 401 on every route except `/api/health`, which answers 200 | Automated test over the app's route list |
| E04-REQ-02 | Token expired; wrong audience; signed by another key; garbage string | 401 each | Automated negative tests |
| E04-REQ-03 | Signing-key fetch fails | 401 and one logged error | Automated test with the key fetch failing |
| E04-REQ-05 | Valid token for an email not in `users` | 401 | Automated test |
| E04-REQ-06 | `X-MS-CLIENT-PRINCIPAL-NAME: owner@…`, no token | 401 | Automated test |
| E04-REQ-07 | `X-Dev-User: owner@…`, no token, `ENV` unset; then `ENV=local` | 401; then 200 as the owner | Automated tests |
| E04-REQ-08 | Start with empty `users`, owner email set; start again with rows present | One `ADMIN` row for the owner; second start changes nothing | Automated test |
| E04-REQ-09 | Click logout on the dashboard outside local mode | Browser goes to `/cdn-cgi/access/logout` | Manual check in the browser, or a frontend unit test |
| E04-REQ-22 | One test command on a machine with no Telegram, OpenAI or Cloudflare access | All tests pass | Run the command |

Verify: Run the backend tests with one command: a forged `X-MS-CLIENT-PRINCIPAL-NAME` header, an expired token and a wrong-audience token each get 401, and a valid token for the owner gets the owner's role.

## References

- parent — _bmad-output/initiative-project-ingress/tickets/epic-personal-access-and-hosting/epic-personal-access-and-hosting.md, sections Requirements, Notes
- architecture — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/architecture-project-ingress-2026-11-05.md (AD-6, Stack: JWT verification)
- companion — _bmad-output/initiative-project-ingress/architecture-project-ingress-2026-11-05/SOLUTION-DESIGN.md, section Risks and decisions (1)

## Notes

- Assumption: the team domain and audience come from env settings such as `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD`; `.env.example` lists them with `OWNER_EMAIL`.
- Assumption: tests sign their own tokens with a test key, so no Cloudflare account is needed; pytest is the runner (epic Notes).
- Assumption: the JWT library with JWKS support is chosen and pinned here (spine Stack).
- Extra check for high risk: before story 2 deploys, a reviewer lists every route in the app and confirms each one goes through the token check except `/api/health`.
