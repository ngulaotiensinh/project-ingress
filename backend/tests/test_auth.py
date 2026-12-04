"""Cloudflare Access identity on every /api route (E04-REQ-01..07)."""
import base64
import json
import logging
import re
from urllib.error import URLError

import jwt
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

import main
from conftest import OWNER_EMAIL, auth_headers, make_token, other_key
from services.auth_service import require_user

AUTH_LOGGER = "services.auth_service"
MEMBER_EMAIL = "member@example.com"


def gated_api_routes():
    """Every (method, path) under /api in the app's route list, except health."""
    found = []
    for route in main.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api") and route.path != "/api/health":
            path = re.sub(r"\{[^}]+\}", "1", route.path)
            for method in sorted(route.methods):
                found.append((method, path))
    return found


def records(caplog, level):
    return [r for r in caplog.records if r.name == AUTH_LOGGER and r.levelno == level]


# --- E04-REQ-01: valid token, and the router-level gate ----------------------------


def test_valid_owner_token_returns_owner_as_admin(client):
    resp = client.get("/api/auth/me", headers=auth_headers(make_token()))
    assert resp.status_code == 200
    user = resp.json()["user"]
    assert user["email"] == OWNER_EMAIL
    assert user["role"] == "ADMIN"


def test_email_lookup_is_case_insensitive(client):
    resp = client.get("/api/auth/me", headers=auth_headers(make_token("Owner@Example.COM")))
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == OWNER_EMAIL


def test_token_issued_slightly_in_the_future_is_accepted(client):
    # Home PC clock 30 s behind Cloudflare's: iat/nbf look 30 s ahead.
    resp = client.get("/api/auth/me", headers=auth_headers(make_token(iat_offset=30)))
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == OWNER_EMAIL


def test_uppercase_team_domain_still_verifies(client, monkeypatch):
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "Test-Team.CloudflareAccess.COM")
    resp = client.get("/api/auth/me", headers=auth_headers(make_token()))
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == OWNER_EMAIL


def test_verified_user_can_read_tasks(client):
    resp = client.get("/api/tasks/", headers=auth_headers(make_token(MEMBER_EMAIL)))
    assert resp.status_code == 200


def test_route_list_covers_the_known_api_routes():
    routes = gated_api_routes()
    for expected in [
        ("GET", "/api/tasks/"),
        ("PUT", "/api/tasks/1/status"),
        ("POST", "/api/tasks/1/comments"),
        ("GET", "/api/auth/me"),
        ("GET", "/api/auth/login"),
        ("GET", "/api/auth/logout"),
        ("GET", "/api/auth/telegram/status"),
        ("POST", "/api/auth/telegram/code"),
    ]:
        assert expected in routes


@pytest.mark.parametrize("method,path", gated_api_routes())
def test_no_token_is_401_on_every_api_route(client, method, path):
    # No body and no query: the router dependency answers before validation (not 422).
    resp = client.request(method, path, follow_redirects=False)
    assert resp.status_code == 401


def test_health_stays_open(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_every_api_route_carries_require_user():
    for route in main.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api"):
            gated = any(dep.dependency is require_user for dep in route.dependencies)
            assert gated == (route.path != "/api/health"), route.path


def test_new_route_under_api_router_is_gated_without_per_route_code(users):
    def probe():
        return {"ok": True}

    main.api_router.add_api_route("/__probe", probe, methods=["GET"])
    route = main.api_router.routes[-1]
    try:
        probe_app = FastAPI()
        probe_app.include_router(main.api_router)
        probe_client = TestClient(probe_app)
        assert probe_client.get("/api/__probe").status_code == 401
        ok = probe_client.get("/api/__probe", headers=auth_headers(make_token()))
        assert ok.status_code == 200
        assert ok.json() == {"ok": True}
    finally:
        main.api_router.routes.remove(route)


# --- E04-REQ-02: bad tokens ---------------------------------------------------------


BAD_TOKENS = {
    "expired": lambda: make_token(exp_offset=-600),
    "wrong_aud": lambda: make_token(aud="someone-elses-app"),
    "wrong_issuer": lambda: make_token(iss="https://evil.cloudflareaccess.com"),
    "other_key_same_kid": lambda: make_token(key=other_key()),
    "other_key_unknown_kid": lambda: make_token(key=other_key(), kid="attacker-key"),
    "no_kid": lambda: make_token(kid=None),
    "no_email": lambda: make_token(drop=("email",)),
    "no_exp": lambda: make_token(drop=("exp",)),
    "hs256": lambda: jwt.encode(
        {"email": OWNER_EMAIL, "aud": "test-aud-tag", "exp": 9999999999},
        "test-aud-tag-secret-at-least-32-bytes",
        algorithm="HS256",
        headers={"kid": "test-access-key"},
    ),
    "alg_none": lambda: jwt.encode(
        {"email": OWNER_EMAIL, "aud": "test-aud-tag", "exp": 9999999999},
        None,
        algorithm="none",
        headers={"kid": "test-access-key"},
    ),
    "garbage": lambda: "not-a-jwt",
}


@pytest.mark.parametrize("name", sorted(BAD_TOKENS))
def test_bad_token_is_401_and_logged_at_warning(client, caplog, name):
    caplog.set_level(logging.WARNING, logger=AUTH_LOGGER)
    resp = client.get("/api/auth/me", headers=auth_headers(BAD_TOKENS[name]()))
    assert resp.status_code == 401
    assert records(caplog, logging.WARNING)
    assert not records(caplog, logging.ERROR)


# --- E04-REQ-03: key fetch failure ---------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [jwt.PyJWKClientError("certs endpoint unavailable"), URLError("no route to host")],
    ids=["pyjwkclient_error", "url_error"],
)
def test_unreachable_keys_is_401_with_one_error_log(client, caplog, monkeypatch, failure):
    def failing_fetch(self):
        raise failure

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", failing_fetch)
    caplog.set_level(logging.WARNING, logger=AUTH_LOGGER)

    resp = client.get("/api/auth/me", headers=auth_headers(make_token()))

    assert resp.status_code == 401
    errors = records(caplog, logging.ERROR)
    assert len(errors) == 1
    assert "key fetch failed" in errors[0].getMessage()


