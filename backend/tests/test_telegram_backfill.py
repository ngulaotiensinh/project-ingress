"""History backfill and the shared ingest path, against a fake Telegram client."""
import asyncio
import datetime
import importlib
import logging

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from telethon.tl.types import Channel, Chat, User

from test_e04_auth_and_hosting import isolated_app  # noqa: F401

NOW = datetime.datetime.now(datetime.timezone.utc)
GROUP_ID = -1001234567890  # a supergroup id: past int4 on purpose
OTHER_ID = -1009876543210


def _ago(days=0, hours=0):
    return NOW - datetime.timedelta(days=days, hours=hours)


class FakeChat:
    def __init__(self, title, username=None, is_group=True, megagroup=False, broadcast=False, bot=False):
        self.title = title
        self.username = username
        self.is_group = is_group
        self.megagroup = megagroup
        self.broadcast = broadcast
        self.bot = bot


class FakeSender:
    def __init__(self, first_name):
        self.first_name = first_name


class FakeMessage:
    def __init__(self, msg_id, chat_id, text, chat, date, reply_to=None, action=None, sender="Lan"):
        self.id = msg_id
        self.chat_id = chat_id
        self.message = text
        self.date = date
        self.action = action
        self.is_reply = reply_to is not None
        self._reply_to = reply_to
        self._chat = chat
        self._sender = FakeSender(sender)

    # Real calls may hit the network: yield to the loop like they would.
    async def get_chat(self):
        await asyncio.sleep(0)
        return self._chat

    async def get_sender(self):
        await asyncio.sleep(0)
        return self._sender

    async def get_reply_message(self):
        return self._reply_to


class FakeDialog:
    def __init__(self, chat_id, chat, date):
        self.id = chat_id
        self.entity = chat
        self.date = date


class FakeClient:
    def __init__(self, dialogs, history):
        self.dialogs = dialogs
        self.history = history  # chat_id -> messages, any order
        self.history_calls = []
        self.history_call_details = []
        self.handlers = []

    async def iter_dialogs(self):
        for dialog in self.dialogs:
            yield dialog

    async def iter_messages(self, entity, offset_date=None, reverse=False, min_id=0):
        chat_id = next(d.id for d in self.dialogs if d.entity is entity)
        self.history_calls.append((chat_id, offset_date, reverse))
        self.history_call_details.append(
            {"chat_id": chat_id, "offset_date": offset_date, "reverse": reverse, "min_id": min_id}
        )
        msgs = [
            m
            for m in self.history.get(chat_id, [])
            if (offset_date is None or m.date >= offset_date) and (not min_id or m.id > min_id)
        ]
        for m in sorted(msgs, key=lambda m: (m.date, m.id), reverse=not reverse):
            yield m

    def add_event_handler(self, handler, event):
        self.handlers.append(handler)


@pytest.fixture
def tg(isolated_app, monkeypatch):  # noqa: F811
    """telegram_service bound to the isolated DB, with Gemini faked and no pauses."""
    monkeypatch.delenv("TELEGRAM_BACKFILL_DAYS", raising=False)
    monkeypatch.delenv("TARGET_GROUPS", raising=False)
    import services.telegram_service as telegram_service

    importlib.reload(telegram_service)
    monkeypatch.setattr(telegram_service, "BACKFILL_PAUSE_SECONDS", 0)
    extracted = []

    async def fake_extract(text):
        extracted.append(text)
        await asyncio.sleep(0)
        return [{"title": f"Task: {text}"}] if "please" in text else []

    monkeypatch.setattr(telegram_service, "extract_tasks", fake_extract)
    _, database, db_utils, _ = isolated_app
    yield {"svc": telegram_service, "extracted": extracted, "database": database, "db": db_utils}
    importlib.reload(telegram_service)


def _rows(env, model):
    s = env["db"].SessionLocal()
    try:
        return s.query(model).order_by(model.id).all()
    finally:
        s.close()


