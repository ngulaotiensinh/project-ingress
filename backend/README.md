# Backend

FastAPI app for Telegram task ingress. Every `/api` route except `/api/health`
requires a verified Cloudflare Access identity whose email is in the `users`
table (AD-6).

## Run the tests

From the repo root, one command, no Telegram, OpenAI or Cloudflare access needed:

```bash
uv run --python 3.11 --with-requirements backend/requirements.txt pytest backend/tests
```

Each test builds an isolated app on a temporary SQLite database with the
Telegram listener disabled, signs its own tokens with a test RSA key, and fakes
the Cloudflare key download. A shared fixture refuses outbound network
connections, so nothing can reach the database in the repo's `.env`.

The Azure-leftover check scans files on disk, so a git-ignored
`backend/local.settings.json` left from the Azure days makes it fail; delete
that local file.

Frontend logout tests: `cd frontend && npm test`.

## Cloudflare Access settings

Set these in the env file (see the repo's `.env.example`):

- `CF_ACCESS_TEAM_DOMAIN` — your Zero Trust team domain, such as
  `myteam.cloudflareaccess.com` (Zero Trust dashboard → Settings → Custom
  Pages / team domain). Signing keys come from
  `https://<team domain>/cdn-cgi/access/certs`.
- `CF_ACCESS_AUD` — the Application Audience (AUD) tag of the Access
  application in front of the app (Access → Applications → your app →
  Overview).
- `OWNER_EMAIL` — added as `ADMIN` on the first start, when `users` is empty.

Without `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD`, every request with a token
gets 401. `ENV=local` lets the dashboard on localhost send `X-Dev-User` instead
of a token; never set it on the home PC (the default there is `production`).
