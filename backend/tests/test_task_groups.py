"""Dashboard data: the group list, the group filter and the message's send time."""
import asyncio
import datetime

from fastapi.testclient import TestClient

from test_e04_auth_and_hosting import _add_user, isolated_app  # noqa: F401
from test_telegram_backfill import GROUP_ID, OTHER_ID, FakeChat, FakeMessage, tg  # noqa: F401

HEADERS = {"X-Dev-User": "owner@divm.stream"}
SENT = datetime.datetime(2026, 11, 30, 8, 15, tzinfo=datetime.timezone.utc)


def _seed(tg_env):  # noqa: F811
    svc = tg_env["svc"]
    team, other = FakeChat("Team"), FakeChat("Other")
    for msg in [
        FakeMessage(1, GROUP_ID, "please send the report", team, SENT),
        FakeMessage(2, GROUP_ID, "please review PR 12", team, SENT + datetime.timedelta(hours=1)),
        FakeMessage(3, OTHER_ID, "please water the plants", other, SENT),
    ]:
        asyncio.run(svc.ingest_message(msg))


def _client(isolated_app, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ENV", "local")
    main_mod, database, db_utils, _ = isolated_app
    _add_user(db_utils, database, "owner@divm.stream", role="ADMIN")
    return TestClient(main_mod.app)


def test_message_keeps_its_telegram_send_time(tg, isolated_app, monkeypatch):  # noqa: F811
    _seed(tg)
    with _client(isolated_app, monkeypatch) as client:
        tasks = client.get("/api/tasks/", headers=HEADERS).json()

    by_title = {t["title"]: t for t in tasks}
    assert by_title["Task: please send the report"]["message_time"] == "2026-11-30T08:15:00"
    assert by_title["Task: please review PR 12"]["message_time"] == "2026-11-30T09:15:00"
    assert by_title["Task: please send the report"]["chat_id"] == GROUP_ID


def test_groups_list_counts_tasks_per_chat(tg, isolated_app, monkeypatch):  # noqa: F811
    _seed(tg)
    with _client(isolated_app, monkeypatch) as client:
        task_id = next(t["id"] for t in client.get("/api/tasks/", headers=HEADERS).json()
                       if t["title"] == "Task: please review PR 12")
        client.put(f"/api/tasks/{task_id}/status", params={"status": "DONE"}, headers=HEADERS)
        groups = client.get("/api/tasks/groups", headers=HEADERS).json()

    assert groups == [
        {"chat_id": OTHER_ID, "chat_title": "Other", "task_count": 1, "pending_count": 1},
        {"chat_id": GROUP_ID, "chat_title": "Team", "task_count": 2, "pending_count": 1},
    ]


def test_tasks_filter_by_group(tg, isolated_app, monkeypatch):  # noqa: F811
    _seed(tg)
    with _client(isolated_app, monkeypatch) as client:
        team = client.get("/api/tasks/", params={"chat_id": GROUP_ID}, headers=HEADERS).json()
        other = client.get("/api/tasks/", params={"chat_id": OTHER_ID}, headers=HEADERS).json()
        everything = client.get("/api/tasks/", headers=HEADERS).json()

    assert sorted(t["title"] for t in team) == ["Task: please review PR 12", "Task: please send the report"]
    assert [t["title"] for t in other] == ["Task: please water the plants"]
    assert len(everything) == 3


def test_db_sessions_are_isolated_per_caller(isolated_app):  # noqa: F811
    _, _, db_utils, _ = isolated_app
    s1 = db_utils.get_db_session()
    s2 = db_utils.get_db_session()
    try:
        assert s1 is not s2
    finally:
        s1.close()
        s2.close()
