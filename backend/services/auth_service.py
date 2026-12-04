"""
Identity for every /api route (AD-6).

Cloudflare Access authenticates the browser and forwards a signed token in the
`Cf-Access-Jwt-Assertion` header. This module verifies that token against the
team's Access keys (RS256 signature, audience, issuer, expiry), then looks the
email up in the `users` whitelist for the role. Every failure yields `None`,
which the router dependency turns into 401: fail closed.

Azure `X-MS-CLIENT-PRINCIPAL*` headers are ignored. `X-Dev-User` is honored only
with no token and `ENV=local`.
"""
import logging
import os
import threading
import time
from typing import Optional

import jwt
from fastapi import HTTPException, Request
from sqlalchemy import text

from database import User
from shared.db_utils import get_db_session

logger = logging.getLogger(__name__)

ACCESS_TOKEN_HEADER = "Cf-Access-Jwt-Assertion"
DEV_USER_HEADER = "X-Dev-User"
# Cloudflare Access signs with RS256. Never accept HS256 or `alg: none`.
ALLOWED_ALGORITHMS = ["RS256"]
REQUIRED_CLAIMS = ["exp", "aud", "iss", "email"]
JWKS_FETCH_TIMEOUT_SECONDS = 10
# Tolerates a home PC clock slightly off from Cloudflare's (iat/nbf/exp checks).
CLOCK_SKEW_LEEWAY_SECONDS = 60
# An unknown `kid` may force a fresh key download (Access rotated its keys), but
# at most once per this many seconds per certs URL, so bad tokens cannot pin
# worker threads on repeated blocking fetches.
FORCED_REFRESH_INTERVAL_SECONDS = 60

# One cached JWKS client per certs URL; PyJWKClient caches the key set itself.
_jwks_clients: dict = {}
# Monotonic time of the last forced refresh, per certs URL.
_last_forced_refresh: dict = {}
_jwks_lock = threading.Lock()


class _KeyFetchError(Exception):
    """The team's Access keys could not be fetched or read."""


def is_local_env() -> bool:
    """True only when ENV is explicitly set to 'local'. Unset means not local."""
    return os.getenv("ENV", "").strip().lower() == "local"


def _team_domain() -> str:
    """CF_ACCESS_TEAM_DOMAIN without scheme or trailing slash, read at call time."""
    domain = os.getenv("CF_ACCESS_TEAM_DOMAIN", "").strip()
    for prefix in ("https://", "http://"):
        if domain.lower().startswith(prefix):
            domain = domain[len(prefix):]
    return domain.rstrip("/").lower()


def _jwks_client(team_domain: str) -> jwt.PyJWKClient:
    url = f"https://{team_domain}/cdn-cgi/access/certs"
    with _jwks_lock:
        client = _jwks_clients.get(url)
        if client is None:
            client = jwt.PyJWKClient(url, timeout=JWKS_FETCH_TIMEOUT_SECONDS)
            _jwks_clients[url] = client
        return client


def _signing_keys(client: jwt.PyJWKClient, refresh: bool = False):
    try:
        return client.get_signing_keys(refresh=refresh)
    except Exception as e:  # network, bad JSON, empty key set: all fail closed
        raise _KeyFetchError(e) from e


def _signing_key_for(client: jwt.PyJWKClient, token: str):
    """The Access key whose `kid` matches the token header.

    Raises jwt.PyJWTError for a bad token and _KeyFetchError when the key set
    itself cannot be fetched.
    """
    kid = jwt.get_unverified_header(token).get("kid")
    if not kid:
        raise jwt.InvalidTokenError("token header has no 'kid'")
    for key in _signing_keys(client):
        if key.key_id == kid:
            return key
    # Unknown kid: Access may have rotated its keys. Refresh once, but no more
    # often than FORCED_REFRESH_INTERVAL_SECONDS per certs URL.
    if not _claim_forced_refresh(client.uri):
        raise jwt.InvalidTokenError(
            f"no Access signing key matches kid {kid!r} (key refresh throttled)"
        )
    for key in _signing_keys(client, refresh=True):
        if key.key_id == kid:
            return key
    raise jwt.InvalidTokenError(f"no Access signing key matches kid {kid!r}")


