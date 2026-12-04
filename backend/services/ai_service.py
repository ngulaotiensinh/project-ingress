"""Task extraction from chat messages with Google Gemini (REST API over httpx)."""
import asyncio
import datetime
import json
import logging
import os
from typing import Any, Dict, List

import httpx
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
REQUEST_TIMEOUT_SECONDS = 30.0
# Gemini answers 429/5xx when a model is briefly overloaded; one retry is enough
# for a listener that handles messages one at a time.
RETRY_STATUSES = {429, 500, 503}
RETRY_DELAY_SECONDS = 2.0

SYSTEM_PROMPT = """
You are an intelligent project manager assistant. Your PRIMARY GOAL is to filter out noise and only extract LEGITIMATE TASKS from chat messages.

CRITERIA FOR A VALID TASK:
1. It must be an explicit REQUEST or ORDER for someone to do something (e.g., "Fix bug A", "Submit report B", "Review C").
2. It must imply COMPLETION or a DELIVERABLE.
3. It must NOT be a simple status update (e.g., "I finished X"), a general question (e.g., "How does this work?"), or meeting notes with no assigned actions.

STRICT FILTERING RULES:
- If the message is just informational ("FYI", "Here is the link"), return {"tasks": []}.
- If the message is a question without assigning work, return {"tasks": []}.
- If the message is a status report ("Today I did X"), return {"tasks": []}.
- ONLY extract if there is a clear "TODO" item.

DATA EXTRACTION RULES:
- If valid list (bullets/numbers), extract EACH item as a SEPARATE task.
- ASSIGNEE: aggressive extraction (Person/Dept/Role). Look for names or "everyone".
- DUE_DATE: YYYY-MM-DD format.

The response schema fixes the output shape: {"tasks": [{title, description, assignee, due_date}]}.
If no strict tasks found, return {"tasks": []}.
"""

# Forces the {"tasks": [...]} shape the listener expects. No "status": the
# listener always stores PENDING, and asking for it made the lite model emit
# broken JSON (a status string that swallowed the rest of the reply).
RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "tasks": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "description": {"type": "STRING"},
                    "assignee": {"type": "STRING", "nullable": True},
                    "due_date": {"type": "STRING", "nullable": True},
                },
                "required": ["title"],
            },
        }
    },
    "required": ["tasks"],
}


def _build_request(text: str) -> Dict[str, Any]:
    today = datetime.date.today().isoformat()
    return {
        "systemInstruction": {
            "parts": [{"text": f"{SYSTEM_PROMPT}\nToday's date is {today}; resolve relative dates against it."}]
        },
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }


def _parse_tasks(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    candidates = payload.get("candidates") or []
    if not candidates:
        logging.warning(f"Gemini returned no candidates: {payload.get('promptFeedback')}")
        return []
    parts = (candidates[0].get("content") or {}).get("parts") or []
    content = "".join(part.get("text", "") for part in parts).strip()
    if not content:
        return []
    data = json.loads(content)
    tasks = data.get("tasks", []) if isinstance(data, dict) else data
    if not isinstance(tasks, list):
        return []
    return [t for t in tasks if isinstance(t, dict) and str(t.get("title") or "").strip()]


async def extract_tasks(text: str) -> List[Dict[str, Any]]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logging.warning("GEMINI_API_KEY is not configured; skipping task extraction.")
        return []
    if not text or not text.strip():
        return []

    model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    url = GEMINI_API_URL.format(model=model)
    # The key goes in a header, never in the URL, so it stays out of logs.
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            for attempt in (1, 2):
                resp = await client.post(url, headers=headers, json=_build_request(text))
                if resp.status_code in RETRY_STATUSES and attempt == 1:
                    logging.warning(f"Gemini {model} answered {resp.status_code}; retrying once.")
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                break
        if resp.status_code != 200:
            logging.error(f"Gemini {model} task extraction failed: HTTP {resp.status_code} {resp.text[:300]}")
            return []
        return _parse_tasks(resp.json())
    except Exception as e:
        logging.error(f"Error extracting tasks with Gemini: {e}")
        return []
