"""Tests for Telegram session health heartbeat, Saved Messages alerts (INV-1), and dashboard re-login."""
import ast
import asyncio
import datetime
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from telethon.errors import PhoneCodeInvalidError

from test_e04_auth_and_hosting import BACKEND_DIR, _add_user, isolated_app  # noqa: F401
from test_telegram_backfill import FakeChat, FakeClient, FakeDialog, FakeMessage, GROUP_ID, _ago


class FakeHealthClient(FakeClient):
    """FakeClient extended with connection, auth, code-request, sign-in, and Saved Messages send hooks."""

    def __init__(self, dialogs=None, history=None, *, connected=True, authorized=True):
        super().__init__(dialogs or [], history or {})
        self._connected = connected
        self._authorized = authorized
        self.sent_messages = []
        self.code_requests = []
        self.sign_in_calls = []
        self.disconnect_calls = 0
        self.auth_error = None
        self.send_error = None
        self.code_request_error = None
        self.sign_in_error = None

    def is_connected(self):
        return self._connected

    async def connect(self):
        self._connected = True

    async def disconnect(self):
        self.disconnect_calls += 1
        self._connected = False

    async def is_user_authorized(self):
        if self.auth_error:
            raise self.auth_error
        return self._authorized

    async def send_message(self, target, message):
        if self.send_error:
            raise self.send_error
        self.sent_messages.append((target, message))

    async def send_code_request(self, phone):
        if self.code_request_error:
            raise self.code_request_error
        self.code_requests.append(phone)
        return SimpleNamespace(phone_code_hash="hash-12345")

    async def sign_in(self, phone, code, phone_code_hash=None):
        if self.sign_in_error:
            raise self.sign_in_error
        self.sign_in_calls.append((phone, code, phone_code_hash))
        self._authorized = True


@pytest.fixture
def tg_env(isolated_app, monkeypatch):  # noqa: F811
    """Isolated FastAPI app + reloaded telegram_service bound to test DB."""
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("PHONE_NUMBER", "+84901234567")
    monkeypatch.delenv("TELEGRAM_HEARTBEAT_INTERVAL_SECONDS", raising=False)
    monkeypatch.delenv("TELEGRAM_BACKFILL_DAYS", raising=False)
    monkeypatch.delenv("TARGET_GROUPS", raising=False)

    main_mod, database, db_utils, auth_service = isolated_app
    import services.telegram_service as telegram_service

    importlib.reload(telegram_service)
    monkeypatch.setattr(telegram_service, "BACKFILL_PAUSE_SECONDS", 0)

    async def fake_extract(text):
        return [{"title": f"Task: {text}"}] if "please" in text else []

    monkeypatch.setattr(telegram_service, "extract_tasks", fake_extract)

    _add_user(db_utils, database, "admin@example.com", role="ADMIN", full_name="Admin")
    _add_user(db_utils, database, "member@example.com", role="USER", full_name="Member")

    yield {
        "app": main_mod.app,
        "svc": telegram_service,
        "database": database,
        "db": db_utils,
    }
    importlib.reload(telegram_service)


