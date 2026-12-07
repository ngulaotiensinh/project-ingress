"""Task extraction with Gemini, against a faked API (no network)."""
import asyncio
import datetime
import json
import logging
import sys
from pathlib import Path

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import ai_service  # noqa: E402

KEY = "test-gemini-key-123"


def _gemini_reply(data, status=200):
    body = {"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]}
    return httpx.Response(status, json=body)


@pytest.fixture
def gemini(monkeypatch):
    """Queue of responses for AsyncClient.post; records each request."""
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("LOCAL_LLM_URL", raising=False)
    monkeypatch.setattr(ai_service, "RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(ai_service, "_get_monthly_spend_status", lambda ym=None: (0.0, False))
    monkeypatch.setattr(ai_service, "_record_ai_spend", lambda in_t, out_t, cost, ym=None: (0.0, False))
    state = {"responses": [], "requests": []}

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        state["requests"].append({"url": url, "headers": headers, "json": json})
        reply = state["responses"].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return state


def _extract(text="Nam, gửi báo cáo tháng 11 trước thứ Sáu"):
    return asyncio.run(ai_service.extract_tasks(text))


def test_extracts_tasks_from_the_json_reply(gemini):
    gemini["responses"].append(_gemini_reply({"tasks": [
        {"title": "Gửi báo cáo tháng 11", "assignee": "Nam", "due_date": "2026-12-11"},
    ]}))
    tasks = _extract()
    assert tasks == [{"title": "Gửi báo cáo tháng 11", "assignee": "Nam", "due_date": "2026-12-11"}]


def test_request_shape_key_in_header_and_default_model(gemini):
    gemini["responses"].append(_gemini_reply({"tasks": []}))
    _extract("hello")
    req = gemini["requests"][0]
    assert req["url"].endswith(f"/models/{ai_service.DEFAULT_GEMINI_MODEL}:generateContent")
    assert KEY not in req["url"]
    assert req["headers"]["x-goog-api-key"] == KEY
    body = req["json"]
    assert body["contents"][0]["parts"][0]["text"] == "hello"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseSchema"]["required"] == ["tasks"]
    system = body["systemInstruction"]["parts"][0]["text"]
    assert "LEGITIMATE TASKS" in system
    assert datetime.date.today().isoformat() in system


def test_model_can_be_overridden(gemini, monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-flash-lite-latest")
    gemini["responses"].append(_gemini_reply({"tasks": []}))
    _extract()
    assert "/models/gemini-flash-lite-latest:generateContent" in gemini["requests"][0]["url"]


def test_a_bare_list_reply_is_accepted_and_untitled_items_dropped(gemini):
    gemini["responses"].append(_gemini_reply([{"title": "Review PR"}, {"title": "  "}, "junk", {"description": "x"}]))
    assert _extract() == [{"title": "Review PR"}]


def test_no_key_skips_the_call(gemini, monkeypatch, caplog):
    monkeypatch.delenv("GEMINI_API_KEY")
    with caplog.at_level(logging.WARNING):
        assert _extract() == []
    assert gemini["requests"] == []
    assert any("GEMINI_API_KEY is not configured" in r.getMessage() for r in caplog.records)


def test_empty_message_skips_the_call(gemini):
    assert _extract("   ") == []
    assert gemini["requests"] == []


def test_overloaded_model_is_retried_once(gemini):
    gemini["responses"] += [httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}}),
                            _gemini_reply({"tasks": [{"title": "Fix login"}]})]
    assert _extract() == [{"title": "Fix login"}]
    assert len(gemini["requests"]) == 2


def test_persistent_failure_returns_nothing_and_logs_without_the_key(gemini, caplog):
    gemini["responses"] += [httpx.Response(503, text="busy"), httpx.Response(503, text="still busy")]
    with caplog.at_level(logging.WARNING):
        assert _extract() == []
    assert len(gemini["requests"]) == 2
    assert any(r.levelno == logging.ERROR and "HTTP 503" in r.getMessage() for r in caplog.records)
    assert not any(KEY in r.getMessage() for r in caplog.records)


def test_client_errors_are_not_retried(gemini):
    gemini["responses"].append(httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT"}}))
    assert _extract() == []
    assert len(gemini["requests"]) == 1


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}),
        httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
        httpx.ConnectError("network down"),
    ],
    ids=["bad_json", "blocked", "network_error"],
)
def test_bad_replies_return_nothing(gemini, reply):
    gemini["responses"].append(reply)
    assert _extract() == []
