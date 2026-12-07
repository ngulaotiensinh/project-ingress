"""Tests for E02 Story 3.2: Reply progress inference (Pydantic v2), latest-event-wins
task status with UTC status_updated_at (AD-11), Alembic migration 0007,
PUT /api/tasks/{task_id}/status enum validation (AD-8), spend-cap interaction,
and INV-1 AST verification.
"""
import ast
import asyncio
import datetime
import importlib
import json
import logging

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from test_e04_auth_and_hosting import BACKEND_DIR, _add_user, isolated_app  # noqa: F401
from test_telegram_backfill import FakeChat, FakeMessage, GROUP_ID
from test_telegram_health_and_relogin import FakeHealthClient


def _gemini_response(data, usage=None, status=200):
    text = data if isinstance(data, str) else json.dumps(data)
    body = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    if usage is not None:
        body["usageMetadata"] = usage
    return httpx.Response(status, json=body)


def _local_response(data, status=200):
    text = data if isinstance(data, str) else json.dumps(data)
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": text}}]},
    )


@pytest.fixture
def story_env(isolated_app, monkeypatch):  # noqa: F811
    """Isolated app + DB + reloaded ai_service and telegram_service with no network."""
    main_mod, database, db_utils, _ = isolated_app
    from services import ai_service, telegram_service

    importlib.reload(ai_service)
    importlib.reload(telegram_service)

    # Set/clear env AFTER reload so load_dotenv() cannot re-inject local .env values.
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-e02-3-2")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("LOCAL_LLM_URL", raising=False)
    monkeypatch.delenv("LOCAL_LLM_MODEL", raising=False)
    monkeypatch.delenv("LOCAL_LLM_API_KEY", raising=False)
    monkeypatch.delenv("AI_MONTHLY_SPEND_CAP_USD", raising=False)
    monkeypatch.delenv("GEMINI_INPUT_COST_PER_1M_USD", raising=False)
    monkeypatch.delenv("GEMINI_OUTPUT_COST_PER_1M_USD", raising=False)
    monkeypatch.delenv("TARGET_GROUPS", raising=False)
    monkeypatch.setenv("TELEGRAM_BACKFILL_DAYS", "0")
    monkeypatch.setattr(telegram_service, "TARGET_GROUPS", [])
    monkeypatch.setattr(ai_service, "RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(telegram_service, "BACKFILL_PAUSE_SECONDS", 0)

    _add_user(db_utils, database, "owner@example.com", role="ADMIN", full_name="Owner")

    yield {
        "app": main_mod.app,
        "ai": ai_service,
        "tg": telegram_service,
        "database": database,
        "db": db_utils,
    }
    importlib.reload(ai_service)
    importlib.reload(telegram_service)


def _seed_task_message(story_env, telegram_id=100, text="Anh Nam review GPKT giúp em", status="PENDING", status_updated_at=None):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]

    msg = tg.save_message_to_db(
        telegram_id,
        GROUP_ID,
        text,
        "Lan",
        "Ops Team",
        sent_at=datetime.datetime(2026, 12, 6, 8, 0, 0, tzinfo=datetime.timezone.utc),
    )
    assert msg is not None
    s = db_utils.SessionLocal()
    try:
        task = database.Task(
            title="Review GPKT",
            description="Review section 6",
            status=status,
            status_updated_at=status_updated_at,
            message_id=msg.id,
            chat_id=GROUP_ID,
            sender="Lan",
        )
        s.add(task)
        s.commit()
        s.refresh(task)
        return msg, task
    finally:
        s.close()


# --- E02-REQ-09 & E02-REQ-10: Pydantic v2 progress inference ---