def test_keys_are_fetched_from_the_team_certs_url(client, access_keys):
    client.get("/api/auth/me", headers=auth_headers(make_token()))
    assert access_keys == ["https://test-team.cloudflareaccess.com/cdn-cgi/access/certs"]


@pytest.mark.parametrize("missing", ["CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD"])
def test_missing_access_config_is_401_with_error_log(client, caplog, monkeypatch, missing):
    monkeypatch.delenv(missing)
    caplog.set_level(logging.WARNING, logger=AUTH_LOGGER)
    resp = client.get("/api/auth/me", headers=auth_headers(make_token()))
    assert resp.status_code == 401
    assert len(records(caplog, logging.ERROR)) == 1


def test_db_error_is_401(client, monkeypatch):
    from services import auth_service

    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("database is down")

        def close(self):
            pass

    monkeypatch.setattr(auth_service, "get_db_session", lambda: BrokenSession())
    resp = client.get("/api/auth/me", headers=auth_headers(make_token()))
    assert resp.status_code == 401


# --- E04-REQ-04: role checks ---------------------------------------------------------


def test_verified_user_gets_403_on_telegram_code(client):
    resp = client.post(
        "/api/auth/telegram/code",
        json={"code": "12345"},
        headers=auth_headers(make_token(MEMBER_EMAIL)),
    )
    assert resp.status_code == 403


def test_admin_can_submit_telegram_code(client):
    resp = client.post(
        "/api/auth/telegram/code",
        json={"code": "12345"},
        headers=auth_headers(make_token()),
    )
    assert resp.status_code == 200
    assert resp.json()["code"] == "12345"


def test_telegram_status_reports_who_may_submit_code(client):
    admin = client.get("/api/auth/telegram/status", headers=auth_headers(make_token()))
    member = client.get("/api/auth/telegram/status", headers=auth_headers(make_token(MEMBER_EMAIL)))
    assert admin.status_code == 200 and admin.json()["can_submit_code"] is True
    assert member.status_code == 200 and member.json()["can_submit_code"] is False


# --- E04-REQ-05: not whitelisted ------------------------------------------------------


def test_verified_but_not_whitelisted_is_401_and_logged(client, caplog):
    caplog.set_level(logging.WARNING, logger=AUTH_LOGGER)
    resp = client.get("/api/auth/me", headers=auth_headers(make_token("stranger@example.com")))
    assert resp.status_code == 401
    assert any("not found in whitelist" in r.getMessage() for r in records(caplog, logging.WARNING))


# --- E04-REQ-06: forged Azure headers ---------------------------------------------------


def _swa_blob(email):
    return base64.b64encode(json.dumps({"userDetails": email}).encode()).decode()


@pytest.mark.parametrize(
    "headers",
    [
        {"X-MS-CLIENT-PRINCIPAL-NAME": OWNER_EMAIL},
        {"x-ms-client-principal": _swa_blob(OWNER_EMAIL)},
        {"X-MS-CLIENT-PRINCIPAL-NAME": OWNER_EMAIL, "x-ms-client-principal": _swa_blob(OWNER_EMAIL)},
    ],
    ids=["principal_name", "principal_blob", "both"],
)
def test_forged_azure_headers_are_ignored(client, headers):
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/tasks/", headers=headers).status_code == 401


# --- E04-REQ-07: dev header -------------------------------------------------------------


def test_dev_header_ignored_when_env_unset(client, monkeypatch):
    monkeypatch.delenv("ENV", raising=False)
    resp = client.get("/api/auth/me", headers={"X-Dev-User": OWNER_EMAIL})
    assert resp.status_code == 401


def test_dev_header_ignored_when_env_not_local(client, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    resp = client.get("/api/auth/me", headers={"X-Dev-User": OWNER_EMAIL})
    assert resp.status_code == 401


def test_dev_header_honored_when_env_local(client, monkeypatch):
    monkeypatch.setenv("ENV", "local")
    resp = client.get("/api/auth/me", headers={"X-Dev-User": OWNER_EMAIL})
    assert resp.status_code == 200
    assert resp.json()["user"] == {"email": OWNER_EMAIL, "role": "ADMIN", "full_name": "owner"}


def test_dev_header_does_not_override_a_bad_token_in_local(client, monkeypatch):
    monkeypatch.setenv("ENV", "local")
    headers = {"X-Dev-User": OWNER_EMAIL, **auth_headers("not-a-jwt")}
    assert client.get("/api/auth/me", headers=headers).status_code == 401


# --- Memoization: one key/DB lookup per request -------------------------------------------


def test_identity_checked_once_per_request(client, monkeypatch):
    from services import auth_service

    calls = []
    real_lookup = auth_service._lookup_user

    def counting_lookup(email):
        calls.append(email)
        return real_lookup(email)

    monkeypatch.setattr(auth_service, "_lookup_user", counting_lookup)
    resp = client.get("/api/tasks/", headers=auth_headers(make_token()))
    assert resp.status_code == 200
    assert calls == [OWNER_EMAIL]
