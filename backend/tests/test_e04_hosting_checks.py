"""Hosting checks from the story 1.2 code review (E04-REQ-12, 15, 17, 18, 21).

Builds on the isolated app in test_e04_auth_and_hosting.py.
"""
import importlib
import logging
import posixpath
import re
import socket
import subprocess

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from test_e04_auth_and_hosting import BACKEND_DIR, REPO_ROOT, isolated_app  # noqa: F401


# --- E04-REQ-18: nothing forbidden reaches the image ----------------------------------
#
# Docker is not needed: this applies .dockerignore the way Docker does (moby
# patternmatcher). Patterns are anchored at the context root, "*" stops at "/",
# "**" spans directories, a pattern that matches a parent directory excludes
# everything under it, and the last matching pattern wins ("!" re-includes).


def _dockerignore_rules():
    rules = []
    for raw in (REPO_ROOT / ".dockerignore").read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        pattern = posixpath.normpath(line.lstrip("!").strip()).lstrip("/")
        rules.append((_pattern_regex(pattern), negate))
    return rules


def _pattern_regex(pattern):
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        elif pattern[i] == "[":
            end = pattern.index("]", i)
            out, i = out + pattern[i:end + 1], end + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + "$")


def _excluded(rel_path, rules):
    parts = rel_path.split("/")
    candidates = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    result = False
    for regex, negate in rules:
        if any(regex.match(c) for c in candidates):
            result = not negate
    return result


FORBIDDEN_SAMPLES = [
    ".env",
    "backend/.env",
    "frontend/.env",
    "frontend/.env.production",
    "backend/anon.session",
    "backend/data/anon.session",
    "backend/anon.session-journal",
    "backend/local.settings.json",
    "backend/tasks.db",
    "backend/nested/dir/old.db",
    "tasks.db",
]


@pytest.mark.parametrize("path", FORBIDDEN_SAMPLES)
def test_forbidden_files_never_reach_the_build_context(path):
    assert _excluded(path, _dockerignore_rules()), f"{path} would be copied into the image"


def test_forbidden_files_on_disk_are_excluded():
    rules = _dockerignore_rules()
    forbidden = re.compile(r"(^|/)(\.env(\..+)?|[^/]*\.session(-journal)?|[^/]*\.db|local\.settings\.json)$")
    for root in ("backend", "frontend"):
        for path in (REPO_ROOT / root).rglob("*"):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if "node_modules" in rel or not path.is_file() or rel.endswith(".env.example"):
                continue
            if forbidden.search(rel):
                assert _excluded(rel, rules), f"{rel} is on disk and would be copied into the image"


def test_tracked_sources_still_reach_the_build_context():
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "backend", "frontend"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available")
    rules = _dockerignore_rules()
    needed = [p for p in tracked if p.endswith((".py", ".ini", ".mako", ".txt", ".js", ".jsx", ".json", ".html", ".css"))]
    assert needed
    dropped = [p for p in needed if _excluded(p, rules) and "/tests/" not in p]
    assert not dropped, f"tracked sources missing from the image: {dropped}"


# --- E04-REQ-17: the app brings the schema to head on start, or stops ------------------


@pytest.fixture
def fresh_app(tmp_path, monkeypatch):
    """Production-mode app on an empty SQLite DB: no create_all, so start-up builds it."""
    monkeypatch.setenv("DB_URL", f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DISABLE_TELEGRAM_LISTENER", "true")
    monkeypatch.setenv("OWNER_EMAIL", "owner@divm.stream")
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)

    import shared.db_utils as db_utils
    import database
    import services.auth_service as auth_service
    import routers.auth as auth_router
    import routers.tasks as tasks_router
    import main as main_mod

    for mod in (db_utils, database, auth_service, auth_router, tasks_router, main_mod):
        importlib.reload(mod)
    return main_mod, db_utils


def _alembic_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def test_start_on_empty_db_migrates_to_head_and_seeds_owner(fresh_app):
    main_mod, db_utils = fresh_app
    with TestClient(main_mod.app) as client:
        assert client.get("/api/health").status_code == 200

    with db_utils.engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == _alembic_head()
        owner = conn.execute(text("SELECT email, role FROM users")).fetchall()
    assert [tuple(r) for r in owner] == [("owner@divm.stream", "ADMIN")]