def _scenario():
    group = FakeChat("Team", username="teamchat")
    other = FakeChat("Other")
    old_chat = FakeChat("Quiet")
    first = FakeMessage(1, GROUP_ID, "Nam please send the report", group, _ago(days=3))
    history = {
        GROUP_ID: [
            FakeMessage(0, GROUP_ID, "too old, please ignore", group, _ago(days=10)),
            FakeMessage(3, GROUP_ID, "done, sent it", group, _ago(days=1), reply_to=first),
            first,
            FakeMessage(2, GROUP_ID, "", group, _ago(days=2), action="pin"),
            FakeMessage(4, GROUP_ID, "Lan please review PR 12", group, _ago(hours=5)),
        ],
        OTHER_ID: [FakeMessage(5, OTHER_ID, "please water the plants", other, _ago(days=1))],
        -100555: [FakeMessage(6, -100555, "please, from long ago", old_chat, _ago(days=20))],
    }
    dialogs = [
        FakeDialog(GROUP_ID, group, _ago(hours=5)),
        FakeDialog(OTHER_ID, other, _ago(days=1)),
        FakeDialog(-100555, old_chat, _ago(days=20)),
    ]
    return FakeClient(dialogs, history)


def test_backfill_reads_seven_days_oldest_first(tg, monkeypatch):
    svc = tg["svc"]
    fake = _scenario()
    monkeypatch.setattr(svc, "client", fake)

    assert asyncio.run(svc.backfill_recent_messages()) == 4

    msgs = _rows(tg, tg["database"].TelegramMessage)
    assert [(m.telegram_id, m.chat_id) for m in msgs] == [(1, GROUP_ID), (3, GROUP_ID), (4, GROUP_ID), (5, OTHER_ID)]
    # The quiet chat is skipped without reading its history; each read starts 7 days back.
    assert [c[0] for c in fake.history_calls] == [GROUP_ID, OTHER_ID]
    for _, since, reverse in fake.history_calls:
        assert reverse is True
        assert abs((NOW - since) - datetime.timedelta(days=7)) < datetime.timedelta(minutes=1)
    # The reply became a comment on message 1 and was not sent to extraction.
    comments = _rows(tg, tg["database"].TaskComment)
    assert [(c.message_id, c.content) for c in comments] == [(msgs[0].id, "done, sent it")]
    assert "done, sent it" not in tg["extracted"]
    titles = [t.title for t in _rows(tg, tg["database"].Task)]
    assert titles == ["Task: Nam please send the report", "Task: Lan please review PR 12", "Task: please water the plants"]


def test_a_second_backfill_adds_nothing_and_calls_no_extraction(tg, monkeypatch):
    svc = tg["svc"]
    monkeypatch.setattr(svc, "client", _scenario())
    asyncio.run(svc.backfill_recent_messages())
    calls = len(tg["extracted"])

    assert asyncio.run(svc.backfill_recent_messages()) == 0
    assert len(tg["extracted"]) == calls
    assert len(_rows(tg, tg["database"].Task)) == 3


def test_live_message_already_backfilled_is_skipped(tg, monkeypatch):
    svc = tg["svc"]
    fake = _scenario()
    monkeypatch.setattr(svc, "client", fake)
    asyncio.run(svc.backfill_recent_messages())
    calls = len(tg["extracted"])

    class Event:
        message = fake.history[GROUP_ID][-1]

    asyncio.run(svc.handle_new_message(Event()))
    assert len(tg["extracted"]) == calls
    assert len(_rows(tg, tg["database"].Task)) == 3


def test_same_message_from_two_paths_at_once_is_ingested_once(tg):
    svc = tg["svc"]
    msg = FakeMessage(7, GROUP_ID, "please deploy", FakeChat("Team"), _ago(hours=1))

    async def both():
        return await asyncio.gather(svc.ingest_message(msg), svc.ingest_message(msg))

    assert sorted(asyncio.run(both())) == [False, True]
    assert tg["extracted"] == ["please deploy"]
    assert len(_rows(tg, tg["database"].Task)) == 1


