import logging
import os
import time
from typing import Any, Dict, Optional

import httpx
import jwt
from fastapi import Request
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import text

from shared.db_utils import get_db_session

_JWKS_CACHE_TTL_SECONDS = 3600
# If a refresh fails after the TTL, keep verifying with the last good keys for
# this long: Access keeps a rotated-out key valid for a while, and a Cloudflare
# blip should not lock the owner out.
_STALE_KEYS_GRACE_SECONDS = 24 * 3600
# After a failed fetch, wait this long before trying again, so an unreachable
# certs endpoint does not cost every request a blocking 5 s call.
_FETCH_RETRY_BACKOFF_SECONDS = 30
_jwks_cache: Dict[str, Any] = {
    "url": None,
    "keys": {},
    "expires_at": 0.0,
    "failed_url": None,
    "failed_at": 0.0,
}
# Tolerates a home PC clock slightly off from Cloudflare's (iat/nbf/exp checks).
CLOCK_SKEW_LEEWAY_SECONDS = 60
# An unknown `kid` may force a fresh key download (Access rotated its keys), but
# at most once per this many seconds, so bad tokens cannot pin worker threads on
# repeated blocking fetches.
FORCED_REFRESH_INTERVAL_SECONDS = 60
_last_forced_refresh: Dict[str, Optional[float]] = {"at": None}
# Module-level clocks so tests can move time without patching the time module
# (which the event loop shares).
_wall_clock = time.time
_monotonic = time.monotonic


class _KeyFetchError(Exception):
    """The team's Access keys could not be fetched or read."""


def is_local_env() -> bool:
    """True only when ENV is explicitly set to 'local'. Unset means not local."""
    return os.getenv("ENV", "").strip().lower() == "local"


def _get_header(req: Request, name: str) -> Optional[str]:
    """Read a header case-insensitively across Starlette Headers and test dict mocks."""
    headers = getattr(req, "headers", None)
    if not headers:
        return None
    val = headers.get(name)
    if val is not None:
        return val
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return v
    return None


def _normalize_team_host(raw_domain: str) -> str:
    host = raw_domain.strip().rstrip("/")
    if host.startswith("https://"):
        host = host[len("https://"):]
    elif host.startswith("http://"):
        host = host[len("http://"):]
    # Cloudflare's `iss` is lowercase; the issuer check is an exact string compare.
    return host.split("/")[0].lower()


def _fetch_cf_public_keys(certs_url: str, force_refresh: bool = False) -> Dict[str, Any]:
    now = _wall_clock()
    cached = _jwks_cache["keys"] if _jwks_cache["url"] == certs_url else {}
    if not force_refresh and cached and now < _jwks_cache["expires_at"]:
        return cached
    stale_ok = bool(cached) and now < _jwks_cache["expires_at"] + _STALE_KEYS_GRACE_SECONDS

    if _jwks_cache["failed_url"] == certs_url and now - _jwks_cache["failed_at"] < _FETCH_RETRY_BACKOFF_SECONDS:
        if stale_ok:
            return cached
        raise _KeyFetchError("an earlier fetch failed; retrying after the backoff")

    try:
        resp = httpx.get(certs_url, timeout=5.0)
        resp.raise_for_status()
        payload = resp.json()
        keys_by_kid: Dict[str, Any] = {}
        for jwk in payload.get("keys", []):
            kid = jwk.get("kid")
            if kid:
                keys_by_kid[kid] = RSAAlgorithm.from_jwk(jwk)
    except Exception as e:  # network, HTTP status, bad JSON, bad key
        _jwks_cache["failed_url"] = certs_url
        _jwks_cache["failed_at"] = now
        if stale_ok:
            logging.warning(f"Cloudflare Access key refresh failed, using the last good keys: {e}")
            return cached
        raise _KeyFetchError(e) from e

    _jwks_cache["url"] = certs_url
    _jwks_cache["keys"] = keys_by_kid
    _jwks_cache["expires_at"] = now + _JWKS_CACHE_TTL_SECONDS
    _jwks_cache["failed_url"] = None
    _jwks_cache["failed_at"] = 0.0
    return keys_by_kid