def test_parse_progress_result_normalizes_valid_and_rejects_malformed(story_env, caplog):
    ai = story_env["ai"]

    assert ai._parse_progress_result('{"progress": "done"}') == "done"
    assert ai._parse_progress_result('{"progress": "  DONE  "}') == "done"
    assert ai._parse_progress_result('```json\n{"progress": "Not-Done"}\n```') == "not_done"
    assert ai._parse_progress_result('{"progress": "not done"}') == "not_done"
    assert ai._parse_progress_result('{"progress": "no_change"}') == "no_change"

    with caplog.at_level(logging.WARNING):
        assert ai._parse_progress_result("{not valid json") == "no_change"
        assert ai._parse_progress_result('["done"]') == "no_change"
        assert ai._parse_progress_result('{"progress": "in_progress"}') == "no_change"
        assert ai._parse_progress_result('{"progress": 123}') == "no_change"
        assert ai._parse_progress_result("{}") == "no_change"
        assert ai._parse_progress_result("") == "no_change"

    assert any("unparseable progress inference json" in r.getMessage().lower() for r in caplog.records)
    assert any("malformed progress inference result" in r.getMessage().lower() for r in caplog.records)


def test_infer_task_progress_uses_local_llm_zero_cost_and_gemini_fallback(story_env, monkeypatch):
    ai = story_env["ai"]
    database = story_env["database"]
    db_utils = story_env["db"]
    tasks = [{"id": 1, "title": "Review GPKT", "description": "Section 6", "status": "PENDING"}]
    seen = []

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        seen.append({"url": url, "json": json})
        if "local-llm" in url:
            return _local_response({"progress": "done"})
        return _gemini_response(
            {"progress": "not_done"},
            usage={"promptTokenCount": 500, "candidatesTokenCount": 50},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # 1. Local LLM path records $0 spend
    monkeypatch.setenv("LOCAL_LLM_URL", "http://local-llm:8080/v1/chat/completions")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "gemma-4-test")
    assert asyncio.run(ai.infer_task_progress("xong rồi anh ơi", tasks, "Review GPKT")) == "done"
    assert seen[0]["url"] == "http://local-llm:8080/v1/chat/completions"
    assert seen[0]["json"]["model"] == "gemma-4-test"

    ym = ai._current_utc_year_month()
    s = db_utils.SessionLocal()
    try:
        row = s.query(database.AIMonthlySpend).filter_by(year_month=ym).first()
        assert row is not None
        assert row.estimated_cost_usd == pytest.approx(0.0)
    finally:
        s.close()

    # 2. Gemini path uses configured model and records spend
    monkeypatch.delenv("LOCAL_LLM_URL")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-progress-test")
    assert asyncio.run(ai.infer_task_progress("chưa xong, vẫn lỗi", tasks, "Review GPKT")) == "not_done"
    assert seen[1]["url"].endswith("/models/gemini-progress-test:generateContent")

    s = db_utils.SessionLocal()
    try:
        row = s.query(database.AIMonthlySpend).filter_by(year_month=ym).first()
        assert row.input_tokens == 500
        assert row.output_tokens == 50
        assert row.estimated_cost_usd > 0.0
    finally:
        s.close()