def test_target_groups_limit_the_backfill(tg, monkeypatch):
    svc = tg["svc"]
    fake = _scenario()
    monkeypatch.setattr(svc, "client", fake)
    monkeypatch.setattr(svc, "TARGET_GROUPS", ["teamchat"])

    asyncio.run(svc.backfill_recent_messages())
    assert [c[0] for c in fake.history_calls] == [GROUP_ID]
    assert {m.chat_id for m in _rows(tg, tg["database"].TelegramMessage)} == {GROUP_ID}


def test_empty_target_groups_warns_that_every_chat_is_read(tg, monkeypatch, caplog):
    svc = tg["svc"]
    monkeypatch.setattr(svc, "client", _scenario())
    with caplog.at_level(logging.WARNING):
        asyncio.run(svc.backfill_recent_messages())
    assert any("TARGET_GROUPS is empty" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("raw, expected", [("", 7), ("3", 3), ("0", 0), ("-2", 0), ("week", 7)])
def test_backfill_days_setting(tg, monkeypatch, raw, expected):
    monkeypatch.setenv("TELEGRAM_BACKFILL_DAYS", raw)
    assert tg["svc"]._backfill_days() == expected


def test_backfill_days_zero_reads_nothing(tg, monkeypatch):
    svc = tg["svc"]
    fake = _scenario()
    monkeypatch.setattr(svc, "client", fake)
    monkeypatch.setenv("TELEGRAM_BACKFILL_DAYS", "0")
    assert asyncio.run(svc.backfill_recent_messages()) == 0
    assert fake.history_calls == []


def test_connecting_starts_one_backfill_and_registers_the_handler(tg, monkeypatch):
    svc = tg["svc"]
    fake = _scenario()
    monkeypatch.setattr(svc, "client", fake)

    async def connect_twice():
        svc._on_connected()
        first = svc._backfill_task
        svc._on_connected()  # e.g. a code login after a failed start
        assert svc._backfill_task is first
        await first

    asyncio.run(connect_twice())
    assert fake.handlers == [svc.handle_new_message]
    assert len(_rows(tg, tg["database"].TelegramMessage)) == 4


def test_a_failing_backfill_is_logged_not_raised(tg, monkeypatch, caplog):
    svc = tg["svc"]

    class Broken(FakeClient):
        async def iter_dialogs(self):
            raise ConnectionError("telegram down")
            yield  # pragma: no cover

    monkeypatch.setattr(svc, "client", Broken([], {}))
    with caplog.at_level(logging.ERROR):
        asyncio.run(svc._run_backfill())
    assert any("Telegram backfill failed" in r.getMessage() for r in caplog.records)


def _telethon_entities():
    """Real Telethon TL entities for group, supergroup, DM, bot, and broadcast channel."""
    group = Chat(id=1001, title="Small Group", photo=None, participants_count=3, date=NOW, version=1)
    supergroup = Channel(id=1002, title="Super Group", photo=None, date=NOW, broadcast=False, megagroup=True)
    dm = User(id=2001, first_name="Alice", bot=False)
    bot_user = User(id=2002, first_name="AlertBot", bot=True)
    broadcast = Channel(id=3001, title="Announcements", photo=None, date=NOW, broadcast=True, megagroup=False)
    return group, supergroup, dm, bot_user, broadcast


def test_is_group_chat_accepts_only_groups_and_supergroups(tg):
    svc = tg["svc"]
    group, supergroup, dm, bot_user, broadcast = _telethon_entities()

    assert svc._is_group_chat(group) is True
    assert svc._is_group_chat(supergroup) is True
    assert svc._is_group_chat(dm) is False
    assert svc._is_group_chat(bot_user) is False
    assert svc._is_group_chat(broadcast) is False
    assert svc._is_group_chat(None) is False
    assert svc._is_group_chat(object()) is False

    # Duck-typed test doubles
    assert svc._is_group_chat(FakeChat("Group")) is True
    assert svc._is_group_chat(FakeChat("Super", megagroup=True)) is True
    assert svc._is_group_chat(FakeChat("DM", is_group=False)) is False
    assert svc._is_group_chat(FakeChat("Bot", bot=True)) is False
    assert svc._is_group_chat(FakeChat("Channel", broadcast=True, megagroup=False)) is False


def test_groups_only_enforced_in_live_buffered_and_backfill_when_target_groups_empty(tg, monkeypatch):
    svc = tg["svc"]
    group, supergroup, dm, bot_user, broadcast = _telethon_entities()

    # Backfill path with all 5 entity types + None
    history = {
        -1001: [FakeMessage(10, -1001, "please handle group task", group, _ago(hours=2))],
        -1001002: [FakeMessage(11, -1001002, "please handle supergroup task", supergroup, _ago(hours=1))],
        2001: [FakeMessage(12, 2001, "please ignore dm", dm, _ago(hours=1))],
        2002: [FakeMessage(13, 2002, "please ignore bot", bot_user, _ago(hours=1))],
        -1003001: [FakeMessage(14, -1003001, "please ignore broadcast", broadcast, _ago(hours=1))],
        9999: [FakeMessage(15, 9999, "please ignore unknown", None, _ago(hours=1))],
    }
    dialogs = [
        FakeDialog(-1001, group, _ago(hours=2)),
        FakeDialog(-1001002, supergroup, _ago(hours=1)),
        FakeDialog(2001, dm, _ago(hours=1)),
        FakeDialog(2002, bot_user, _ago(hours=1)),
        FakeDialog(-1003001, broadcast, _ago(hours=1)),
        FakeDialog(9999, None, _ago(hours=1)),
    ]
    fake = FakeClient(dialogs, history)
    monkeypatch.setattr(svc, "client", fake)

    assert asyncio.run(svc.backfill_recent_messages()) == 2
    assert [c[0] for c in fake.history_calls] == [-1001, -1001002]
    assert {(m.chat_id, m.telegram_id) for m in _rows(tg, tg["database"].TelegramMessage)} == {
        (-1001, 10),
        (-1001002, 11),
    }

    # Direct ingest_message and live ingest_message_buffered reject DM, bot, broadcast, and None
    for idx, entity in enumerate([dm, bot_user, broadcast, None], start=20):
        msg = FakeMessage(idx, 5000 + idx, "please ignore non-group", entity, _ago(hours=1))
        assert asyncio.run(svc.ingest_message(msg)) is False
        assert asyncio.run(svc.ingest_message_buffered(msg)) is False

    assert len(_rows(tg, tg["database"].TelegramMessage)) == 2


def test_target_groups_filters_live_and_backfill_by_id_or_username(tg, monkeypatch):
    svc = tg["svc"]
    group1 = FakeChat("Team", username="teamchat")
    group2 = FakeChat("Other", username="otherchat")
    monkeypatch.setattr(svc, "TARGET_GROUPS", [GROUP_ID])

    m1 = FakeMessage(50, GROUP_ID, "please do team work", group1, _ago(hours=1))
    m2 = FakeMessage(51, OTHER_ID, "please ignore other group", group2, _ago(hours=1))

    assert asyncio.run(svc.ingest_message(m1)) is True
    assert asyncio.run(svc.ingest_message(m2)) is False
    assert [(m.chat_id, m.telegram_id) for m in _rows(tg, tg["database"].TelegramMessage)] == [(GROUP_ID, 50)]


def test_migration_0005_deduplicates_and_enforces_unique_constraint(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    import os

    db_file = tmp_path / "mig0005.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DB_URL", db_url)

    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(backend_dir, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    cfg.attributes["skip_logging_config"] = True

    # Upgrade to 0004 (before unique constraint) and insert duplicate messages + child FKs
    command.upgrade(cfg, "0004_message_ai_processed_at")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO messages (id, telegram_id, chat_id, chat_title, content, sender) "
                "VALUES (10, 42, -1001234567890, 'Team', 'first copy', 'Lan'), "
                "       (11, 42, -1001234567890, 'Team', 'dup copy', 'Lan'), "
                "       (12, 43, -1001234567890, 'Team', 'unique msg', 'Lan')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO tasks (id, title, description, status, message_id) "
                "VALUES (1, 'Dup task', 'desc', 'PENDING', 11)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO comments (id, task_id, message_id, content) "
                "VALUES (1, 1, 11, 'reply on dup')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO attachments (id, message_id, file_name, stored_path) "
                "VALUES (1, 11, 'spec.pdf', '-1001234567890/42_spec.pdf')"
            )
        )

    # Upgrade to head (0005)
    command.upgrade(cfg, "head")

    inspector = sa.inspect(engine)
    uq_names = {uc["name"] for uc in inspector.get_unique_constraints("messages")}
    assert "uq_messages_chat_id_telegram_id" in uq_names

    with engine.connect() as conn:
        msg_ids = [r[0] for r in conn.execute(sa.text("SELECT id FROM messages ORDER BY id")).fetchall()]
        assert msg_ids == [10, 12]
        assert conn.execute(sa.text("SELECT message_id FROM tasks WHERE id = 1")).scalar() == 10
        assert conn.execute(sa.text("SELECT message_id FROM comments WHERE id = 1")).scalar() == 10
        assert conn.execute(sa.text("SELECT message_id FROM attachments WHERE id = 1")).scalar() == 10

    # Raw DB duplicate insert must raise IntegrityError
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO messages (telegram_id, chat_id, chat_title, content, sender) "
                    "VALUES (42, -1001234567890, 'Team', 'another dup', 'Lan')"
                )
            )

    # Downgrade and re-upgrade cleanly
    command.downgrade(cfg, "0004_message_ai_processed_at")
    command.upgrade(cfg, "head")
    engine.dispose()


