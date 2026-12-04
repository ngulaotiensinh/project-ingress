"""
Offline test harness for the backend.

Every env var the app reads is set here, before any app module is imported:
`load_dotenv()` never overrides a set variable, so the repo's real `.env`
(with a live DB_URL) is never used. The temp database folder is removed at exit. The Cloudflare key fetch is patched, the
Telegram listener is stubbed, and outbound sockets are refused.
"""
import atexit
import os
import shutil
import socket
import tempfile
import time
import uuid

_TMP_DIR = tempfile.mkdtemp(prefix="ingress-tests-")
atexit.register(shutil.rmtree, _TMP_DIR, ignore_errors=True)

TEAM_DOMAIN = "test-team.cloudflareaccess.com"
AUDIENCE = "test-aud-tag"
OWNER_EMAIL = "owner@example.com"

os.environ.update(
    {
        "DB_URL": f"sqlite:///{os.path.join(_TMP_DIR, 'test.db')}",
        "ENV": "test",
        "OPENAI_API_KEY": "sk-test-dummy",
        "API_ID": "12345",
        "API_HASH": "test-api-hash",
        "PHONE_NUMBER": "+10000000000",
        "TARGET_GROUPS": "",
        "CF_ACCESS_TEAM_DOMAIN": TEAM_DOMAIN,
        "CF_ACCESS_AUD": AUDIENCE,
        "OWNER_EMAIL": OWNER_EMAIL,
        "FRONTEND_URL": "http://localhost:5173",
        "ALLOWED_ORIGINS": "http://localhost:5173",
    }
)
os.environ.pop("FUNCTIONS_WORKER_RUNTIME", None)

import jwt  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import main  # noqa: E402
from database import init_db  # noqa: E402
from services import auth_service  # noqa: E402
from shared.db_utils import get_db_session  # noqa: E402

init_db()

TEST_KID = "test-access-key"
_ACCESS_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks_for(private_key, kid):
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk.update({"kid": kid, "use": "sig", "alg": "RS256"})
    return {"keys": [jwk]}


ACCESS_JWKS = _jwks_for(_ACCESS_KEY, TEST_KID)


def make_token(
    email=OWNER_EMAIL,
    *,
    key=None,
    kid=TEST_KID,
    aud=AUDIENCE,
    iss=f"https://{TEAM_DOMAIN}",
    exp_offset=300,
    iat_offset=0,
    algorithm="RS256",
    drop=(),
):
    """A Cloudflare Access style token; signed by the test Access key by default."""
    now = int(time.time())
    claims = {
        "aud": [aud],
        "email": email,
        "iss": iss,
        "iat": now + iat_offset,
        "nbf": now + iat_offset,
        "exp": now + exp_offset,
        "sub": str(uuid.uuid4()),
        "type": "app",
    }
    for name in drop:
        claims.pop(name, None)
    headers = {"kid": kid} if kid else {}
    return jwt.encode(claims, key if key is not None else _ACCESS_KEY, algorithm=algorithm, headers=headers)


def other_key():
    return _OTHER_KEY


def auth_headers(token):
    return {"Cf-Access-Jwt-Assertion": token}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Refuse any outbound connection; tests must stay offline."""
    real_connect = socket.socket.connect

    def guarded_connect(self, address):
        if self.family == socket.AF_UNIX:
            return real_connect(self, address)
        raise RuntimeError(f"Network access attempted in tests: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.fixture(autouse=True)
def access_keys(monkeypatch):
    """Serve the test JWKS instead of fetching Cloudflare's certs; reset client caches.

    Like the real fetch, a successful fake fetch fills the client's key-set cache,
    so `calls` counts what would have been network fetches.
    """
    calls = []

    def fake_fetch(self):
        calls.append(self.uri)
        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(ACCESS_JWKS)
        return ACCESS_JWKS

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fake_fetch)
    auth_service._jwks_clients.clear()
    auth_service._last_forced_refresh.clear()
    yield calls
    auth_service._jwks_clients.clear()
    auth_service._last_forced_refresh.clear()


@pytest.fixture(autouse=True)
def stub_telegram(monkeypatch):
    """Never start the Telethon listener or log in to Telegram."""

    async def noop():
        return None

    async def fake_submit(code):
        return {"status": "CONNECTED", "code": code}

    monkeypatch.setattr(main, "start_telegram_listener", noop)
    monkeypatch.setattr(main, "stop_telegram_listener", noop)
    from services import telegram_service

    monkeypatch.setattr(telegram_service, "submit_verification_code", fake_submit)


def _set_users(rows):
    session = get_db_session()
    try:
        session.execute(text("DELETE FROM users"))
        for email, role in rows:
            session.execute(
                text("INSERT INTO users (email, role, full_name) VALUES (:e, :r, :n)"),
                {"e": email, "r": role, "n": email.split("@")[0]},
            )
        session.commit()
    finally:
        session.close()


def user_rows():
    session = get_db_session()
    try:
        return [tuple(r) for r in session.execute(text("SELECT email, role FROM users ORDER BY email"))]
    finally:
        session.close()


@pytest.fixture
def empty_users():
    _set_users([])
    yield
    _set_users([])


@pytest.fixture
def users():
    """Owner as ADMIN plus one plain USER."""
    _set_users([(OWNER_EMAIL, "ADMIN"), ("member@example.com", "USER")])
    yield
    _set_users([])


@pytest.fixture
def client(users):
    # No context manager: startup (DB init, seeding, listener) is not run here.
    return TestClient(main.app)