@pytest.mark.parametrize("ingest_fn_name", ["ingest_message", "ingest_message_buffered"])
def test_reply_progress_done_not_done_no_change_and_malformed_both_paths(
    story_env, monkeypatch, caplog, ingest_fn_name
):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]
    group = FakeChat("Ops Team")
    orig_msg, task = _seed_task_message(story_env, telegram_id=200)
    orig_fake = FakeMessage(200, GROUP_ID, orig_msg.content, group, datetime.datetime(2026, 12, 6, 8, 0, tzinfo=datetime.timezone.utc))

    responses = [
        _gemini_response({"progress": "done"}),
        _gemini_response({"progress": "not_done"}),
        _gemini_response({"progress": "no_change"}),
        _gemini_response("<<<malformed json>>>"),
        _gemini_response({"progress": "unknown_state"}),
    ]

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    ingest_fn = getattr(tg, ingest_fn_name)

    t1 = datetime.datetime(2026, 12, 6, 9, 0, tzinfo=datetime.timezone.utc)
    t2 = datetime.datetime(2026, 12, 6, 10, 0, tzinfo=datetime.timezone.utc)
    t3 = datetime.datetime(2026, 12, 6, 11, 0, tzinfo=datetime.timezone.utc)
    t4 = datetime.datetime(2026, 12, 6, 12, 0, tzinfo=datetime.timezone.utc)
    t5 = datetime.datetime(2026, 12, 6, 13, 0, tzinfo=datetime.timezone.utc)

    # 1. "xong rồi" -> DONE
    assert asyncio.run(ingest_fn(FakeMessage(201, GROUP_ID, "xong rồi", group, t1, reply_to=orig_fake))) is True
    # 2. "chưa xong" -> PENDING
    assert asyncio.run(ingest_fn(FakeMessage(202, GROUP_ID, "chưa xong", group, t2, reply_to=orig_fake))) is True
    # 3. unrelated text -> no_change (stays PENDING at t2)
    assert asyncio.run(ingest_fn(FakeMessage(203, GROUP_ID, "để em xem thêm", group, t3, reply_to=orig_fake))) is True
    # 4 & 5. malformed JSON and unknown label -> comment saved, task unchanged, listener never crashes
    with caplog.at_level(logging.WARNING):
        assert asyncio.run(ingest_fn(FakeMessage(204, GROUP_ID, "ok anh", group, t4, reply_to=orig_fake))) is True
        assert asyncio.run(ingest_fn(FakeMessage(205, GROUP_ID, "check lại giúp em", group, t5, reply_to=orig_fake))) is True

    s = db_utils.SessionLocal()
    try:
        refreshed = s.query(database.Task).filter_by(id=task.id).first()
        assert refreshed.status == "PENDING"
        assert refreshed.status_updated_at == datetime.datetime(2026, 12, 6, 10, 0)

        comments = (
            s.query(database.TaskComment)
            .filter_by(message_id=orig_msg.id)
            .order_by(database.TaskComment.id.asc())
            .all()
        )
        assert [c.content for c in comments] == [
            "xong rồi",
            "chưa xong",
            "để em xem thêm",
            "ok anh",
            "check lại giúp em",
        ]
        # AD-4: Replies never create duplicate tasks
        assert s.query(database.Task).count() == 1
    finally:
        s.close()

    assert any("unparseable progress inference json" in r.getMessage().lower() for r in caplog.records)
    assert any("malformed progress inference result" in r.getMessage().lower() for r in caplog.records)


def test_buffered_live_reply_before_session_flush_transitions_created_task_on_flush(
    story_env, monkeypatch
):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]
    group = FakeChat("Ops Team")

    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    t_msg = datetime.datetime(2026, 12, 6, 15, 0, 0, tzinfo=vn_tz)  # 08:00 UTC
    t_reply = datetime.datetime(2026, 12, 6, 15, 2, 0, tzinfo=vn_tz)  # 08:02 UTC

    orig_fake = FakeMessage(
        250, GROUP_ID, "Anh Nam review GPKT giúp em trong sáng nay nhé", group, t_msg
    )
    reply_fake = FakeMessage(251, GROUP_ID, "xong rồi", group, t_reply, reply_to=orig_fake)

    async def fake_session_extract(messages, existing_tasks=None, chat_title=""):
        return {
            "create": [
                {
                    "source_message_id": messages[0]["id"],
                    "title": "Review GPKT",
                    "description": "Review GPKT trong sáng nay",
                    "assignee": "Nam",
                    "due_date": None,
                }
            ],
            "update": [],
        }

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        return _gemini_response({"progress": "done"})

    monkeypatch.setattr(tg, "extract_tasks_from_session", fake_session_extract)
    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setenv("SESSION_IDLE_SECONDS", "300")

    async def run_flow():
        # 1. Live message arrives and is buffered (no Task created yet)
        assert await tg.ingest_message_buffered(orig_fake) is True
        # 2. Reply arrives during debounce window BEFORE flush_chat_session()
        assert await tg.ingest_message_buffered(reply_fake) is True
        # 3. Session flushes -> Task created and buffered reply progress replayed
        created, updated = await tg.flush_chat_session(GROUP_ID)
        assert (created, updated) == (1, 0)

    asyncio.run(run_flow())

    s = db_utils.SessionLocal()
    try:
        tasks = s.query(database.Task).all()
        assert len(tasks) == 1
        assert tasks[0].status == "DONE"
        assert tasks[0].status_updated_at == datetime.datetime(2026, 12, 6, 8, 2, 0)

        comments = s.query(database.TaskComment).all()
        assert len(comments) == 1
        assert comments[0].content == "xong rồi"
        assert comments[0].created_at == datetime.datetime(2026, 12, 6, 8, 2, 0)
    finally:
        s.close()


