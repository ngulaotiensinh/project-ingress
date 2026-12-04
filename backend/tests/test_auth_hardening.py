"""Cloudflare Access hardening from the story 1.1 code review (E04-REQ-01..07).

Builds on the isolated app and token helpers in test_e04_auth_and_hosting.py.
"""
import base64
import hashlib
import hmac
import json
import logging
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from test_e04_auth_and_hosting import _add_user, _generate_rsa_pair, isolated_app  # noqa: F401

TEAM = "team.cloudflareaccess.com"
AUD = "aud-test"
OWNER = "owner@divm.stream"
MEMBER = "member@divm.stream"


def _token(priv, email=OWNER, *, kid="test-kid-1", aud=AUD, iss=f"https://{TEAM}",
           exp_offset=300, iat_offset=0, drop=(), algorithm="RS256"):
    now = int(time.time())
    claims = {"email": email, "aud": [aud], "iss": iss, "exp": now + exp_offset,
              "iat": now + iat_offset, "nbf": now + iat_offset}
    for name in drop:
        claims.pop(name, None)
    headers = {"kid": kid} if kid else {}
    return jwt.encode(claims, priv, algorithm=algorithm, headers=headers)


def _serve_keys(monkeypatch, *key_lists):
    """httpx.get returns each JWKS key list in turn (the last repeats); returns the call log."""
    calls = []

    class Resp:
        def __init__(self, keys):
            self._keys = keys

        def raise_for_status(self):
            pass

        def json(self):
            return {"keys": self._keys}

    def fake_get(url, *args, **kwargs):
        keys = key_lists[min(len(calls), len(key_lists) - 1)]
        calls.append(url)
        return Resp(keys)

    monkeypatch.setattr(httpx, "get", fake_get)
    return calls


@pytest.fixture
def app_env(isolated_app, monkeypatch):  # noqa: F811
    """Production-mode app with the owner (ADMIN) and a member (USER), Access keys served."""
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", TEAM)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    main_mod, database, db_utils, auth_service = isolated_app
    _add_user(db_utils, database, OWNER, role="ADMIN", full_name="Owner")
    _add_user(db_utils, database, MEMBER, role="USER", full_name="Member")
    priv, jwk = _generate_rsa_pair()
    calls = _serve_keys(monkeypatch, [jwk])
    return {
        "client": TestClient(main_mod.app),
        "main": main_mod,
        "auth_service": auth_service,
        "priv": priv,
        "jwk": jwk,
        "calls": calls,
    }


def _me(env, token, **extra_headers):
    return env["client"].get("/api/auth/me", headers={"Cf-Access-Jwt-Assertion": token, **extra_headers})


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


# --- Accepted tokens ---------------------------------------------------------------


def test_email_lookup_is_case_insensitive(app_env):
    resp = _me(app_env, _token(app_env["priv"], "Owner@DIVM.stream"))
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == OWNER


def test_uppercase_team_domain_still_verifies(app_env, monkeypatch):
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "Team.CloudflareAccess.COM")
    assert _me(app_env, _token(app_env["priv"])).status_code == 200


def test_small_clock_skew_is_tolerated(app_env):
    assert _me(app_env, _token(app_env["priv"], iat_offset=30)).status_code == 200


# --- Rejected tokens ---------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.cloudflareaccess.com"},
        {"kid": None},
        {"drop": ("email",)},
        {"drop": ("exp",)},
        {"exp_offset": -600},
    ],
    ids=["wrong_issuer", "no_kid", "no_email", "no_exp", "expired_beyond_leeway"],
)
def test_bad_token_is_401_without_error_log(app_env, caplog, overrides):
    caplog.set_level(logging.WARNING)
    assert _me(app_env, _token(app_env["priv"], **overrides)).status_code == 401
    assert not _errors(caplog)


@pytest.mark.parametrize("email", [[OWNER], 42, {"address": OWNER}, ""], ids=["list", "int", "dict", "empty"])
def test_non_string_or_empty_email_claim_is_rejected(app_env, email):
    assert _me(app_env, _token(app_env["priv"], email)).status_code == 401


def test_hs256_and_alg_none_are_rejected(app_env):
    claims = {"email": OWNER, "aud": AUD, "iss": f"https://{TEAM}", "exp": 9999999999}
    hs = jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": "test-kid-1"})
    none = jwt.encode(claims, None, algorithm="none", headers={"kid": "test-kid-1"})
    assert _me(app_env, hs).status_code == 401
    assert _me(app_env, none).status_code == 401


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_hs256_signed_with_the_access_public_key_is_rejected(app_env):
    """Classic key confusion: HMAC-sign with the RSA public key's PEM as the secret."""
    public_pem = app_env["priv"].public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT", "kid": "test-kid-1"}
    claims = {"email": OWNER, "aud": [AUD], "iss": f"https://{TEAM}", "iat": now, "exp": now + 300}
    signing_input = f"{_b64url(json.dumps(header).encode())}.{_b64url(json.dumps(claims).encode())}"
    signature = hmac.new(public_pem, signing_input.encode(), hashlib.sha256).digest()
    assert _me(app_env, f"{signing_input}.{_b64url(signature)}").status_code == 401