def test_integrity_error_in_save_message_rolls_back_and_skips_cleanly(tg, monkeypatch, caplog):
    svc = tg["svc"]
    group = FakeChat("Team")

    first = svc.save_message_to_db(77, GROUP_ID, "please ship", "Lan", "Team", sent_at=_ago(hours=1))
    assert first is not None

    # Direct duplicate insert hits DB IntegrityError, rolls back cleanly, returns None
    with caplog.at_level(logging.INFO):
        dup = svc.save_message_to_db(77, GROUP_ID, "please ship", "Lan", "Team", sent_at=_ago(hours=1))
    assert dup is None
    assert any("Skipping duplicate Telegram message 77" in r.getMessage() for r in caplog.records)

    # Simulate race where get_message_by_telegram_id misses and save_message_to_db hits IntegrityError
    monkeypatch.setattr(svc, "get_message_by_telegram_id", lambda tid, cid: None)
    msg = FakeMessage(77, GROUP_ID, "please ship", group, _ago(hours=1))
    assert asyncio.run(svc.ingest_message(msg)) is False
    assert asyncio.run(svc.ingest_message_buffered(msg)) is False
    assert tg["extracted"] == []
    assert _rows(tg, tg["database"].Task) == []
    assert _rows(tg, tg["database"].TaskComment) == []
    assert svc._pending_sessions == {}