def test_reply_to_non_task_message_saves_comment_and_skips_progress_inference(story_env, monkeypatch):
    tg = story_env["tg"]
    ai = story_env["ai"]
    database = story_env["database"]
    db_utils = story_env["db"]
    group = FakeChat("Ops Team")

    orig_msg = tg.save_message_to_db(300, GROUP_ID, "Chào cả nhà buổi sáng", "Nam", "Ops Team")
    orig_fake = FakeMessage(300, GROUP_ID, orig_msg.content, group, datetime.datetime(2026, 12, 6, 8, 0, tzinfo=datetime.timezone.utc))

    called = []

    async def fail_if_called(*args, **kwargs):
        called.append((args, kwargs))
        return "done"

    monkeypatch.setattr(ai, "infer_task_progress", fail_if_called)

    reply = FakeMessage(
        301,
        GROUP_ID,
        "chào anh",
        group,
        datetime.datetime(2026, 12, 6, 8, 5, tzinfo=datetime.timezone.utc),
        reply_to=orig_fake,
    )
    assert asyncio.run(tg.ingest_message(reply)) is True
    assert called == []

    s = db_utils.SessionLocal()
    try:
        comments = s.query(database.TaskComment).filter_by(message_id=orig_msg.id).all()
        assert [c.content for c in comments] == ["chào anh"]
    finally:
        s.close()


# --- E02-REQ-11: Alembic migration 0007 ---


def test_alembic_migration_0007_adds_status_updated_at_idempotently(tmp_path, monkeypatch):
    db_file = tmp_path / "mig_0007.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DB_URL", db_url)

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["skip_logging_config"] = True

    # Upgrade to 0006 first, then upgrade to head (0007)
    command.upgrade(cfg, "0006_ai_monthly_spend")
    engine = sa.create_engine(db_url)
    inspector = sa.inspect(engine)
    assert "status_updated_at" not in {c["name"] for c in inspector.get_columns("tasks")}

    command.upgrade(cfg, "head")
    # Second upgrade run must be idempotent
    command.upgrade(cfg, "head")

    inspector = sa.inspect(engine)
    cols = {c["name"]: c for c in inspector.get_columns("tasks")}
    assert "status_updated_at" in cols
    assert cols["status_updated_at"]["nullable"] is True

    # Downgrade to 0006 and re-upgrade cleanly
    command.downgrade(cfg, "0006_ai_monthly_spend")
    inspector = sa.inspect(engine)
    assert "status_updated_at" not in {c["name"] for c in inspector.get_columns("tasks")}

    command.upgrade(cfg, "head")
    inspector = sa.inspect(engine)
    assert "status_updated_at" in {c["name"] for c in inspector.get_columns("tasks")}
    engine.dispose()


# --- E02-REQ-12, E02-REQ-14, OKR-3, AD-11: Latest-event-wins out-of-order updates ---


