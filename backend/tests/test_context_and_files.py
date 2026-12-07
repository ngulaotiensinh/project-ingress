"""Tests for local Gemma 4 priority/fallback, task chat context, and file attachments."""
import asyncio
import datetime
import json
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from test_e04_auth_and_hosting import _add_user, isolated_app  # noqa: F401
from test_telegram_backfill import GROUP_ID, FakeChat, FakeMessage, tg  # noqa: F401

HEADERS = {"X-Dev-User": "owner@divm.stream"}
BASE_TIME = datetime.datetime(2026, 12, 1, 9, 0, tzinfo=datetime.timezone.utc)


def test_local_llm_gemma4_is_prioritized_when_configured(monkeypatch):
    import services.ai_service as ai

    monkeypatch.setenv("LOCAL_LLM_URL", "http://localhost:8080/v1/chat/completions")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "gemma-4")
    monkeypatch.setenv("GEMINI_API_KEY", "unused-fallback")

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        body = json.loads(request.content.decode())
        assert body["model"] == "gemma-4"
        assert "Recent conversation context" in body["messages"][1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"tasks": [{"title": "Review IOC setup", "description": "Check IOC setup this morning"}]}
                            )
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig_client(transport=transport, **kw))

    tasks = asyncio.run(
        ai.extract_tasks(
            "Xem setup luôn sáng nay ạ",
            context_messages=[{"sender": "Lan", "content": "Sáng nay họp triển khai IOC Tòa án"}],
        )
    )
    assert calls == ["http://localhost:8080/v1/chat/completions"]
    assert len(tasks) == 1
    assert tasks[0]["title"] == "Review IOC setup"


def test_local_llm_failure_falls_back_to_gemini(monkeypatch):
    import services.ai_service as ai

    monkeypatch.setenv("LOCAL_LLM_URL", "http://localhost:8080/v1/chat/completions")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "localhost:8080" in str(request.url):
            raise httpx.ConnectError("Connection refused")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": json.dumps({"tasks": [{"title": "Fallback task", "description": "From Gemini"}]})}
                            ]
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig_client(transport=transport, **kw))

    tasks = asyncio.run(ai.extract_tasks("Nhờ kiểm tra báo cáo"))
    assert len(calls) == 2
    assert "localhost:8080" in calls[0]
    assert "generativelanguage.googleapis.com" in calls[1]
    assert [t["title"] for t in tasks] == ["Fallback task"]


def test_task_context_returns_before_source_and_after_messages(tg, isolated_app, monkeypatch):  # noqa: F811
    svc = tg["svc"]
    chat = FakeChat("IOC Group")
    msgs = [
        FakeMessage(10, GROUP_ID, "Hôm nay họp dự án IOC nhé", chat, BASE_TIME, sender="Sếp"),
        FakeMessage(11, GROUP_ID, "please xem setup luôn sáng nay ạ", chat, BASE_TIME + datetime.timedelta(minutes=2), sender="Minh"),
        FakeMessage(12, GROUP_ID, "Vâng em đang kiểm tra rồi ạ", chat, BASE_TIME + datetime.timedelta(minutes=5), sender="Nam"),
    ]
    for m in msgs:
        asyncio.run(svc.ingest_message(m))

    monkeypatch.setenv("ENV", "local")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")

    with TestClient(main_mod.app) as client:
        tasks = client.get("/api/tasks/", headers=HEADERS).json()
        assert len(tasks) == 1
        ctx_resp = client.get(f"/api/tasks/{tasks[0]['id']}/context", headers=HEADERS)
        assert ctx_resp.status_code == 200
        ctx = ctx_resp.json()

    assert [m["telegram_id"] for m in ctx["messages"]] == [10, 11, 12]
    assert [m["is_source"] for m in ctx["messages"]] == [False, True, False]
    assert ctx["messages"][0]["sender"] == "Sếp"
    assert ctx["messages"][2]["sender"] == "Nam"


class FakeMediaMessage(FakeMessage):
    def __init__(self, *args, file_name="BaoCao.pdf", file_bytes=b"%PDF-1.4 sample", mime_type="application/pdf", **kwargs):
        super().__init__(*args, **kwargs)
        self.document = object()
        self.photo = None
        self._file_bytes = file_bytes

        class _File:
            pass

        self.file = _File()
        self.file.name = file_name
        self.file.mime_type = mime_type
        self.file.size = len(file_bytes)
        self.file.ext = Path(file_name).suffix

    async def download_media(self, file=None):
        Path(file).write_bytes(self._file_bytes)
        return str(file)


def test_attachment_saved_listed_and_downloaded(tg, isolated_app, tmp_path, monkeypatch):  # noqa: F811
    files_dir = tmp_path / "files"
    monkeypatch.setenv("FILES_DIR", str(files_dir))
    svc = tg["svc"]
    chat = FakeChat("Ban Lãnh Đạo")

    msg = FakeMediaMessage(
        20,
        GROUP_ID,
        "please tham khảo tài liệu đính kèm",
        chat,
        BASE_TIME,
        sender="Giám đốc",
        file_name="KeHoach_Q4.pdf",
        file_bytes=b"%PDF-1.4 important-doc",
    )
    asyncio.run(svc.ingest_message(msg))

    monkeypatch.setenv("ENV", "local")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")

    with TestClient(main_mod.app) as client:
        tasks = client.get("/api/tasks/", headers=HEADERS).json()
        assert len(tasks) == 1
        assert len(tasks[0]["attachments"]) == 1
        att_id = tasks[0]["attachments"][0]["id"]
        assert tasks[0]["attachments"][0]["file_name"] == "KeHoach_Q4.pdf"

        files = client.get("/api/tasks/files", params={"q": "KeHoach"}, headers=HEADERS).json()
        assert len(files) == 1
        assert files[0]["id"] == att_id
        assert files[0]["chat_title"] == "Ban Lãnh Đạo"

        dl = client.get(f"/api/tasks/attachments/{att_id}", headers=HEADERS)
        assert dl.status_code == 200
        assert dl.content == b"%PDF-1.4 important-doc"