def _claim_forced_refresh() -> bool:
    """True if a forced key refresh may run now; records it if so."""
    now = _monotonic()
    last = _last_forced_refresh["at"]
    if last is not None and now - last < FORCED_REFRESH_INTERVAL_SECONDS:
        return False
    _last_forced_refresh["at"] = now
    return True


def _verify_cloudflare_jwt(token: str) -> Optional[str]:
    """Verify a Cloudflare Access JWT assertion and return the authenticated email."""
    raw_team_domain = os.getenv("CF_ACCESS_TEAM_DOMAIN", "").strip()
    cf_aud = os.getenv("CF_ACCESS_AUD", "").strip()
    if not raw_team_domain or not cf_aud:
        logging.error("Cloudflare Access JWT received but CF_ACCESS_TEAM_DOMAIN or CF_ACCESS_AUD is unset.")
        return None

    team_host = _normalize_team_host(raw_team_domain)
    certs_url = f"https://{team_host}/cdn-cgi/access/certs"
    expected_issuer = f"https://{team_host}"

    try:
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not kid:
            logging.warning("Cloudflare Access JWT missing 'kid' header.")
            return None

        keys = _fetch_cf_public_keys(certs_url)
        public_key = keys.get(kid)
        if public_key is None and _claim_forced_refresh():
            keys = _fetch_cf_public_keys(certs_url, force_refresh=True)
            public_key = keys.get(kid)
        if public_key is None:
            logging.warning(f"No matching Cloudflare Access public key for kid={kid}.")
            return None

        claims = jwt.decode(
            token,
            key=public_key,
            algorithms=["RS256"],
            audience=cf_aud,
            issuer=expected_issuer,
            options={"require": ["exp", "iss", "aud"]},
            leeway=CLOCK_SKEW_LEEWAY_SECONDS,
        )
        email = claims.get("email")
        if not email or not isinstance(email, str):
            logging.warning("Cloudflare Access JWT has no valid email claim.")
            return None
        return email.strip()
    except _KeyFetchError as e:
        logging.error(f"Cloudflare Access key fetch failed: {e.__cause__ or e}")
        return None
    except jwt.PyJWTError as e:
        logging.warning(f"Cloudflare Access JWT verification failed: {e}")
        return None
    except Exception as e:
        logging.error(f"Unexpected error verifying Cloudflare Access JWT: {e}")
        return None


def validate_user(req: Request):
    """
    Validates user from verified Cloudflare Access JWT (or X-Dev-User when ENV=local).
    Forged identity headers without a valid Cloudflare token are always rejected.
    Returns user dict {email, role, full_name} or None if unauthorized.
    """
    email: Optional[str] = None

    cf_jwt = _get_header(req, "Cf-Access-Jwt-Assertion")
    if not cf_jwt:
        cookies = getattr(req, "cookies", None) or {}
        cf_jwt = cookies.get("CF_Authorization")

    if cf_jwt:
        email = _verify_cloudflare_jwt(cf_jwt)

    # LOCAL DEV ONLY: impersonation header, honored only when ENV=local (AD-6)
    # and only with no Access token: a token, valid or not, always decides.
    # Anywhere else it would let any caller pose as any whitelisted user.
    dev_user = _get_header(req, "X-Dev-User")
    if not cf_jwt and dev_user:
        if is_local_env():
            email = dev_user.strip()
        else:
            logging.warning("Ignored X-Dev-User header: ENV is not 'local'.")

    if not email:
        logging.warning("No valid auth token found.")
        return None

    session = get_db_session()
    try:
        result = session.execute(
            text("SELECT email, role, full_name FROM users WHERE LOWER(email) = LOWER(:email)"),
            {"email": email},
        )
        user = result.fetchone()

        if user:
            return {
                "email": user[0],
                "role": user[1],
                "full_name": user[2],
            }
        else:
            logging.warning(f"User {email} not found in whitelist.")
            return None
    except Exception as e:
        logging.error(f"Auth DB check failed: {e}")
        return None
    finally:
        session.close()


def require_role(req: Request, role: str):
    """Dependency helper to enforce role."""
    user = validate_user(req)
    if not user:
        return False, "Unauthorized", None

    if user["role"] != role and user["role"] != "ADMIN":
        return False, "Forbidden", user

    return True, None, user