def test_out_of_order_backfilled_reply_cannot_overwrite_newer_owner_update_but_later_reply_can(
    story_env, monkeypatch
):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]
    group = FakeChat("Ops Team")

    t2_utc_naive = datetime.datetime(2026, 12, 6, 12, 0, 0)
    # Owner already marked task DONE at T2
    orig_msg, task = _seed_task_message(
        story_env,
        telegram_id=400,
        status="DONE",
        status_updated_at=t2_utc_naive,
    )
    orig_fake = FakeMessage(
        400,
        GROUP_ID,
        orig_msg.content,
        group,
        datetime.datetime(2026, 12, 6, 8, 0, tzinfo=datetime.timezone.utc),
    )

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        return _gemini_response({"progress": "not_done"})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # Backfilled older reply at T1 < T2 (with +07:00 offset: 18:00+07:00 == 11:00 UTC)
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    t1_aware = datetime.datetime(2026, 12, 6, 18, 0, 0, tzinfo=vn_tz)
    assert asyncio.run(
        tg.ingest_message(FakeMessage(401, GROUP_ID, "chưa xong đâu anh", group, t1_aware, reply_to=orig_fake))
    ) is True

    # Equal timestamp reply at T2 == T2 (strict > required)
    t2_aware = datetime.datetime(2026, 12, 6, 12, 0, 0, tzinfo=datetime.timezone.utc)
    assert asyncio.run(
        tg.ingest_message(FakeMessage(402, GROUP_ID, "vẫn chưa xong", group, t2_aware, reply_to=orig_fake))
    ) is True

    s = db_utils.SessionLocal()
    try:
        refreshed = s.query(database.Task).filter_by(id=task.id).first()
        assert refreshed.status == "DONE"
        assert refreshed.status_updated_at == t2_utc_naive
    finally:
        s.close()

    # Later reply at T3 > T2 (19:30+07:00 == 12:30 UTC) -> MUST reopen to PENDING
    t3_aware = datetime.datetime(2026, 12, 6, 19, 30, 0, tzinfo=vn_tz)
    assert asyncio.run(
        tg.ingest_message(FakeMessage(403, GROUP_ID, "lỗi lại rồi, mở lại nhé", group, t3_aware, reply_to=orig_fake))
    ) is True

    s = db_utils.SessionLocal()
    try:
        refreshed = s.query(database.Task).filter_by(id=task.id).first()
        assert refreshed.status == "PENDING"
        assert refreshed.status_updated_at == datetime.datetime(2026, 12, 6, 12, 30, 0)

        comments = (
            s.query(database.TaskComment)
            .filter_by(message_id=orig_msg.id)
            .order_by(database.TaskComment.id.asc())
            .all()
        )
        assert [c.content for c in comments] == [
            "chưa xong đâu anh",
            "vẫn chưa xong",
            "lỗi lại rồi, mở lại nhé",
        ]
    finally:
        s.close()


# --- E02-REQ-13: PUT /api/tasks/{task_id}/status validation & latest-event-wins ---