def test_heartbeat_updates_state_and_detects_disconnect(tg_env, monkeypatch):
    svc = tg_env["svc"]
    fake = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(svc, "client", fake)
    svc.telegram_state["status"] = "CONNECTED"
    svc.telegram_state["error"] = "stale error"
    svc._had_outage = False

    # Healthy heartbeat sets UTC ISO last_heartbeat_at and clears error without spamming alerts
    assert asyncio.run(svc.check_telegram_heartbeat()) is True
    assert svc.telegram_state["status"] == "CONNECTED"
    assert svc.telegram_state["error"] is None
    first_hb = svc.telegram_state["last_heartbeat_at"]
    assert first_hb is not None
    parsed = datetime.datetime.fromisoformat(first_hb)
    assert parsed.tzinfo == datetime.timezone.utc
    assert fake.sent_messages == []

    # Revoked session transitions to DISCONNECTED, records error, and does not advance last_heartbeat_at
    fake._authorized = False
    assert asyncio.run(svc.check_telegram_heartbeat()) is False
    assert svc.telegram_state["status"] == "DISCONNECTED"
    assert svc.telegram_state["error"] is not None
    assert svc.telegram_state["last_heartbeat_at"] == first_hb

    # Exception during authorization check also marks DISCONNECTED without crashing
    fake._authorized = True
    fake.auth_error = RuntimeError("MTProto timeout")
    assert asyncio.run(svc.check_telegram_heartbeat()) is False
    assert svc.telegram_state["status"] == "DISCONNECTED"
    assert "MTProto timeout" in svc.telegram_state["error"]
    assert svc.telegram_state["last_heartbeat_at"] == first_hb

    # Recovery sends exactly one Saved Messages alert; next healthy tick does not spam
    fake.auth_error = None
    assert asyncio.run(svc.check_telegram_heartbeat()) is True
    assert svc.telegram_state["status"] == "CONNECTED"
    assert svc.telegram_state["error"] is None
    assert len(fake.sent_messages) == 1
    assert fake.sent_messages[0][0] == "me"

    assert asyncio.run(svc.check_telegram_heartbeat()) is True
    assert len(fake.sent_messages) == 1


def test_heartbeat_preserves_mid_login_status(tg_env, monkeypatch):
    svc = tg_env["svc"]
    fake = FakeHealthClient(connected=True, authorized=False)
    monkeypatch.setattr(svc, "client", fake)

    for status in ("CODE_REQUIRED", "2FA_REQUIRED"):
        svc.telegram_state["status"] = status
        svc.telegram_state["error"] = None
        assert asyncio.run(svc.check_telegram_heartbeat()) is False
        assert svc.telegram_state["status"] == status


def test_heartbeat_loop_runs_periodically_and_stops_cleanly(tg_env, monkeypatch):
    svc = tg_env["svc"]
    monkeypatch.setenv("TELEGRAM_HEARTBEAT_INTERVAL_SECONDS", "0.02")
    fake = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(svc, "client", fake)
    svc.telegram_state["status"] = "CONNECTED"
    svc.telegram_state["last_heartbeat_at"] = None

    async def exercise_loop():
        task = svc._ensure_heartbeat_loop()
        assert task is not None
        await asyncio.sleep(0.08)
        assert svc.telegram_state["last_heartbeat_at"] is not None
        await svc.stop_telegram_listener()
        assert svc._heartbeat_task is None
        assert fake.disconnect_calls == 1

    asyncio.run(exercise_loop())


def test_status_endpoint_returns_five_fields(tg_env):
    svc = tg_env["svc"]
    hb = "2026-12-07T12:00:00+00:00"
    svc.telegram_state.update({
        "status": "CONNECTED",
        "error": None,
        "last_heartbeat_at": hb,
    })

    with TestClient(tg_env["app"]) as client:
        admin_resp = client.get("/api/auth/telegram/status", headers={"X-Dev-User": "admin@example.com"})
        assert admin_resp.status_code == 200
        assert admin_resp.json() == {
            "status": "CONNECTED",
            "connected": True,
            "can_submit_code": True,
            "error": None,
            "last_heartbeat_at": hb,
        }

        user_resp = client.get("/api/auth/telegram/status", headers={"X-Dev-User": "member@example.com"})
        assert user_resp.status_code == 200
        assert user_resp.json() == {
            "status": "CONNECTED",
            "connected": True,
            "can_submit_code": False,
            "error": None,
            "last_heartbeat_at": hb,
        }