def _claim_forced_refresh(url: str) -> bool:
    """True if a forced refresh of `url` may run now; records it if so."""
    now = time.monotonic()
    with _jwks_lock:
        last = _last_forced_refresh.get(url)
        if last is not None and now - last < FORCED_REFRESH_INTERVAL_SECONDS:
            return False
        _last_forced_refresh[url] = now
        return True


def _verify_access_token(token: str) -> Optional[str]:
    """Returns the verified email from a Cloudflare Access token, or None."""
    team_domain = _team_domain()
    audience = os.getenv("CF_ACCESS_AUD", "").strip()
    if not team_domain or not audience:
        logger.error(
            "Cloudflare Access is not configured: CF_ACCESS_TEAM_DOMAIN and "
            "CF_ACCESS_AUD must both be set; rejecting the request."
        )
        return None

    try:
        signing_key = _signing_key_for(_jwks_client(team_domain), token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=ALLOWED_ALGORITHMS,
            audience=audience,
            issuer=f"https://{team_domain}",
            options={"require": REQUIRED_CLAIMS},
            leeway=CLOCK_SKEW_LEEWAY_SECONDS,
        )
    except _KeyFetchError as e:
        logger.error("Cloudflare Access key fetch failed: %s", e.__cause__ or e)
        return None
    except jwt.PyJWTError as e:
        logger.warning("Rejected Cloudflare Access token: %s", e)
        return None
    except Exception as e:  # anything unexpected still fails closed
        logger.error("Cloudflare Access token verification error: %s", e)
        return None

    email = claims.get("email")
    if not isinstance(email, str) or not email.strip():
        logger.warning("Rejected Cloudflare Access token: no usable email claim")
        return None
    return email.strip()


def _identity_email(req: Request) -> Optional[str]:
    token = req.headers.get(ACCESS_TOKEN_HEADER)
    if token:
        return _verify_access_token(token)

    # LOCAL DEV ONLY: impersonation header, honored only with no token and ENV=local.
    dev_user = req.headers.get(DEV_USER_HEADER)
    if dev_user:
        if is_local_env():
            return dev_user.strip() or None
        logger.warning("Ignored %s header: ENV is not 'local'.", DEV_USER_HEADER)
        return None

    logger.warning("No Cloudflare Access token on the request.")
    return None


def _lookup_user(email: str) -> Optional[dict]:
    session = get_db_session()
    try:
        result = session.execute(
            text("SELECT email, role, full_name FROM users WHERE lower(email) = lower(:email)"),
            {"email": email},
        )
        user = result.fetchone()
        if not user:
            logger.warning("User %s not found in whitelist.", email)
            return None
        return {"email": user[0], "role": user[1], "full_name": user[2]}
    except Exception as e:
        logger.error("Auth DB check failed: %s", e)
        return None
    finally:
        session.close()


def validate_user(req: Request):
    """
    Returns the user dict {email, role, full_name} for a verified, whitelisted
    identity, or None. The result is memoized on request.state, so the router
    dependency and the endpoint share one key and DB lookup.
    """
    if getattr(req.state, "auth_checked", False):
        return req.state.auth_user

    user = None
    try:
        email = _identity_email(req)
        if email:
            user = _lookup_user(email)
    except Exception as e:  # fail closed
        logger.error("Authentication failed unexpectedly: %s", e)
        user = None

    req.state.auth_user = user
    req.state.auth_checked = True
    return user


def require_user(request: Request) -> dict:
    """Router dependency: 401 unless the request carries a verified, whitelisted identity."""
    user = validate_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def require_role(req: Request, role: str):
    """Dependency helper to enforce role."""
    user = validate_user(req)
    if not user:
        return False, "Unauthorized", None

    if user['role'] != role and user['role'] != 'ADMIN':
        return False, "Forbidden", user

    return True, None, user


def seed_owner() -> None:
    """On an empty `users` table, adds OWNER_EMAIL as ADMIN. Otherwise changes nothing."""
    session = get_db_session()
    try:
        if session.execute(text("SELECT COUNT(*) FROM users")).scalar():
            return
        owner = os.getenv("OWNER_EMAIL", "").strip().lower()
        if not owner:
            logger.warning("OWNER_EMAIL is not set and the users table is empty; no owner seeded.")
            return
        session.add(User(email=owner, role="ADMIN"))
        session.commit()
        logger.info("Seeded owner %s as ADMIN.", owner)
    except Exception as e:
        session.rollback()
        logger.error("Owner seeding failed: %s", e)
    finally:
        session.close()