def test_put_task_status_validates_enum_and_enforces_latest_event_wins(story_env):
    app = story_env["app"]
    database = story_env["database"]
    db_utils = story_env["db"]
    _, task = _seed_task_message(story_env, telegram_id=500, status="PENDING", status_updated_at=None)
    headers = {"X-Dev-User": "owner@example.com"}

    with TestClient(app) as client:
        # 1. Invalid status returns 422
        resp = client.put(f"/api/tasks/{task.id}/status?status=INVALID", headers=headers)
        assert resp.status_code == 422

        # 2. Unknown task returns 404
        resp = client.put("/api/tasks/999999/status?status=DONE", headers=headers)
        assert resp.status_code == 404

        # 3. Valid DONE returns 200 and stamps UTC status_updated_at
        before = datetime.datetime.utcnow() - datetime.timedelta(seconds=1)
        resp = client.put(f"/api/tasks/{task.id}/status?status=DONE", headers=headers)
        after = datetime.datetime.utcnow() + datetime.timedelta(seconds=1)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "DONE"
        assert body["status_updated_at"] is not None
        parsed_ts = datetime.datetime.fromisoformat(body["status_updated_at"])
        assert before <= parsed_ts <= after

        # 4. GET /api/tasks/ exposes status_updated_at
        list_resp = client.get("/api/tasks/", headers=headers)
        assert list_resp.status_code == 200
        listed = [item for item in list_resp.json() if item["id"] == task.id]
        assert len(listed) == 1
        assert listed[0]["status_updated_at"] is not None

        # 5. Valid PENDING updates status and advances status_updated_at
        resp = client.put(f"/api/tasks/{task.id}/status?status=PENDING", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "PENDING"

        # 6. Stale owner request vs newer status_updated_at leaves status unchanged
        future_ts = datetime.datetime.utcnow() + datetime.timedelta(hours=1)
        s = db_utils.SessionLocal()
        try:
            db_task = s.query(database.Task).filter_by(id=task.id).first()
            db_task.status = "DONE"
            db_task.status_updated_at = future_ts
            s.commit()
        finally:
            s.close()

        resp = client.put(f"/api/tasks/{task.id}/status?status=PENDING", headers=headers)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "DONE"
        assert datetime.datetime.fromisoformat(body["status_updated_at"]) == future_ts


# --- INV-1 & Spend-cap interaction during progress inference ---


def test_progress_inference_respects_monthly_spend_cap_and_alerts_saved_messages_once(
    story_env, monkeypatch
):
    ai = story_env["ai"]
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]
    group = FakeChat("Ops Team")

    monkeypatch.setenv("AI_MONTHLY_SPEND_CAP_USD", "10.0")
    ym = ai._current_utc_year_month()
    # Pre-seed spend already at cap ($10.00)
    ai._record_ai_spend(1_000_000, 0, 10.0, ym)

    fake_client = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(tg, "client", fake_client)

    http_calls = []

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        http_calls.append(url)
        return _gemini_response({"progress": "done"})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    orig_msg, task = _seed_task_message(story_env, telegram_id=600, status="PENDING")
    orig_fake = FakeMessage(
        600,
        GROUP_ID,
        orig_msg.content,
        group,
        datetime.datetime(2026, 12, 6, 8, 0, tzinfo=datetime.timezone.utc),
    )

    reply1 = FakeMessage(
        601,
        GROUP_ID,
        "xong rồi anh",
        group,
        datetime.datetime(2026, 12, 6, 9, 0, tzinfo=datetime.timezone.utc),
        reply_to=orig_fake,
    )
    reply2 = FakeMessage(
        602,
        GROUP_ID,
        "em gửi lại rồi nhé",
        group,
        datetime.datetime(2026, 12, 6, 9, 5, tzinfo=datetime.timezone.utc),
        reply_to=orig_fake,
    )

    assert asyncio.run(tg.ingest_message(reply1)) is True
    assert asyncio.run(tg.ingest_message(reply2)) is True

    # Gemini was never called; Saved Messages alert sent exactly once to "me"
    assert http_calls == []
    assert len(fake_client.sent_messages) == 1
    assert fake_client.sent_messages[0][0] == "me"

    s = db_utils.SessionLocal()
    try:
        refreshed = s.query(database.Task).filter_by(id=task.id).first()
        assert refreshed.status == "PENDING"
        assert refreshed.status_updated_at is None
        comments = (
            s.query(database.TaskComment)
            .filter_by(message_id=orig_msg.id)
            .order_by(database.TaskComment.id.asc())
            .all()
        )
        assert [c.content for c in comments] == ["xong rồi anh", "em gửi lại rồi nhé"]
    finally:
        s.close()


def test_inv1_ast_single_telethon_send_call_targeting_me():
    forbidden = {"send_message", "send_file", "forward_messages", "send_read_acknowledge"}
    hits = []

    for py_file in BACKEND_DIR.rglob("*.py"):
        if "tests" in py_file.parts or "__pycache__" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        class Visitor(ast.NodeVisitor):
            def __init__(self):
                self.stack = []

            def visit_FunctionDef(self, node):
                self.stack.append(node)
                self.generic_visit(node)
                self.stack.pop()

            def visit_AsyncFunctionDef(self, node):
                self.stack.append(node)
                self.generic_visit(node)
                self.stack.pop()

            def visit_Call(self, node):
                if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden:
                    hits.append((py_file.relative_to(BACKEND_DIR).as_posix(), self.stack[-1].name, node))
                self.generic_visit(node)

        Visitor().visit(tree)

    assert len(hits) == 1
    rel_path, fn_name, call_node = hits[0]
    assert rel_path == "services/telegram_service.py"
    assert fn_name == "send_saved_messages_alert"
    assert isinstance(call_node.args[0], ast.Constant) and call_node.args[0].value == "me"