def test_failed_migration_stops_start_with_the_error_logged(fresh_app, monkeypatch, caplog):
    main_mod, _ = fresh_app
    from alembic import command

    def broken_upgrade(*args, **kwargs):
        raise RuntimeError("broken migration")

    monkeypatch.setattr(command, "upgrade", broken_upgrade)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError, match="broken migration"):
            with TestClient(main_mod.app):
                pass
    assert any("Database migration failed" in r.getMessage() for r in caplog.records)


def test_start_without_owner_on_empty_users_warns(fresh_app, monkeypatch, caplog):
    main_mod, _ = fresh_app
    monkeypatch.delenv("OWNER_EMAIL")
    with caplog.at_level(logging.WARNING):
        with TestClient(main_mod.app):
            pass
    assert any("OWNER_EMAIL is unset" in r.getMessage() for r in caplog.records)


def test_migrated_schema_matches_the_models(fresh_app):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    main_mod, db_utils = fresh_app
    import database

    database.run_migrations()
    with db_utils.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), database.Base.metadata)
    assert diff == []


def test_chat_ids_are_bigint_after_migration(fresh_app):
    _, db_utils = fresh_app
    import database

    database.run_migrations()
    insp = inspect(db_utils.engine)
    for table in ("messages", "tasks"):
        col = next(c for c in insp.get_columns(table) if c["name"] == "chat_id")
        assert "BIGINT" in str(col["type"]).upper(), table


# --- E04-REQ-12 / 21: the dashboard is served from the app's own origin ---------------


@pytest.fixture
def dashboard(isolated_app, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ENV", "production")
    main_mod = isolated_app[0]
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>dashboard</html>")
    (static / "assets" / "app.js").write_text("console.log('app')")
    (static / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("do not serve")
    main_mod.mount_dashboard(main_mod.app, str(static))
    return TestClient(main_mod.app)


def test_root_and_deep_links_get_index_html_uncached(dashboard):
    for path in ("/", "/tasks/42"):
        resp = dashboard.get(path)
        assert resp.status_code == 200
        assert resp.text == "<html>dashboard</html>"
        assert resp.headers["cache-control"] == "no-store"


def test_built_files_are_served(dashboard):
    assert dashboard.get("/assets/app.js").text == "console.log('app')"
    assert dashboard.get("/favicon.svg").text == "<svg/>"


def test_unknown_api_path_is_404_not_the_dashboard(dashboard):
    resp = dashboard.get("/api/nope")
    assert resp.status_code in (401, 404)
    assert "dashboard" not in resp.text
    assert dashboard.get("/api").status_code == 404


@pytest.mark.parametrize("path", ["/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/%2e%2e/%2e%2e/secret.txt"])
def test_paths_cannot_escape_the_static_dir(dashboard, path):
    assert "do not serve" not in dashboard.get(path).text


# --- E04-REQ-15: the Telegram session lives on the named volume ------------------------


def test_session_path_comes_from_the_environment(tmp_path, monkeypatch):
    import services.telegram_service as telegram_service

    target = tmp_path / "volume" / "anon"
    monkeypatch.setenv("TELEGRAM_SESSION_PATH", str(target))
    try:
        importlib.reload(telegram_service)
        assert telegram_service.session_path == str(target)
        assert target.parent.is_dir()
    finally:
        monkeypatch.delenv("TELEGRAM_SESSION_PATH")
        importlib.reload(telegram_service)


def test_compose_puts_the_session_on_a_named_volume():
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    assert re.search(r"TELEGRAM_SESSION_PATH:\s*/app/data/anon\b", compose)
    assert re.search(r"-\s*telegram_session:/app/data\b", compose)
    assert re.search(r"^\s{2}telegram_session:\s*$", compose, re.M)


# --- E04-REQ-22: offline no-network guard on Windows and POSIX -------------------------


def test_no_network_guard_allows_socketpair_and_blocks_loopback_connect():
    left, right = socket.socketpair()
    try:
        assert left is not None and right is not None
    finally:
        left.close()
        right.close()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(RuntimeError, match="Network access attempted in tests"):
            sock.connect(("127.0.0.1", 5432))