def test_checkpoint_backfill_uses_min_id_and_ignores_old_dialog_date(tg, monkeypatch):
    svc = tg["svc"]
    group = FakeChat("Checkpointed Team")
    fresh = FakeChat("Fresh Team")

    # Seed stored message telegram_id=100 in GROUP_ID
    svc.save_message_to_db(100, GROUP_ID, "old stored msg", "Lan", "Checkpointed Team", sent_at=_ago(days=30))
    assert svc.get_chat_checkpoint(GROUP_ID) == 100
    assert svc.get_chat_checkpoint(OTHER_ID) is None

    # GROUP_ID has dialog.date older than TELEGRAM_BACKFILL_DAYS (7 days), but newer messages 101 and 102 exist
    m101 = FakeMessage(101, GROUP_ID, "please prepare Q4 deck", group, _ago(days=12))
    m102 = FakeMessage(102, GROUP_ID, "done, deck ready", group, _ago(days=11), reply_to=m101)
    m99 = FakeMessage(99, GROUP_ID, "please ignore older than checkpoint", group, _ago(days=35))
    m_fresh = FakeMessage(1, OTHER_ID, "please onboard new hire", fresh, _ago(days=2))

    fake = FakeClient(
        dialogs=[
            FakeDialog(GROUP_ID, group, _ago(days=11)),  # older than 7-day window!
            FakeDialog(OTHER_ID, fresh, _ago(days=2)),
        ],
        history={
            GROUP_ID: [m102, m99, m101],  # intentionally out of order
            OTHER_ID: [m_fresh],
        },
    )
    monkeypatch.setattr(svc, "client", fake)

    assert asyncio.run(svc.backfill_recent_messages()) == 3

    # GROUP_ID used min_id=100, reverse=True; OTHER_ID fell back to offset_date=since, reverse=True
    assert len(fake.history_call_details) == 2
    cp_call, win_call = fake.history_call_details
    assert cp_call["chat_id"] == GROUP_ID
    assert cp_call["min_id"] == 100
    assert cp_call["offset_date"] is None
    assert cp_call["reverse"] is True
    assert win_call["chat_id"] == OTHER_ID
    assert win_call["min_id"] == 0
    assert win_call["offset_date"] is not None
    assert win_call["reverse"] is True

    # 101 was stored before 102 (oldest-first), so reply 102 attached as a comment to 101
    group_msgs = [m for m in _rows(tg, tg["database"].TelegramMessage) if m.chat_id == GROUP_ID]
    assert [m.telegram_id for m in group_msgs] == [100, 101, 102]
    comments = _rows(tg, tg["database"].TaskComment)
    assert [(c.message_id, c.content) for c in comments] == [(group_msgs[1].id, "done, deck ready")]


