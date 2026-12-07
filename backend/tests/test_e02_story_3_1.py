"""Tests for E02 Story 3.1: Pydantic validation, env config, message_id linking,
startup recovery, UTC monthly cloud AI spend cap, Saved Messages alert (INV-1),
and Alembic migration 0006.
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

from test_e04_auth_and_hosting import BACKEND_DIR, isolated_app  # noqa: F401
from test_telegram_backfill import FakeChat, FakeMessage, GROUP_ID, OTHER_ID, _ago
from test_telegram_health_and_relogin import FakeHealthClient


def _gemini_response(data, usage=None, status=200):
    body = {"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]}
    if usage is not None:
        body["usageMetadata"] = usage
    return httpx.Response(status, json=body)


def _local_response(data, status=200):
    return httpx.Response(
        status,
        json={"choices": [{"message": {"content": json.dumps(data)}}]},
    )


@pytest.fixture
def story_env(isolated_app, monkeypatch):  # noqa: F811
    """Isolated DB + reloaded ai_service and telegram_service with no network."""
    _, database, db_utils, _ = isolated_app
    from services import ai_service, telegram_service

    importlib.reload(ai_service)
    importlib.reload(telegram_service)

    # Set/clear env AFTER reload so load_dotenv() inside the modules cannot re-inject .env values.
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-e02")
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

    yield {
        "ai": ai_service,
        "tg": telegram_service,
        "database": database,
        "db": db_utils,
    }
    importlib.reload(ai_service)
    importlib.reload(telegram_service)


# --- E02-REQ-01 & E02-REQ-02: Pydantic v2 validation ---

def test_single_message_pydantic_validation_keeps_valid_and_skips_malformed(story_env, caplog):
    ai = story_env["ai"]
    raw = json.dumps({
        "tasks": [
            {
                "title": "  Review GPKT IOC Gia Lai  ",
                "description": "Review section 6",
                "assignee": ["@Nam", "Lan"],
                "due_date": "2026-12-15",
            },
            {
                "title": "Task with null due date",
                "due_date": "null",
            },
            {
                "title": "",
                "description": "blank title must be dropped",
            },
            {
                "description": "missing title must be dropped",
            },
            {
                "title": "Bad relative date",
                "due_date": "tomorrow",
            },
            {
                "title": "Impossible calendar date",
                "due_date": "2026-02-30",
            },
            "not-a-dict",
        ]
    })

    with caplog.at_level(logging.WARNING):
        result = ai._parse_json_tasks(raw)

    assert result == [
        {
            "title": "Review GPKT IOC Gia Lai",
            "description": "Review section 6",
            "assignee": "@Nam, Lan",
            "due_date": "2026-12-15",
        },
        {
            "title": "Task with null due date",
            "due_date": None,
        },
    ]
    assert any("Skipping malformed extracted task" in r.getMessage() for r in caplog.records)


def test_single_message_unparseable_json_returns_empty_without_crashing(story_env, caplog):
    ai = story_env["ai"]
    with caplog.at_level(logging.WARNING):
        assert ai._parse_json_tasks("{not valid json") == []
    assert any("unparseable" in r.getMessage().lower() for r in caplog.records)


def test_session_actions_pydantic_validation_keeps_valid_and_skips_malformed(story_env, caplog):
    ai = story_env["ai"]
    raw = json.dumps({
        "create": [
            {
                "source_message_id": 10,
                "title": "Valid session task",
                "description": "Consolidated details",
                "assignee": ["Minh", "@An"],
                "due_date": "2026-12-20",
            },
            {
                "source_message_id": 999,  # not in valid_msg_ids
                "title": "Unknown source message",
            },
            {
                "source_message_id": "bad_idx",
                "title": "Non-integer source id",
            },
            {
                "source_message_id": 10,
                "title": "   ",  # blank title
            },
            {
                "source_message_id": 10,
                "title": "Bad due date",
                "due_date": "next friday",
            },
        ],
        "update": [
            {
                "task_id": 42,
                "append_description": "Exclude admin account",
                "due_date": "2026-12-22",
                "comment": "Updated exception",
            },
            {
                "task_id": 999,  # unknown task_id
                "comment": "Should skip",
            },
            {
                "task_id": 42,
                "due_date": "2026-13-45",  # invalid date
                "comment": "Should skip malformed update",
            },
        ],
    })

    with caplog.at_level(logging.WARNING):
        parsed = ai._parse_session_actions(raw, valid_msg_ids=[10, 11], valid_task_ids={42})

    assert parsed == {
        "create": [
            {
                "source_message_id": 10,
                "title": "Valid session task",
                "description": "Consolidated details",
                "assignee": "Minh, @An",
                "due_date": "2026-12-20",
            }
        ],
        "update": [
            {
                "task_id": 42,
                "title": None,
                "append_description": "Exclude admin account",
                "assignee": None,
                "due_date": "2026-12-22",
                "comment": "Updated exception",
            }
        ],
    }
    assert any("Skipping malformed session" in r.getMessage() for r in caplog.records)
    assert ai._parse_session_actions("<<<not json>>>", [10], {42}) is None


# --- E02-REQ-03: tasks.message_id always links to an existing messages.id ---

def test_save_tasks_and_apply_session_actions_require_valid_message_id(story_env):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]

    msg = tg.save_message_to_db(101, GROUP_ID, "Please deploy v2", "Nam", "Ops")
    assert msg is not None

    # Valid message_id persists and links tasks.message_id
    tg.save_tasks([{"title": "Deploy v2", "description": "Prod"}], msg.id)
    # Invalid / missing message_id must skip persisting
    tg.save_tasks([{"title": "Orphan 1"}], None)
    tg.save_tasks([{"title": "Orphan 2"}], 999999)

    # Method C apply_session_actions: valid source persists, invalid source skipped
    created, updated = tg.apply_session_actions(
        GROUP_ID,
        [{"id": msg.id, "sender": "Nam", "content": "Please deploy v2"}],
        {
            "create": [
                {"source_message_id": msg.id, "title": "Method C valid task", "description": "OK"},
                {"source_message_id": 888888, "title": "Method C orphan task", "description": "Skip"},
                {"source_message_id": None, "title": "Method C null source", "description": "Skip"},
            ],
            "update": [],
        },
    )
    assert (created, updated) == (1, 0)

    s = db_utils.SessionLocal()
    try:
        tasks = s.query(database.Task).order_by(database.Task.id.asc()).all()
        assert [(t.title, t.message_id) for t in tasks] == [
            ("Deploy v2", msg.id),
            ("Method C valid task", msg.id),
        ]
    finally:
        s.close()


# --- E02-REQ-04: Custom LLM env config ---

def test_llm_requests_use_exact_env_config_values(story_env, monkeypatch):
    ai = story_env["ai"]
    requests = []

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        requests.append({"url": url, "headers": headers, "json": json})
        if "local-llm.test" in url:
            return _local_response({"tasks": [{"title": "Local task"}]})
        return _gemini_response({"tasks": [{"title": "Gemini task"}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # 1. Local LLM custom URL & model
    monkeypatch.setenv("LOCAL_LLM_URL", "http://local-llm.test:9090/v1/chat/completions")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "custom-gemma-test")
    assert asyncio.run(ai.extract_tasks("Please test local")) == [{"title": "Local task"}]
    assert requests[0]["url"] == "http://local-llm.test:9090/v1/chat/completions"
    assert requests[0]["json"]["model"] == "custom-gemma-test"

    # 2. Gemini custom model (when local LLM unset)
    monkeypatch.delenv("LOCAL_LLM_URL")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom-test-model")
    assert asyncio.run(ai.extract_tasks("Please test gemini")) == [{"title": "Gemini task"}]
    assert requests[1]["url"].endswith("/models/gemini-custom-test-model:generateContent")


# --- E02-REQ-05: Startup recovery of unextracted messages ---

def test_startup_recovery_flushes_unprocessed_messages_and_handles_failures(story_env, monkeypatch):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]

    base = datetime.datetime(2026, 12, 6, 9, 0, 0)
    s = db_utils.SessionLocal()
    m1 = database.TelegramMessage(telegram_id=1, chat_id=GROUP_ID, chat_title="Team A", sender="Nam", content="Anh Nam review GPKT dự án IOC giúp em", created_at=base)
    m2 = database.TelegramMessage(telegram_id=2, chat_id=GROUP_ID, chat_title="Team A", sender="Nam", content="Nhớ gửi trước thứ 6 nhé", created_at=base + datetime.timedelta(minutes=2))
    m3 = database.TelegramMessage(telegram_id=3, chat_id=OTHER_ID, chat_title="Team B", sender="Lan", content="Lan cập nhật báo cáo tiến độ tuần này", created_at=base)
    # Already has a task linked -> should be stamped without calling LLM
    m_linked = database.TelegramMessage(telegram_id=4, chat_id=GROUP_ID, chat_title="Team A", sender="An", content="Already extracted earlier", created_at=base - datetime.timedelta(hours=1))
    # Already processed -> should not be touched
    m_done = database.TelegramMessage(telegram_id=5, chat_id=GROUP_ID, chat_title="Team A", sender="An", content="Already done", created_at=base - datetime.timedelta(hours=2), ai_processed_at=base)
    s.add_all([m1, m2, m3, m_linked, m_done])
    s.commit()
    s.add(database.Task(title="Pre-existing task", description="", message_id=m_linked.id, chat_id=GROUP_ID))
    s.commit()
    ids = {"m1": m1.id, "m2": m2.id, "m3": m3.id, "m_linked": m_linked.id, "m_done": m_done.id}
    s.close()

    seen_batches = []

    async def fake_session_extract(messages, existing_tasks=None, chat_title=""):
        seen_batches.append((chat_title, [m["id"] for m in messages]))
        if chat_title == "Team B":
            # Simulate extraction failure / cap hit on Team B: must leave ai_processed_at NULL
            return None
        return {
            "create": [
                {
                    "source_message_id": messages[0]["id"],
                    "title": f"Recovered task for {chat_title}",
                    "description": "Merged from startup recovery",
                    "assignee": "Nam",
                    "due_date": "2026-12-11",
                }
            ],
            "update": [],
        }

    monkeypatch.setattr(tg, "extract_tasks_from_session", fake_session_extract)

    # Trigger via _on_connected() with TELEGRAM_BACKFILL_DAYS=0 to verify startup hook
    fake_client = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(tg, "client", fake_client)

    async def run_on_connected():
        tg._on_connected()
        assert tg._recovery_task is not None
        await tg._recovery_task
        await tg.stop_telegram_listener()

    asyncio.run(run_on_connected())

    # m_linked and m_done were NOT sent to LLM; Team A and Team B were grouped separately
    assert ("Team A", [ids["m1"], ids["m2"]]) in seen_batches
    assert ("Team B", [ids["m3"]]) in seen_batches

    s = db_utils.SessionLocal()
    try:
        msgs = {m.id: m for m in s.query(database.TelegramMessage).all()}
        assert msgs[ids["m1"]].ai_processed_at is not None
        assert msgs[ids["m2"]].ai_processed_at is not None
        assert msgs[ids["m_linked"]].ai_processed_at is not None
        # Team B failed extraction -> left NULL for future retry
        assert msgs[ids["m3"]].ai_processed_at is None

        recovered_tasks = (
            s.query(database.Task)
            .filter(database.Task.title == "Recovered task for Team A")
            .all()
        )
        assert len(recovered_tasks) == 1
        assert recovered_tasks[0].message_id == ids["m1"]
    finally:
        s.close()


# --- E02-REQ-06, E02-REQ-07, E02-REQ-08, INV-1: Spend tracking, cap & alert ---

def test_spend_tracking_gemini_usage_fallback_and_local_zero_cost(story_env, monkeypatch):
    ai = story_env["ai"]
    database = story_env["database"]
    db_utils = story_env["db"]

    monkeypatch.setenv("GEMINI_INPUT_COST_PER_1M_USD", "1.0")
    monkeypatch.setenv("GEMINI_OUTPUT_COST_PER_1M_USD", "2.0")

    responses = [
        # 1. Gemini with explicit usageMetadata: 1_000_000 in ($1.00) + 500_000 out ($1.00) = $2.00
        _gemini_response(
            {"tasks": [{"title": "Task 1"}]},
            usage={"promptTokenCount": 1_000_000, "candidatesTokenCount": 500_000},
        ),
        # 2. Gemini without usageMetadata -> char-based fallback (> $0, never crashes)
        _gemini_response({"tasks": [{"title": "Task 2"}]}),
        # 3. Local LLM -> adds $0
        _local_response({"tasks": [{"title": "Local Task"}]}),
    ]

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        return responses.pop(0)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    assert asyncio.run(ai.extract_tasks("First paid call")) == [{"title": "Task 1"}]
    ym = ai._current_utc_year_month()
    s = db_utils.SessionLocal()
    try:
        row = s.query(database.AIMonthlySpend).filter_by(year_month=ym).first()
        assert row is not None
        assert row.input_tokens == 1_000_000
        assert row.output_tokens == 500_000
        assert row.estimated_cost_usd == pytest.approx(2.0, rel=1e-6)
        assert row.cap_alert_sent_at is None
    finally:
        s.close()

    # Second call without usageMetadata increases spend via char estimate
    assert asyncio.run(ai.extract_tasks("Second paid call without usage")) == [{"title": "Task 2"}]
    s = db_utils.SessionLocal()
    try:
        row = s.query(database.AIMonthlySpend).filter_by(year_month=ym).first()
        spend_after_second = row.estimated_cost_usd
        assert spend_after_second > 2.0
    finally:
        s.close()

    # Local LLM call adds $0 spend
    monkeypatch.setenv("LOCAL_LLM_URL", "http://127.0.0.1:8080/v1/chat/completions")
    assert asyncio.run(ai.extract_tasks("Local call")) == [{"title": "Local Task"}]
    s = db_utils.SessionLocal()
    try:
        row = s.query(database.AIMonthlySpend).filter_by(year_month=ym).first()
        assert row.estimated_cost_usd == pytest.approx(spend_after_second, rel=1e-9)
    finally:
        s.close()


def test_monthly_spend_cap_skips_gemini_alerts_once_preserves_messages_and_resets_next_month(story_env, monkeypatch):
    ai = story_env["ai"]
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]

    monkeypatch.setenv("AI_MONTHLY_SPEND_CAP_USD", "10.0")
    monkeypatch.setenv("GEMINI_INPUT_COST_PER_1M_USD", "10.0")
    monkeypatch.setenv("GEMINI_OUTPUT_COST_PER_1M_USD", "10.0")

    fake_client = FakeHealthClient(connected=True, authorized=True)
    monkeypatch.setattr(tg, "client", fake_client)

    current_month = {"ym": "2026-12"}
    monkeypatch.setattr(ai, "_current_utc_year_month", lambda now=None: current_month["ym"])

    http_calls = []

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        http_calls.append(url)
        if "local-llm" in url:
            return _local_response({"tasks": [{"title": "Local still works"}]})
        return _gemini_response(
            {"tasks": [{"title": "Paid task"}]},
            usage={"promptTokenCount": 1_000_000, "candidatesTokenCount": 0},  # $10.00 -> hits cap!
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # 1. First paid Gemini call hits $10.00 cap and sends exactly ONE Saved Messages alert
    assert asyncio.run(ai.extract_tasks("Trigger cap call")) == [{"title": "Paid task"}]
    assert len(http_calls) == 1
    assert len(fake_client.sent_messages) == 1
    assert fake_client.sent_messages[0][0] == "me"
    assert "2026-12" in fake_client.sent_messages[0][1]

    # 2. Subsequent single-message and Method C Gemini calls are skipped with 0 HTTP calls & no duplicate alert
    assert asyncio.run(ai.extract_tasks("Should be skipped")) == []
    assert asyncio.run(
        ai.extract_tasks_from_session(
            [{"id": 1, "sender": "Nam", "content": "Should also skip", "time_str": "10:00"}]
        )
    ) is None
    assert len(http_calls) == 1
    assert len(fake_client.sent_messages) == 1

    # 3. Raw messages ingested via ingest_message are STILL saved in DB (ai_processed_at stays NULL)
    group = FakeChat("Ops Team")
    msg = FakeMessage(501, GROUP_ID, "Please deploy hotfix after cap", group, _ago(hours=1))
    assert asyncio.run(tg.ingest_message(msg)) is True
    assert len(http_calls) == 1  # Gemini still skipped
    s = db_utils.SessionLocal()
    try:
        stored = s.query(database.TelegramMessage).filter_by(telegram_id=501, chat_id=GROUP_ID).first()
        assert stored is not None
        assert stored.content == "Please deploy hotfix after cap"
        assert stored.ai_processed_at is None
    finally:
        s.close()

    # 4. Local LLM remains unaffected even while cloud cap is reached
    monkeypatch.setenv("LOCAL_LLM_URL", "http://local-llm:8080/v1/chat/completions")
    assert asyncio.run(ai.extract_tasks("Local call under cloud cap")) == [{"title": "Local still works"}]
    assert len(http_calls) == 2

    # 5. Next UTC month resets cap automatically
    monkeypatch.delenv("LOCAL_LLM_URL")
    current_month["ym"] = "2027-01"
    assert asyncio.run(ai.extract_tasks("Fresh month call")) == [{"title": "Paid task"}]
    assert len(http_calls) == 3
    assert len(fake_client.sent_messages) == 2
    assert "2027-01" in fake_client.sent_messages[1][1]


def test_spend_cap_alert_failure_never_crashes_or_blocks_storage(story_env, monkeypatch):
    ai = story_env["ai"]
    tg = story_env["tg"]

    monkeypatch.setenv("AI_MONTHLY_SPEND_CAP_USD", "0.0")
    fake_client = FakeHealthClient(connected=True, authorized=True)
    fake_client.send_error = RuntimeError("Telegram unavailable")
    monkeypatch.setattr(tg, "client", fake_client)

    group = FakeChat("Ops Team")
    msg = FakeMessage(601, GROUP_ID, "Please save even when alert fails", group, _ago(hours=1))
    assert asyncio.run(tg.ingest_message(msg)) is True

    s = story_env["db"].SessionLocal()
    try:
        stored = s.query(story_env["database"].TelegramMessage).filter_by(telegram_id=601).first()
        assert stored is not None
        assert stored.ai_processed_at is None
    finally:
        s.close()


# --- Alembic migration 0006 & INV-1 AST verification ---

def test_alembic_migration_0006_creates_ai_monthly_spend_idempotently(tmp_path, monkeypatch):
    db_file = tmp_path / "mig_0006.db"
    monkeypatch.setenv("DB_URL", f"sqlite:///{db_file.as_posix()}")

    import shared.db_utils as db_utils
    import database

    importlib.reload(db_utils)
    importlib.reload(database)

    database.run_migrations()
    # Second run must be idempotent
    database.run_migrations()

    inspector = sa.inspect(db_utils.engine)
    assert "ai_monthly_spend" in inspector.get_table_names()
    cols = {c["name"] for c in inspector.get_columns("ai_monthly_spend")}
    assert {
        "year_month",
        "input_tokens",
        "output_tokens",
        "estimated_cost_usd",
        "cap_alert_sent_at",
        "updated_at",
    }.issubset(cols)


def test_inv1_ast_still_has_single_telethon_send_call_targeting_me():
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


# --- Review regression tests ---

@pytest.mark.parametrize("bad_val", ["nan", "NaN", "inf", "-inf", "Infinity"])
def test_non_finite_spend_env_values_fall_back_to_defaults(story_env, monkeypatch, caplog, bad_val):
    ai = story_env["ai"]
    monkeypatch.setenv("AI_MONTHLY_SPEND_CAP_USD", bad_val)
    monkeypatch.setenv("GEMINI_INPUT_COST_PER_1M_USD", bad_val)
    monkeypatch.setenv("GEMINI_OUTPUT_COST_PER_1M_USD", bad_val)

    with caplog.at_level(logging.WARNING):
        cfg = ai.get_ai_config()

    assert cfg["monthly_spend_cap_usd"] == ai.DEFAULT_MONTHLY_SPEND_CAP_USD
    assert cfg["gemini_input_cost_per_1m_usd"] == ai.DEFAULT_GEMINI_INPUT_COST_PER_1M_USD
    assert cfg["gemini_output_cost_per_1m_usd"] == ai.DEFAULT_GEMINI_OUTPUT_COST_PER_1M_USD
    assert any("Ignoring invalid AI_MONTHLY_SPEND_CAP_USD" in r.getMessage() for r in caplog.records)


def test_concurrent_spend_cap_alerts_send_only_once(story_env, monkeypatch):
    ai = story_env["ai"]
    tg = story_env["tg"]

    sent_calls = []

    async def slow_alert(message: str) -> bool:
        await asyncio.sleep(0.02)
        sent_calls.append(message)
        return True

    monkeypatch.setattr(tg, "send_saved_messages_alert", slow_alert)

    async def run_concurrent():
        return await asyncio.gather(
            ai._notify_spend_cap_reached("2026-12", 10.5, 10.0),
            ai._notify_spend_cap_reached("2026-12", 10.5, 10.0),
            ai._notify_spend_cap_reached("2026-12", 10.5, 10.0),
        )

    results = asyncio.run(run_concurrent())
    assert results.count(True) == 1
    assert len(sent_calls) == 1


def test_recovery_skips_pending_sessions_and_backfill_waits_for_recovery(story_env, monkeypatch):
    tg = story_env["tg"]
    database = story_env["database"]
    db_utils = story_env["db"]

    base = datetime.datetime(2026, 12, 6, 10, 0, 0)
    s = db_utils.SessionLocal()
    m_pending = database.TelegramMessage(telegram_id=701, chat_id=GROUP_ID, chat_title="Ops", sender="Nam", content="Buffered live message for pending session", created_at=base)
    m_stranded = database.TelegramMessage(telegram_id=702, chat_id=GROUP_ID, chat_title="Ops", sender="Lan", content="Stranded message needing recovery", created_at=base + datetime.timedelta(minutes=1))
    s.add_all([m_pending, m_stranded])
    s.commit()
    pending_id, stranded_id = m_pending.id, m_stranded.id
    s.close()

    tg._pending_sessions[GROUP_ID] = {"msg_ids": [pending_id], "first_at": 0.0, "timer": None}

    events_order = []
    recovered_ids = []

    async def fake_session_extract(messages, existing_tasks=None, chat_title=""):
        events_order.append("recovery_start")
        await asyncio.sleep(0.02)
        recovered_ids.extend(m["id"] for m in messages)
        events_order.append("recovery_end")
        return {"create": [], "update": []}

    async def fake_backfill():
        events_order.append("backfill_start")
        return 0

    monkeypatch.setattr(tg, "extract_tasks_from_session", fake_session_extract)
    monkeypatch.setattr(tg, "backfill_recent_messages", fake_backfill)
    monkeypatch.setenv("TELEGRAM_BACKFILL_DAYS", "1")
    monkeypatch.setattr(tg, "client", FakeHealthClient(connected=True, authorized=True))

    async def run_connected():
        tg._on_connected()
        assert tg._recovery_task is not None
        assert tg._backfill_task is not None
        await tg._backfill_task
        await tg.stop_telegram_listener()

    asyncio.run(run_connected())

    assert recovered_ids == [stranded_id]
    assert pending_id not in recovered_ids
    assert events_order == ["recovery_start", "recovery_end", "backfill_start"]

