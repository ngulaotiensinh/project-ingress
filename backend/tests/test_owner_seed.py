"""Owner seeding on startup (E04-REQ-08)."""
import logging

from fastapi.testclient import TestClient

import main
from conftest import OWNER_EMAIL, auth_headers, make_token, user_rows
from services.auth_service import seed_owner


def start_app():
    """Runs the app's startup and shutdown once (listener stubbed in conftest)."""
    with TestClient(main.app) as client:
        return client.get("/api/auth/me", headers=auth_headers(make_token()))


def test_first_start_seeds_owner_as_admin_and_second_start_changes_nothing(empty_users):
    first = start_app()
    assert user_rows() == [(OWNER_EMAIL, "ADMIN")]
    assert first.status_code == 200
    assert first.json()["user"]["role"] == "ADMIN"

    start_app()
    assert user_rows() == [(OWNER_EMAIL, "ADMIN")]


def test_existing_rows_are_left_alone(empty_users, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "someone-else@example.com")
    seed_owner()
    assert user_rows() == [("someone-else@example.com", "ADMIN")]

    monkeypatch.setenv("OWNER_EMAIL", OWNER_EMAIL)
    seed_owner()
    assert user_rows() == [("someone-else@example.com", "ADMIN")]


def test_owner_email_is_stored_trimmed_and_lowercase(empty_users, monkeypatch):
    monkeypatch.setenv("OWNER_EMAIL", "  Owner@Example.COM ")
    seed_owner()
    assert user_rows() == [(OWNER_EMAIL, "ADMIN")]


def test_unset_owner_email_warns_and_seeds_nothing(empty_users, monkeypatch, caplog):
    monkeypatch.delenv("OWNER_EMAIL")
    caplog.set_level(logging.WARNING, logger="services.auth_service")

    start_app()

    assert user_rows() == []
    assert any(
        r.levelno == logging.WARNING and "OWNER_EMAIL" in r.getMessage() for r in caplog.records
    )
