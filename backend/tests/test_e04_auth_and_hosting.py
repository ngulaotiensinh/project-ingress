import base64
import importlib
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture
def isolated_app(tmp_path, monkeypatch):
    """Build an isolated app + SQLite DB per test without Telegram/Gemini/Cloudflare."""
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("DB_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("DISABLE_TELEGRAM_LISTENER", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # Reload modules bound to DATABASE_URL / CORS at import time
    import shared.db_utils as db_utils
    import database
    import services.auth_service as auth_service
    import routers.auth as auth_router
    import routers.tasks as tasks_router
    import main as main_mod

    importlib.reload(db_utils)
    importlib.reload(database)
    importlib.reload(auth_service)
    importlib.reload(auth_router)
    importlib.reload(tasks_router)
    importlib.reload(main_mod)

    auth_service._jwks_cache.update({"url": None, "keys": {}, "expires_at": 0.0, "failed_url": None, "failed_at": 0.0})
    database.Base.metadata.create_all(bind=db_utils.engine)

    return main_mod, database, db_utils, auth_service


def _generate_rsa_pair(kid="test-kid-1"):
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(priv.public_key()))
    jwk["kid"] = kid
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"
    return priv, jwk


def _make_cf_token(priv, email, aud="aud-test", iss="https://team.cloudflareaccess.com", exp_offset=300, kid="test-kid-1"):
    return jwt.encode(
        {
            "email": email,
            "aud": [aud],
            "iss": iss,
            "exp": int(time.time()) + exp_offset,
            "iat": int(time.time()),
        },
        priv,
        algorithm="RS256",
        headers={"kid": kid},
    )


def _add_user(db_utils, database, email, role="ADMIN", full_name="Owner"):
    s = db_utils.SessionLocal()
    try:
        s.add(database.User(email=email, role=role, full_name=full_name))
        s.commit()
    finally:
        s.close()


def test_health_stays_open(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    main_mod, *_ = isolated_app
    with TestClient(main_mod.app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


def test_every_api_route_requires_auth_except_health(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    main_mod, *_ = isolated_app
    api_routes = [
        r for r in main_mod.app.routes
        if isinstance(r, APIRoute) and r.path.startswith("/api") and r.path != "/api/health"
    ]
    assert len(api_routes) >= 5

    with TestClient(main_mod.app) as client:
        for route in api_routes:
            path = re.sub(r"\{[^}]+\}", "1", route.path)
            for method in route.methods - {"HEAD", "OPTIONS"}:
                resp = client.request(method, path)
                assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_valid_cloudflare_access_token_and_role(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("CF_ACCESS_AUD", "aud-test")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN", full_name="Owner")

    priv, jwk = _generate_rsa_pair()

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"keys": [jwk]}

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: FakeResp())
    token = _make_cf_token(priv, "owner@divm.stream")

    with TestClient(main_mod.app) as client:
        resp = client.get("/api/auth/me", headers={"Cf-Access-Jwt-Assertion": token})
        assert resp.status_code == 200
        data = resp.json()
        assert data["user"]["email"] == "owner@divm.stream"
        assert data["user"]["role"] == "ADMIN"


def test_reject_expired_wrong_aud_unknown_key_and_malformed(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("CF_ACCESS_AUD", "aud-test")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")

    priv, jwk = _generate_rsa_pair("kid-1")
    other_priv, _ = _generate_rsa_pair("kid-other")

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"keys": [jwk]}

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: FakeResp())

    bad_tokens = [
        _make_cf_token(priv, "owner@divm.stream", exp_offset=-60),
        _make_cf_token(priv, "owner@divm.stream", aud="other-aud"),
        _make_cf_token(other_priv, "owner@divm.stream", kid="kid-other"),
        _make_cf_token(other_priv, "owner@divm.stream", kid="kid-1"),
        "not.a.jwt",
    ]

    with TestClient(main_mod.app) as client:
        for tok in bad_tokens:
            resp = client.get("/api/auth/me", headers={"Cf-Access-Jwt-Assertion": tok})
            assert resp.status_code == 401


def test_keys_unreachable_returns_401_and_logs_error(isolated_app, monkeypatch, caplog):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("CF_ACCESS_AUD", "aud-test")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")

    priv, _ = _generate_rsa_pair()
    token = _make_cf_token(priv, "owner@divm.stream")

    def fail_get(*args, **kwargs):
        raise httpx.ConnectError("network down")

    monkeypatch.setattr(httpx, "get", fail_get)

    with caplog.at_level(logging.ERROR):
        with TestClient(main_mod.app) as client:
            resp = client.get("/api/auth/me", headers={"Cf-Access-Jwt-Assertion": token})
            assert resp.status_code == 401

    assert any(
        rec.levelno == logging.ERROR and "key fetch failed" in rec.getMessage() and "network down" in rec.getMessage()
        for rec in caplog.records
    )


def test_not_whitelisted_email_returns_401(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("CF_ACCESS_AUD", "aud-test")
    main_mod, *_ = isolated_app

    priv, jwk = _generate_rsa_pair()

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"keys": [jwk]}

    monkeypatch.setattr(httpx, "get", lambda *a, **kw: FakeResp())
    token = _make_cf_token(priv, "stranger@example.com")

    with TestClient(main_mod.app) as client:
        resp = client.get("/api/auth/me", headers={"Cf-Access-Jwt-Assertion": token})
        assert resp.status_code == 401


def test_azure_headers_always_ignored(isolated_app, monkeypatch):
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")
    blob = base64.b64encode(json.dumps({"userDetails": "owner@divm.stream"}).encode()).decode()

    for env_val in ("production", "local"):
        monkeypatch.setenv("ENV", env_val)
        with TestClient(main_mod.app) as client:
            r1 = client.get("/api/auth/me", headers={"X-MS-CLIENT-PRINCIPAL-NAME": "owner@divm.stream"})
            r2 = client.get("/api/auth/me", headers={"x-ms-client-principal": blob})
            assert r1.status_code == 401
            assert r2.status_code == 401


def test_dev_header_local_only(isolated_app, monkeypatch):
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")

    monkeypatch.delenv("ENV", raising=False)
    with TestClient(main_mod.app) as client:
        assert client.get("/api/auth/me", headers={"X-Dev-User": "owner@divm.stream"}).status_code == 401

    monkeypatch.setenv("ENV", "production")
    with TestClient(main_mod.app) as client:
        assert client.get("/api/auth/me", headers={"X-Dev-User": "owner@divm.stream"}).status_code == 401

    monkeypatch.setenv("ENV", "local")
    with TestClient(main_mod.app) as client:
        resp = client.get("/api/auth/me", headers={"X-Dev-User": "owner@divm.stream"})
        assert resp.status_code == 200
        assert resp.json()["user"]["email"] == "owner@divm.stream"


def test_telegram_code_requires_admin(isolated_app, monkeypatch):
    monkeypatch.setenv("ENV", "local")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "member@divm.stream", role="USER", full_name="Member")

    with TestClient(main_mod.app) as client:
        resp = client.post(
            "/api/auth/telegram/code",
            headers={"X-Dev-User": "member@divm.stream"},
            json={"code": "12345"},
        )
        assert resp.status_code == 403