def test_saved_messages_alert_authorized_disconnected_and_error_handling(tg_env, monkeypatch):
    svc = tg_env["svc"]
    fake = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(svc, "client", fake)

    # Authorized -> sends to "me" and returns True
    assert asyncio.run(svc.send_saved_messages_alert("hello alert")) is True
    assert fake.sent_messages == [("me", "hello alert")]

    # Disconnected -> skips and returns False
    fake._connected = False
    assert asyncio.run(svc.send_saved_messages_alert("should skip")) is False
    assert len(fake.sent_messages) == 1

    # Unauthorized -> skips and returns False
    fake._connected = True
    fake._authorized = False
    assert asyncio.run(svc.send_saved_messages_alert("should skip")) is False
    assert len(fake.sent_messages) == 1

    # Exception during send -> caught, logged, returns False without raising
    fake._authorized = True
    fake.send_error = RuntimeError("Telegram flood wait")
    assert asyncio.run(svc.send_saved_messages_alert("fail safely")) is False

    # Operational errors in backfill and live handler notify Saved Messages without crashing
    fake.send_error = None

    async def broken_backfill():
        raise RuntimeError("backfill boom")

    async def broken_ingest(_msg):
        raise RuntimeError("ingest boom")

    monkeypatch.setattr(svc, "backfill_recent_messages", broken_backfill)
    monkeypatch.setattr(svc, "ingest_message_buffered", broken_ingest)

    asyncio.run(svc._run_backfill())
    asyncio.run(svc.handle_new_message(SimpleNamespace(message=object())))

    assert len(fake.sent_messages) == 3
    assert all(target == "me" for target, _ in fake.sent_messages)
    assert "backfill boom" in fake.sent_messages[1][1]
    assert "ingest boom" in fake.sent_messages[2][1]


def test_inv1_ast_only_one_telethon_send_call_targeting_me():
    """INV-1 / AD-9: Across backend/, only send_saved_messages_alert may call a Telethon send method, targeting 'me'."""
    forbidden_methods = {
        "send_message",
        "send_file",
        "forward_messages",
        "send_read_acknowledge",
    }
    findings = []

    for py_file in BACKEND_DIR.rglob("*.py"):
        if "tests" in py_file.parts or "__pycache__" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        class Visitor(ast.NodeVisitor):
            def __init__(self):
                self.func_stack = []

            def visit_FunctionDef(self, node):
                self.func_stack.append(node)
                self.generic_visit(node)
                self.func_stack.pop()

            def visit_AsyncFunctionDef(self, node):
                self.func_stack.append(node)
                self.generic_visit(node)
                self.func_stack.pop()

            def visit_Call(self, node):
                if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_methods:
                    enclosing = self.func_stack[-1] if self.func_stack else None
                    findings.append((py_file.relative_to(BACKEND_DIR).as_posix(), enclosing, node))
                self.generic_visit(node)

        Visitor().visit(tree)

    assert len(findings) == 1, f"Expected exactly 1 Telethon send call in backend/, found {len(findings)}: {findings}"
    rel_path, enclosing_fn, call_node = findings[0]
    assert rel_path == "services/telegram_service.py"
    assert enclosing_fn is not None and enclosing_fn.name == "send_saved_messages_alert"
    # Function must take only a single parameter (message) — no caller-supplied recipient
    arg_names = [a.arg for a in enclosing_fn.args.args]
    assert arg_names == ["message"]
    # First positional argument must be the string literal "me"
    assert call_node.args, "send_message must pass target as first argument"
    first_arg = call_node.args[0]
    assert isinstance(first_arg, ast.Constant) and first_arg.value == "me"