# --- Key rotation and the forced-refresh cap ----------------------------------------


def test_rotated_key_is_picked_up_by_one_refresh(app_env, monkeypatch):
    new_priv, new_jwk = _generate_rsa_pair("rotated-kid")
    calls = _serve_keys(monkeypatch, [app_env["jwk"]], [new_jwk])
    resp = _me(app_env, _token(new_priv, kid="rotated-kid"))
    assert resp.status_code == 200
    assert len(calls) == 2  # cached set missed the kid, one forced refresh found it


def test_forced_refresh_is_capped_for_a_burst_of_unknown_kids(app_env, caplog):
    caplog.set_level(logging.WARNING)
    other_priv, _ = _generate_rsa_pair("attacker-kid")
    for _ in range(5):
        assert _me(app_env, _token(other_priv, kid="attacker-kid")).status_code == 401
    assert len(app_env["calls"]) == 2  # first fill plus one forced refresh, not one per request
    assert not _errors(caplog)


def test_forced_refresh_is_allowed_again_after_the_interval(app_env, monkeypatch):
    auth_service = app_env["auth_service"]
    new_priv, new_jwk = _generate_rsa_pair("rotated-kid")
    calls = _serve_keys(monkeypatch, [app_env["jwk"]], [app_env["jwk"]], [new_jwk])
    clock = [1000.0]
    monkeypatch.setattr(auth_service, "_monotonic", lambda: clock[0])
    token = _token(new_priv, kid="rotated-kid")

    assert _me(app_env, token).status_code == 401
    assert len(calls) == 2

    clock[0] += auth_service.FORCED_REFRESH_INTERVAL_SECONDS
    assert _me(app_env, token).status_code == 200
    assert len(calls) == 3


# --- Failures that are not the caller's fault ---------------------------------------


def test_key_fetch_failure_logs_one_error(app_env, monkeypatch, caplog):
    def fail_get(*args, **kwargs):
        raise httpx.ConnectError("certs endpoint down")

    monkeypatch.setattr(httpx, "get", fail_get)
    caplog.set_level(logging.WARNING)
    assert _me(app_env, _token(app_env["priv"])).status_code == 401
    errors = _errors(caplog)
    assert len(errors) == 1
    assert "key fetch failed" in errors[0].getMessage()


def _failing_get(monkeypatch):
    """httpx.get always fails; returns the call log."""
    calls = []

    def fail_get(url, *args, **kwargs):
        calls.append(url)
        raise httpx.ConnectError("certs endpoint down")

    monkeypatch.setattr(httpx, "get", fail_get)
    return calls


def _shift_wall_clock(monkeypatch, auth_service, seconds):
    monkeypatch.setattr(auth_service, "_wall_clock", lambda: time.time() + seconds)


def test_expired_keys_still_verify_when_refresh_fails(app_env, monkeypatch, caplog):
    auth_service = app_env["auth_service"]
    assert _me(app_env, _token(app_env["priv"])).status_code == 200  # fills the cache
    calls = _failing_get(monkeypatch)
    _shift_wall_clock(monkeypatch, auth_service, auth_service._JWKS_CACHE_TTL_SECONDS + 60)
    caplog.set_level(logging.WARNING)

    assert _me(app_env, _token(app_env["priv"])).status_code == 200
    assert _me(app_env, _token(app_env["priv"])).status_code == 200
    assert len(calls) == 1  # the second request waits out the backoff
    assert not _errors(caplog)
    assert any("using the last good keys" in r.getMessage() for r in caplog.records)


def test_stale_keys_stop_after_the_grace_period(app_env, monkeypatch):
    auth_service = app_env["auth_service"]
    assert _me(app_env, _token(app_env["priv"])).status_code == 200
    _failing_get(monkeypatch)
    _shift_wall_clock(
        monkeypatch, auth_service,
        auth_service._JWKS_CACHE_TTL_SECONDS + auth_service._STALE_KEYS_GRACE_SECONDS + 60,
    )
    assert _me(app_env, _token(app_env["priv"])).status_code == 401