def test_seed_owner_only_when_users_empty(isolated_app, monkeypatch):
    _, database, db_utils, _ = isolated_app

    monkeypatch.setenv("OWNER_EMAIL", "owner@divm.stream")
    database.seed_owner_user(db_utils.SessionLocal)

    s = db_utils.SessionLocal()
    users = s.query(database.User).all()
    assert len(users) == 1
    assert users[0].email == "owner@divm.stream"
    assert users[0].role == "ADMIN"
    s.close()

    monkeypatch.setenv("OWNER_EMAIL", "other@divm.stream")
    database.seed_owner_user(db_utils.SessionLocal)

    s = db_utils.SessionLocal()
    users_after = s.query(database.User).all()
    assert len(users_after) == 1
    assert users_after[0].email == "owner@divm.stream"
    s.close()


def test_cors_disabled_outside_local(tmp_path, monkeypatch):
    db_file = tmp_path / "cors_test.db"
    monkeypatch.setenv("DB_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DISABLE_TELEGRAM_LISTENER", "true")

    import shared.db_utils as db_utils
    import database
    import main as main_mod

    importlib.reload(db_utils)
    importlib.reload(database)
    importlib.reload(main_mod)

    def cors_headers(resp):
        return [k for k in resp.headers.keys() if k.lower().startswith("access-control-")]

    with TestClient(main_mod.app) as client:
        # Includes the origins local mode would allow, and a preflight.
        for origin in ("https://pj.divm.stream", "http://localhost:5173"):
            resp = client.get("/api/health", headers={"Origin": origin})
            assert resp.status_code == 200
            assert cors_headers(resp) == []
            preflight = client.options(
                "/api/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
            )
            assert cors_headers(preflight) == []


def test_alembic_migrations_run_on_empty_db_and_fail_loudly(tmp_path, monkeypatch, caplog):
    db_file = tmp_path / "alembic_test.db"
    monkeypatch.setenv("DB_URL", f"sqlite:///{db_file.as_posix()}")

    import shared.db_utils as db_utils
    import database

    importlib.reload(db_utils)
    importlib.reload(database)

    database.run_migrations()
    tables = set(inspect(db_utils.engine).get_table_names())
    assert {"users", "messages", "tasks", "comments", "alembic_version"}.issubset(tables)

    # Broken migration target must log and raise
    from alembic import command
    with caplog.at_level(logging.ERROR):
        monkeypatch.setattr(command, "upgrade", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("broken migration")))
        with pytest.raises(RuntimeError, match="broken migration"):
            database.run_migrations()
    assert any("Database migration failed" in r.message for r in caplog.records)


def test_no_azure_leftovers():
    """E04-REQ-20: no Azure file, branch, dependency or login call in tracked code."""
    import subprocess

    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available")

    for forbidden in ("backend/function_app.py", "backend/host.json", "backend/deploy_code.sh", "backend/deploy_docker.sh"):
        assert forbidden not in tracked, f"Azure leftover remains: {forbidden}"

    # Docs and agent tooling may talk about Azure; app code and config may not.
    skip_prefixes = ("_bmad", ".agent/", ".agents/", ".claude/", ".github/", ".serena/")
    this_file = Path(__file__).resolve().relative_to(REPO_ROOT).as_posix()
    forbidden_tokens = re.compile(r"azure|functions_worker_runtime|/\.auth/", re.IGNORECASE)
    for rel in tracked:
        if rel.startswith(skip_prefixes) or rel.endswith(".md") or rel == this_file or rel.endswith("package-lock.json"):
            continue
        path = REPO_ROOT / rel
        if not path.is_file():
            continue
        match = forbidden_tokens.search(path.read_text(encoding="utf-8", errors="ignore"))
        assert not match, f"Found Azure leftover '{match.group(0)}' in {rel}"