def test_request_code_endpoint_rbac_and_behaviors(tg_env, monkeypatch):
    svc = tg_env["svc"]
    fake = FakeHealthClient(connected=False, authorized=False)
    monkeypatch.setattr(svc, "client", fake)

    with TestClient(tg_env["app"]) as client:
        # Unauthenticated -> 401
        resp = client.post("/api/auth/telegram/request-code")
        assert resp.status_code == 401

        # Regular USER -> 403
        resp = client.post("/api/auth/telegram/request-code", headers={"X-Dev-User": "member@example.com"})
        assert resp.status_code == 403

        # ADMIN -> 200, calls send_code_request(PHONE), transitions to CODE_REQUIRED
        resp = client.post("/api/auth/telegram/request-code", headers={"X-Dev-User": "admin@example.com"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "code_sent"
        assert fake.code_requests == ["+84901234567"]
        assert svc.telegram_state["status"] == "CODE_REQUIRED"
        assert svc.telegram_state["phone_code_hash"] == "hash-12345"

        # Telethon error -> DISCONNECTED + error
        fake.code_request_error = RuntimeError("FloodWaitError")
        resp = client.post("/api/auth/telegram/request-code", headers={"X-Dev-User": "admin@example.com"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "error"
        assert svc.telegram_state["status"] == "DISCONNECTED"
        assert "FloodWaitError" in svc.telegram_state["error"]

        # Already authorized -> transitions to CONNECTED and runs _on_connected()
        fake.code_request_error = None
        fake._authorized = True
        on_connected_called = []
        monkeypatch.setattr(svc, "_on_connected", lambda: on_connected_called.append(True))

        resp = client.post("/api/auth/telegram/request-code", headers={"X-Dev-User": "admin@example.com"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "success"
        assert svc.telegram_state["status"] == "CONNECTED"
        assert svc.telegram_state["last_heartbeat_at"] is not None
        assert on_connected_called == [True]
        assert len(fake.sent_messages) == 1
        assert fake.sent_messages[0][0] == "me"


def test_full_dashboard_relogin_triggers_checkpoint_backfill_and_recovery_alert(tg_env, monkeypatch):
    svc = tg_env["svc"]
    group = FakeChat("Ops Team")

    # Seed an existing checkpoint message (telegram_id=50)
    svc.save_message_to_db(50, GROUP_ID, "existing msg", "Lan", "Ops Team", sent_at=_ago(hours=5))
    missed = FakeMessage(51, GROUP_ID, "please deploy hotfix", group, _ago(hours=1))
    fake = FakeHealthClient(
        dialogs=[FakeDialog(GROUP_ID, group, _ago(hours=1))],
        history={GROUP_ID: [missed]},
        connected=False,
        authorized=False,
    )
    monkeypatch.setattr(svc, "client", fake)

    with TestClient(tg_env["app"]) as client:
        # 1. Start DISCONNECTED
        status_before = client.get("/api/auth/telegram/status", headers={"X-Dev-User": "admin@example.com"}).json()
        assert status_before["status"] == "DISCONNECTED"
        assert status_before["connected"] is False

        # 2. Request login code
        req_resp = client.post("/api/auth/telegram/request-code", headers={"X-Dev-User": "admin@example.com"})
        assert req_resp.status_code == 200
        assert req_resp.json()["status"] == "code_sent"
        assert svc.telegram_state["status"] == "CODE_REQUIRED"

        # 3. Invalid code keeps CODE_REQUIRED open with inline error
        fake.sign_in_error = PhoneCodeInvalidError(request=None)
        bad_resp = client.post(
            "/api/auth/telegram/code",
            json={"code": "00000"},
            headers={"X-Dev-User": "admin@example.com"},
        )
        assert bad_resp.status_code == 200
        assert bad_resp.json()["status"] == "error"
        assert svc.telegram_state["status"] == "CODE_REQUIRED"
        assert svc.telegram_state["phone_code_hash"] == "hash-12345"

        # 4. Valid code transitions to CONNECTED, runs checkpoint backfill, and sends recovery alert
        fake.sign_in_error = None
        ok_resp = client.post(
            "/api/auth/telegram/code",
            json={"code": "12345"},
            headers={"X-Dev-User": "admin@example.com"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["status"] == "success"

        status_after = client.get("/api/auth/telegram/status", headers={"X-Dev-User": "admin@example.com"}).json()
        assert status_after["status"] == "CONNECTED"
        assert status_after["connected"] is True
        assert status_after["last_heartbeat_at"] is not None

    # Verify checkpoint backfill ran and ingested missed message 51 using min_id=50
    assert any(d["chat_id"] == GROUP_ID and d["min_id"] == 50 for d in fake.history_call_details)
    session = tg_env["db"].SessionLocal()
    try:
        stored_ids = [
            m.telegram_id
            for m in session.query(tg_env["database"].TelegramMessage)
            .filter_by(chat_id=GROUP_ID)
            .order_by(tg_env["database"].TelegramMessage.telegram_id.asc())
            .all()
        ]
    finally:
        session.close()
    assert stored_ids == [50, 51]

    # Verify recovery alert was sent to Saved Messages ("me")
    assert len(fake.sent_messages) == 1
    assert fake.sent_messages[0][0] == "me"
