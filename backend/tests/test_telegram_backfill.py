"""History backfill and the shared ingest path, against a fake Telegram client."""
import asyncio
import datetime
import importlib
import logging

import pytest

from test_e04_auth_and_hosting import isolated_app  # noqa: F401

NOW = datetime.datetime.now(datetime.timezone.utc)
GROUP_ID = -1001234567890  # a supergroup id: past int4 on purpose
OTHER_ID = -1009876543210


def _ago(days=0, hours=0):
    return NOW - datetime.timedelta(days=days, hours=hours)


class FakeChat:
    def __init__(self, title, username=None):
        self.title = title
        self.username = username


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
        self.handlers = []

    async def iter_dialogs(self):
        for dialog in self.dialogs:
            yield dialog

    async def iter_messages(self, entity, offset_date=None, reverse=False):
        chat_id = next(d.id for d in self.dialogs if d.entity is entity)
        self.history_calls.append((chat_id, offset_date, reverse))
        msgs = [m for m in self.history.get(chat_id, []) if offset_date is None or m.date >= offset_date]
        for m in sorted(msgs, key=lambda m: m.date, reverse=not reverse):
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
            FakeMessage(9, GROUP_ID, "too old, please ignore", group, _ago(days=10)),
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