def test_failed_fetch_is_retried_only_after_the_backoff(app_env, monkeypatch):
    auth_service = app_env["auth_service"]
    calls = _failing_get(monkeypatch)
    for _ in range(3):
        assert _me(app_env, _token(app_env["priv"])).status_code == 401
    assert len(calls) == 1

    _serve_keys(monkeypatch, [app_env["jwk"]])
    _shift_wall_clock(monkeypatch, auth_service, auth_service._FETCH_RETRY_BACKOFF_SECONDS + 1)
    assert _me(app_env, _token(app_env["priv"])).status_code == 200


@pytest.mark.parametrize("kid", [["test-kid-1"], 7, {"k": 1}], ids=["list", "int", "dict"])
def test_non_string_kid_is_401_without_error_log(app_env, caplog, kid):
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode())
    claims = _b64url(json.dumps({"email": OWNER}).encode())
    caplog.set_level(logging.WARNING)
    assert _me(app_env, f"{header}.{claims}.c2ln").status_code == 401
    assert not _errors(caplog)


@pytest.mark.parametrize("missing", ["CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD"])
def test_missing_access_config_is_401_with_error_log(app_env, monkeypatch, caplog, missing):
    monkeypatch.delenv(missing)
    caplog.set_level(logging.WARNING)
    assert _me(app_env, _token(app_env["priv"])).status_code == 401
    assert len(_errors(caplog)) == 1


def test_db_error_is_401(app_env, monkeypatch):
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("database is down")

        def close(self):
            pass

    monkeypatch.setattr(app_env["auth_service"], "get_db_session", lambda: BrokenSession())
    assert _me(app_env, _token(app_env["priv"])).status_code == 401


# --- Dev header precedence -----------------------------------------------------------


def test_valid_token_wins_over_dev_header_in_local(app_env, monkeypatch):
    monkeypatch.setenv("ENV", "local")
    resp = _me(app_env, _token(app_env["priv"], MEMBER), **{"X-Dev-User": OWNER})
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == MEMBER
    assert resp.json()["user"]["role"] == "USER"


def test_bad_token_is_not_rescued_by_dev_header_in_local(app_env, monkeypatch):
    monkeypatch.setenv("ENV", "local")
    assert _me(app_env, "not-a-jwt", **{"X-Dev-User": OWNER}).status_code == 401


# --- Roles ------------------------------------------------------------------------------


def test_admin_can_submit_telegram_code(app_env, monkeypatch):
    from services import telegram_service

    async def fake_submit(code):
        return {"status": "CONNECTED", "code": code}

    monkeypatch.setattr(telegram_service, "submit_verification_code", fake_submit)
    resp = app_env["client"].post(
        "/api/auth/telegram/code",
        json={"code": "12345"},
        headers={"Cf-Access-Jwt-Assertion": _token(app_env["priv"])},
    )
    assert resp.status_code == 200
    assert resp.json()["code"] == "12345"


def test_verified_user_gets_403_on_telegram_code(app_env):
    resp = app_env["client"].post(
        "/api/auth/telegram/code",
        json={"code": "12345"},
        headers={"Cf-Access-Jwt-Assertion": _token(app_env["priv"], MEMBER)},
    )
    assert resp.status_code == 403


def test_telegram_status_reports_who_may_submit_code(app_env):
    admin = app_env["client"].get(
        "/api/auth/telegram/status", headers={"Cf-Access-Jwt-Assertion": _token(app_env["priv"])}
    )
    member = app_env["client"].get(
        "/api/auth/telegram/status", headers={"Cf-Access-Jwt-Assertion": _token(app_env["priv"], MEMBER)}
    )
    assert admin.status_code == 200 and admin.json()["can_submit_code"] is True
    assert member.status_code == 200 and member.json()["can_submit_code"] is False


# --- The router-level gate ----------------------------------------------------------------


def test_every_api_route_carries_require_user(app_env):
    import routers.auth as auth_router

    for route in app_env["main"].app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api"):
            gated = any(dep.dependency is auth_router.require_user for dep in route.dependencies)
            assert gated == (route.path != "/api/health"), route.path


def test_new_route_under_api_router_is_gated_without_per_route_code(app_env):
    api_router = app_env["main"].api_router

    def probe():
        return {"ok": True}

    api_router.add_api_route("/__probe", probe, methods=["GET"])
    route = api_router.routes[-1]
    try:
        probe_app = FastAPI()
        probe_app.include_router(api_router)
        client = TestClient(probe_app)
        assert client.get("/api/__probe").status_code == 401
        ok = client.get("/api/__probe", headers={"Cf-Access-Jwt-Assertion": _token(app_env["priv"])})
        assert ok.status_code == 200
    finally:
        api_router.routes.remove(route)