def test_reconnect_starts_new_backfill_and_ingests_missed_messages(tg, monkeypatch):
    svc = tg["svc"]
    group = FakeChat("Team")
    m1 = FakeMessage(10, GROUP_ID, "please check server", group, _ago(hours=3))
    fake = FakeClient([FakeDialog(GROUP_ID, group, _ago(hours=3))], {GROUP_ID: [m1]})
    monkeypatch.setattr(svc, "client", fake)

    async def run_reconnect_flow():
        # First connect
        svc._on_connected()
        first_task = svc._backfill_task
        # Overlapping connect while running reuses active task
        svc._on_connected()
        assert svc._backfill_task is first_task
        await first_task
        assert first_task.done()

        # Outage: new message arrives while disconnected
        m2 = FakeMessage(11, GROUP_ID, "please restart worker", group, _ago(hours=1))
        fake.history[GROUP_ID].append(m2)
        fake.dialogs[0].date = _ago(hours=1)

        # Reconnect in same process starts a fresh backfill task
        svc._on_connected()
        second_task = svc._backfill_task
        assert second_task is not first_task
        await second_task

    asyncio.run(run_reconnect_flow())

    assert fake.handlers == [svc.handle_new_message]
    msgs = _rows(tg, tg["database"].TelegramMessage)
    assert [(m.chat_id, m.telegram_id) for m in msgs] == [(GROUP_ID, 10), (GROUP_ID, 11)]
    # Second backfill used checkpoint min_id=10
    assert fake.history_call_details[1]["min_id"] == 10
