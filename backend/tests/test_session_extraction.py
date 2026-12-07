"""Tests for conversation-session grouping, create/update upsert, and ai_processed_at."""
import asyncio
import datetime
import importlib
import json

import httpx

from test_e04_auth_and_hosting import isolated_app  # noqa: F401
from test_telegram_backfill import GROUP_ID

BASE = datetime.datetime(2026, 12, 5, 1, 15, 0)


def test_split_messages_into_sessions_by_gap_and_max_count():
    from services.telegram_service import split_messages_into_sessions

    msgs = [
        {"id": 1, "created_at": BASE},
        {"id": 2, "created_at": BASE + datetime.timedelta(minutes=2)},
        {"id": 3, "created_at": BASE + datetime.timedelta(minutes=5)},
        # 25-minute gap -> new session
        {"id": 4, "created_at": BASE + datetime.timedelta(minutes=30)},
        {"id": 5, "created_at": BASE + datetime.timedelta(minutes=31)},
        {"id": 6, "created_at": BASE + datetime.timedelta(minutes=32)},
    ]
    sessions = split_messages_into_sessions(msgs, max_gap_seconds=900, max_messages=2)
    assert [[m["id"] for m in s] for s in sessions] == [[1, 2], [3], [4, 5], [6]]


def test_session_extraction_consolidates_and_updates_existing_task(isolated_app, monkeypatch):  # noqa: F401
    _, database, db_utils, _ = isolated_app
    import services.telegram_service as tg_svc
    importlib.reload(tg_svc)

    monkeypatch.setenv("LOCAL_LLM_URL", "http://192.168.2.222:8080/v1/chat/completions")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "mlx-community/gemma-4-e4b-it-4bit")

    # Seed 4 messages in session 1 and 1 follow-up message in session 2
    s = db_utils.SessionLocal()
    m1 = database.TelegramMessage(telegram_id=101, chat_id=GROUP_ID, chat_title="IOC-TOAAN", sender="Tuấn", content="anh cho em thêm tính năng account tỉnh tự đổi mật khẩu nhé", created_at=BASE)
    m2 = database.TelegramMessage(telegram_id=102, chat_id=GROUP_ID, chat_title="IOC-TOAAN", sender="Tuấn", content="hiện đang chung mật khẩu", created_at=BASE + datetime.timedelta(minutes=1))
    m3 = database.TelegramMessage(telegram_id=103, chat_id=GROUP_ID, chat_title="IOC-TOAAN", sender="Tuấn", content="ý em là tự động bật tab đổi mk lần đầu khi đăng nhập", created_at=BASE + datetime.timedelta(minutes=2))
    m4 = database.TelegramMessage(telegram_id=104, chat_id=GROUP_ID, chat_title="IOC-TOAAN", sender="Tuấn", content="trừ tk chánh án nhé", created_at=BASE + datetime.timedelta(minutes=30))
    s.add_all([m1, m2, m3, m4])
    s.commit()
    ids = [m1.id, m2.id, m3.id, m4.id]
    s.close()

    call_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] == 1:
            reply = {
                "create": [
                    {
                        "source_message_id": ids[0],
                        "title": "Bật tự động đổi mật khẩu lần đầu cho tài khoản IOC tỉnh",
                        "description": "Các account tỉnh đang dùng chung mật khẩu, cần tự động bật tab đổi mật khẩu lần đầu khi đăng nhập.",
                        "assignee": ["Minh", "@thinc_dgs"],
                        "due_date": None,
                    }
                ],
                "update": [],
            }
        else:
            body = json.loads(request.content.decode())
            assert "EXISTING PENDING TASKS" in body["messages"][1]["content"]
            reply = {
                "create": [],
                "update": [
                    {
                        "task_id": 1,
                        "append_description": "Ngoại lệ: trừ tài khoản Chánh án.",
                        "comment": "Tuấn bổ sung: trừ tk chánh án",
                    }
                ],
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: orig_client(transport=transport, **kw))

    sess1 = [
        {"id": ids[0], "chat_id": GROUP_ID, "chat_title": "IOC-TOAAN", "sender": "Tuấn", "content": m1.content, "time_str": "08:15"},
        {"id": ids[1], "chat_id": GROUP_ID, "chat_title": "IOC-TOAAN", "sender": "Tuấn", "content": m2.content, "time_str": "08:16"},
        {"id": ids[2], "chat_id": GROUP_ID, "chat_title": "IOC-TOAAN", "sender": "Tuấn", "content": m3.content, "time_str": "08:17"},
    ]
    c1, u1 = asyncio.run(tg_svc.process_session_messages(GROUP_ID, sess1, "IOC-TOAAN"))
    assert (c1, u1) == (1, 0)

    sess2 = [
        {"id": ids[3], "chat_id": GROUP_ID, "chat_title": "IOC-TOAAN", "sender": "Tuấn", "content": m4.content, "time_str": "08:45"},
    ]
    c2, u2 = asyncio.run(tg_svc.process_session_messages(GROUP_ID, sess2, "IOC-TOAAN"))
    assert (c2, u2) == (0, 1)

    s = db_utils.SessionLocal()
    try:
        tasks = s.query(database.Task).all()
        assert len(tasks) == 1
        assert tasks[0].message_id == ids[0]
        assert tasks[0].assignee == "Minh, @thinc_dgs"
        assert "trừ tài khoản Chánh án" in tasks[0].description
        assert len(tasks[0].comments) == 1
        processed = s.query(database.TelegramMessage).filter(database.TelegramMessage.ai_processed_at.isnot(None)).count()
        assert processed == 4
    finally:
        s.close()


def test_noise_only_session_skips_llm(isolated_app, monkeypatch):  # noqa: F401
    _, database, db_utils, _ = isolated_app
    import services.telegram_service as tg_svc
    importlib.reload(tg_svc)

    s = db_utils.SessionLocal()
    m1 = database.TelegramMessage(telegram_id=201, chat_id=GROUP_ID, chat_title="HSCV", sender="hscv_mae_monitor", content="⚠️ [WARNING] RAM 80%", created_at=BASE)
    m2 = database.TelegramMessage(telegram_id=202, chat_id=GROUP_ID, chat_title="HSCV", sender="Lan", content="[File: report.pdf]", created_at=BASE)
    s.add_all([m1, m2])
    s.commit()
    ids = [m1.id, m2.id]
    s.close()

    called = {"flag": False}

    async def fail_if_called(*args, **kwargs):
        called["flag"] = True
        return {"create": [], "update": []}

    monkeypatch.setattr(tg_svc, "extract_tasks_from_session", fail_if_called)

    c, u = asyncio.run(
        tg_svc.process_session_messages(
            GROUP_ID,
            [
                {"id": ids[0], "sender": "hscv_mae_monitor", "content": "⚠️ [WARNING] RAM 80%"},
                {"id": ids[1], "sender": "Lan", "content": "[File: report.pdf]"},
            ],
            "HSCV",
        )
    )
    assert (c, u) == (0, 0)
    assert called["flag"] is False
