# Deferred work

## Deferred from: code review of story-only-a-verified-cloudflare-access-identity-gets-in-plan (2026-12-04)

- On the built dashboard behind Cloudflare, a 401 from `/api/auth/me` shows the dev-user email prompt (`getLoginUrl()` returns null because the host is not Azure), and the interceptor still sends `X-Dev-User` from localStorage. A verified but non-whitelisted visitor sees a login box that can never succeed. Pre-existing; belongs to story 1.2's Azure login removal (E04-REQ-20).
