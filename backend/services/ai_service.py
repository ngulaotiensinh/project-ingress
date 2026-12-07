"""Task extraction from chat messages with Google Gemini (REST API over httpx)."""
import asyncio
import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_LOCAL_LLM_MODEL = "gemma-4"
REQUEST_TIMEOUT_SECONDS = 30.0
# Gemini answers 429/5xx when a model is briefly overloaded; one retry is enough
# for a listener that handles messages one at a time.
RETRY_STATUSES = {429, 500, 503}
RETRY_DELAY_SECONDS = 2.0

SYSTEM_PROMPT = """
You are an intelligent Vietnamese/English project manager assistant. Your PRIMARY GOAL is to filter out noise and extract ONLY LEGITIMATE TASKS from Telegram group chat messages.

1. CRITERIA FOR A VALID TASK (must satisfy ALL):
- Explicit request, assignment, or actionable ask for someone/a team to produce a deliverable, review, fix, update, delete, or clarify something.
  Examples in Vietnamese workplace chat:
  * "A @Nmcdanang @LDThang review gpkt luôn nhé" -> VALID TASK
  * "Nhờ COE xem giúp em mục 6..." / "Nhờ các anh chuyên gia xem cách giải..." -> VALID TASK
  * "@qngm1nh update tiến độ lại cho anh nhé" -> VALID TASK
  * "anh cho em thêm tính năng các account tỉnh tự đổi mật khẩu nhé" -> VALID TASK
  * "@minhphuong98_dgs xem note hướng dẫn đổi mật khẩu nhé" -> VALID TASK
  * "Nhờ a @nhngoc91 xoá dữ liệu cũ ở kho giúp e với ạ" -> VALID TASK
  * "@minhphuong98_dgs @mailananh_dgs cố gắng tối đa 12h mai phải gửi 1 phiên bản" -> VALID TASK
- Must be actionable and NOT already completed.

2. STRICT EXCLUSIONS — ALWAYS return {"tasks": []} for:
- Automated monitoring / bot alerts (e.g. "[WARNING]", "[CRITICAL]", "[PHỤC HỒI]", "[TỔNG HỢP CẢNH BÁO]", RAM/Swap/Disk/CPU alerts).
- File-only drops or bare sharing messages without an action request (e.g. "[File: ...]", "Gia Lai gửi danh sách nhân sự phụ trách...", "Anh em tham khảo thêm...").
- Pure acknowledgements, confirmations, or short chatter (e.g. "Dạ vâng ạ", "Ok anh", "Để em làm ạ", "Vâng bên em có sẵn rồi ạ").
- Status updates / FYI announcements with no new work assigned (e.g. "Hôm nay bên em phát hành công văn...", "Đã xong").
- Short progress pings / bare questions with no clear deliverable (e.g. "E ơi check dc chưa?", "Sao rồi anh?").
- In a bulleted list, SKIP items marked as already done/available (e.g. "đã có", "đã xong", "hoàn thành") and ONLY extract items that still require action.

3. CONTEXT-AWARE, SELF-EXPLANATORY OUTPUT RULES:
- Use the provided "Recent conversation context" to resolve vague references ("gpkt", "setup", "file này", "bản này", "mục 6") so the task makes complete sense on its own without reading the chat.
  * BAD title: "Xem setup" or "Review gpkt"
  * GOOD title: "Review GPKT dự án IOC Gia Lai (GLI_IOC_GPKT_v1.0)"
- Write `title` concisely (max ~100 chars) in the same language as the message (usually Vietnamese), starting with an action verb + specific subject/project/document.
- Write `description` clearly with full context: what needs to be done, relevant project/section/file names or URLs mentioned in the message or context, and any constraints/exceptions.
- If a message contains multiple distinct actionable items (bullets/numbered list with different deliverables or assignees), extract EACH actionable item as a SEPARATE task.
- ASSIGNEE: extract @usernames, names, or teams/roles explicitly asked (e.g. "@Nmcdanang, @LDThang", "COE / @buithanhba_coe", "anh Nam"). Use null if unclear.
- DUE_DATE: YYYY-MM-DD resolved against today's date (e.g. "hôm nay"/"sáng nay" -> today, "12h mai"/"ngày mai" -> tomorrow). Use null if no deadline is mentioned.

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


def _format_user_content(text: str, context_messages: Optional[List[Dict[str, Any]]] = None) -> str:
    if not context_messages:
        return text
    ctx_lines = []
    for m in context_messages:
        sender = m.get("sender") or "Unknown"
        content = (m.get("content") or "").strip()
        if content:
            ctx_lines.append(f"- [{sender}]: {content}")
    if not ctx_lines:
        return text
    ctx_block = "\n".join(ctx_lines)
    return (
        "Recent conversation context in this group (oldest first, for understanding references only — "
        "ONLY extract tasks requested in the TARGET MESSAGE below, and make each task's title and "
        "description self-explanatory using this context):\n"
        f"{ctx_block}\n\n"
        f"TARGET MESSAGE:\n{text}"
    )


def _system_prompt_with_date() -> str:
    today = datetime.date.today().isoformat()
    return f"{SYSTEM_PROMPT}\nToday's date is {today}; resolve relative dates against it."


def _build_request(text: str, context_messages: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    return {
        "systemInstruction": {
            "parts": [{"text": _system_prompt_with_date()}]
        },
        "contents": [{"role": "user", "parts": [{"text": _format_user_content(text, context_messages)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }


def _parse_json_tasks(content: str) -> List[Dict[str, Any]]:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    if not cleaned:
        return []
    data = json.loads(cleaned)
    tasks = data.get("tasks", []) if isinstance(data, dict) else data
    if not isinstance(tasks, list):
        return []
    cleaned_tasks = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").strip()
        if not title:
            continue
        item = dict(t)
        item["title"] = title
        assignee = item.get("assignee")
        if isinstance(assignee, list):
            parts = [str(x).strip() for x in assignee if str(x).strip()]
            item["assignee"] = ", ".join(parts) if parts else None
        elif isinstance(assignee, str):
            item["assignee"] = assignee.strip() or None
        due = item.get("due_date")
        if isinstance(due, str) and due.strip().lower() in ("", "null", "none"):
            item["due_date"] = None
        cleaned_tasks.append(item)
    return cleaned_tasks


def _parse_tasks(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    candidates = payload.get("candidates") or []
    if not candidates:
        logging.warning(f"Gemini returned no candidates: {payload.get('promptFeedback')}")
        return []
    parts = (candidates[0].get("content") or {}).get("parts") or []
    content = "".join(part.get("text", "") for part in parts).strip()
    if not content:
        return []
    return _parse_json_tasks(content)


async def _extract_with_local_llm(
    url: str,
    text: str,
    context_messages: Optional[List[Dict[str, Any]]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Call an OpenAI-compatible local LLM (e.g. Gemma 4 on localhost:8080).

    Returns a list of tasks on success, or None if unreachable/failed so the
    caller can fall back to Gemini.
    """
    model = os.getenv("LOCAL_LLM_MODEL", "").strip() or DEFAULT_LOCAL_LLM_MODEL
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _system_prompt_with_date()},
            {"role": "user", "content": _format_user_content(text, context_messages)},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code != 200:
            logging.warning(f"Local LLM ({model}) returned HTTP {resp.status_code}; falling back to Gemini.")
            return None
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            logging.warning("Local LLM returned no choices; falling back to Gemini.")
            return None
        content = (choices[0].get("message") or {}).get("content") or ""
        return _parse_json_tasks(content)
    except Exception as e:
        logging.warning(f"Local LLM ({model}) unavailable ({e}); falling back to Gemini.")
        return None


async def extract_tasks(
    text: str,
    context_messages: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    if not text or not text.strip():
        return []

    local_url = os.getenv("LOCAL_LLM_URL", "").strip()
    if local_url:
        local_result = await _extract_with_local_llm(local_url, text, context_messages)
        if local_result is not None:
            return local_result

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logging.warning("GEMINI_API_KEY is not configured; skipping task extraction.")
        return []

    model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    url = GEMINI_API_URL.format(model=model)
    # The key goes in a header, never in the URL, so it stays out of logs.
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            for attempt in (1, 2):
                resp = await client.post(url, headers=headers, json=_build_request(text, context_messages))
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


SESSION_TIMEOUT_SECONDS = 60.0

SESSION_SYSTEM_PROMPT = """
You are an intelligent Vietnamese/English project manager assistant analyzing a CONVERSATION SESSION (a group of related Telegram messages exchanged within a short window) in ONE chat group.

Your job is to produce a CLEAN, CONSOLIDATED, NON-DUPLICATE set of actions:
1. "create": genuinely NEW actionable tasks requested in this session.
2. "update": clarifications, constraints, exceptions, or added details in this session that belong to an EXISTING PENDING TASK listed below (for example: "trừ tk chánh án nhé", "bật lại tự động đổi mật khẩu lần đầu", deadline changes, or added assignees).

CONSOLIDATION RULES (CRITICAL):
- When one user sends 3-5 consecutive messages OR several team members discuss the same request in this session, MERGE them into ONE clear, self-explanatory task instead of creating multiple fragmented tasks.
- If a message in this session merely clarifies or adds a constraint to an existing PENDING task from the list below, emit an "update" referencing its `task_id` — DO NOT create a duplicate task!
- ONLY extract real, actionable work items (deliverables, reviews, fixes, updates, clarifications requested from someone).
- STRICTLY IGNORE:
  * Automated monitoring / bot alerts ([WARNING], [CRITICAL], [PHỤC HỒI], RAM/CPU/Disk alerts).
  * File-only uploads with no request (only mention filenames in `description` if another message in the session asks someone to review/use that file).
  * Pure acknowledgements ("Dạ vâng ạ", "Ok anh", "Vâng để em làm"), FYI announcements, and short pings ("E ơi check dc chưa?").
  * Items explicitly marked as already done/available ("đã có", "đã xong").

OUTPUT FIELDS:
- Return JSON: {"create": [...], "update": [...]}
- Each item in "create":
  * source_message_id (integer): the `msg_id` of the primary message in the session that requested this task.
  * title (string): concise, self-explanatory Vietnamese/English action title including project/document name.
  * description (string): clear consolidated summary of the full requirement, constraints/exceptions, and any related filenames or URLs from the session.
  * assignee (string or null): comma-separated @usernames, names, or team/role.
  * due_date (string or null): YYYY-MM-DD resolved against today's date, or null.
- Each item in "update":
  * task_id (integer): MUST match an existing PENDING task_id from the list below.
  * title (string or null): optional refined title if needed, else null.
  * append_description (string or null): concise new detail/exception to append to the task description.
  * assignee (string or null): updated assignee if changed/added, else null.
  * due_date (string or null): updated YYYY-MM-DD if changed, else null.
  * comment (string or null): short summary note to record as a comment on the task.
If the session contains no actionable tasks or updates, return {"create": [], "update": []}.
"""

SESSION_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "create": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "source_message_id": {"type": "INTEGER"},
                    "title": {"type": "STRING"},
                    "description": {"type": "STRING"},
                    "assignee": {"type": "STRING", "nullable": True},
                    "due_date": {"type": "STRING", "nullable": True},
                },
                "required": ["source_message_id", "title"],
            },
        },
        "update": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "task_id": {"type": "INTEGER"},
                    "title": {"type": "STRING", "nullable": True},
                    "append_description": {"type": "STRING", "nullable": True},
                    "assignee": {"type": "STRING", "nullable": True},
                    "due_date": {"type": "STRING", "nullable": True},
                    "comment": {"type": "STRING", "nullable": True},
                },
                "required": ["task_id"],
            },
        },
    },
    "required": ["create", "update"],
}


def _normalize_assignee(value: Any) -> Optional[str]:
    if isinstance(value, list):
        parts = [str(x).strip() for x in value if str(x).strip()]
        return ", ".join(parts) if parts else None
    if isinstance(value, str):
        return value.strip() or None
    return None


def _normalize_due_date(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    val = value.strip()
    if val.lower() in ("", "null", "none"):
        return None
    return val


def _format_session_prompt(
    messages: List[Dict[str, Any]],
    existing_tasks: List[Dict[str, Any]],
    chat_title: str = "",
) -> str:
    parts = [f"GROUP: {chat_title or 'Unknown'}"]

    if existing_tasks:
        parts.append("\nEXISTING PENDING TASKS IN THIS GROUP (use 'update' if the session clarifies any of these):")
        for t in existing_tasks:
            desc = (t.get("description") or "").replace("\n", " ")[:180]
            parts.append(
                f"- [task_id={t['id']}] Title: {t.get('title')} | Assignee: {t.get('assignee') or 'None'} "
                f"| Due: {t.get('due_date') or 'None'} | Desc: {desc}"
            )
    else:
        parts.append("\nEXISTING PENDING TASKS IN THIS GROUP: None")

    parts.append("\nCONVERSATION SESSION MESSAGES (chronological):")
    for m in messages:
        time_str = m.get("time_str") or ""
        sender = m.get("sender") or "Unknown"
        content = (m.get("content") or "").strip()
        files = m.get("att_names") or []
        file_suffix = f" [Files: {', '.join(files)}]" if files else ""
        parts.append(f"[msg_id={m['id']} | {time_str} | {sender}]: {content}{file_suffix}")

    return "\n".join(parts)


def _strip_code_fences(content: str) -> str:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _parse_session_actions(
    content: str,
    valid_msg_ids: List[int],
    valid_task_ids: set,
) -> Dict[str, List[Dict[str, Any]]]:
    cleaned = _strip_code_fences(content)
    if not cleaned:
        return {"create": [], "update": []}
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        return {"create": [], "update": []}

    valid_msg_set = set(valid_msg_ids)
    fallback_msg_id = valid_msg_ids[0] if valid_msg_ids else None

    creates: List[Dict[str, Any]] = []
    for raw in data.get("create") or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        if not title:
            continue
        src_id = raw.get("source_message_id")
        try:
            src_id = int(src_id) if src_id is not None else fallback_msg_id
        except (TypeError, ValueError):
            src_id = fallback_msg_id
        if src_id not in valid_msg_set:
            src_id = fallback_msg_id
        creates.append(
            {
                "source_message_id": src_id,
                "title": title,
                "description": str(raw.get("description") or "").strip(),
                "assignee": _normalize_assignee(raw.get("assignee")),
                "due_date": _normalize_due_date(raw.get("due_date")),
            }
        )

    updates: List[Dict[str, Any]] = []
    for raw in data.get("update") or []:
        if not isinstance(raw, dict):
            continue
        try:
            tid = int(raw.get("task_id"))
        except (TypeError, ValueError):
            continue
        if tid not in valid_task_ids:
            continue
        upd = {
            "task_id": tid,
            "title": str(raw.get("title")).strip() if raw.get("title") else None,
            "append_description": str(raw.get("append_description")).strip() if raw.get("append_description") else None,
            "assignee": _normalize_assignee(raw.get("assignee")),
            "due_date": _normalize_due_date(raw.get("due_date")),
            "comment": str(raw.get("comment")).strip() if raw.get("comment") else None,
        }
        if any(upd[k] for k in ("title", "append_description", "assignee", "due_date", "comment")):
            updates.append(upd)

    return {"create": creates, "update": updates}


async def extract_tasks_from_session(
    messages: List[Dict[str, Any]],
    existing_tasks: Optional[List[Dict[str, Any]]] = None,
    chat_title: str = "",
) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """Analyze a conversation session and return {'create': [...], 'update': [...]}.

    Returns None on complete LLM failure so the caller knows not to mark messages
    as processed.
    """
    if not messages:
        return {"create": [], "update": []}

    existing_tasks = existing_tasks or []
    valid_msg_ids = [int(m["id"]) for m in messages]
    valid_task_ids = {int(t["id"]) for t in existing_tasks}
    today = datetime.date.today().isoformat()
    sys_prompt = f"{SESSION_SYSTEM_PROMPT}\nToday's date is {today}; resolve relative dates against it."
    user_prompt = _format_session_prompt(messages, existing_tasks, chat_title)

    # 1. Try local OpenAI-compatible LLM (Gemma 4) first when configured
    local_url = os.getenv("LOCAL_LLM_URL", "").strip()
    if local_url:
        model = os.getenv("LOCAL_LLM_MODEL", "").strip() or DEFAULT_LOCAL_LLM_MODEL
        headers = {"Content-Type": "application/json"}
        local_key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
        if local_key:
            headers["Authorization"] = f"Bearer {local_key}"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        try:
            async with httpx.AsyncClient(timeout=SESSION_TIMEOUT_SECONDS) as client:
                resp = await client.post(local_url, headers=headers, json=payload)
            if resp.status_code == 200:
                choices = (resp.json().get("choices") or [])
                if choices:
                    content = (choices[0].get("message") or {}).get("content") or ""
                    return _parse_session_actions(content, valid_msg_ids, valid_task_ids)
            logging.warning(f"Local LLM ({model}) session call returned HTTP {resp.status_code}; falling back to Gemini.")
        except Exception as e:
            logging.warning(f"Local LLM ({model}) session call failed ({e}); falling back to Gemini.")

    # 2. Fallback to Google Gemini
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logging.warning("Neither LOCAL_LLM_URL nor GEMINI_API_KEY succeeded; skipping session extraction.")
        return None

    model = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL
    url = GEMINI_API_URL.format(model=model)
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    body = {
        "systemInstruction": {"parts": [{"text": sys_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": SESSION_RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }
    try:
        async with httpx.AsyncClient(timeout=SESSION_TIMEOUT_SECONDS) as client:
            for attempt in (1, 2):
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in RETRY_STATUSES and attempt == 1:
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                break
        if resp.status_code != 200:
            logging.error(f"Gemini {model} session extraction failed: HTTP {resp.status_code} {resp.text[:300]}")
            return None
        candidates = resp.json().get("candidates") or []
        if not candidates:
            return {"create": [], "update": []}
        parts = (candidates[0].get("content") or {}).get("parts") or []
        content = "".join(p.get("text", "") for p in parts).strip()
        return _parse_session_actions(content, valid_msg_ids, valid_task_ids)
    except Exception as e:
        logging.error(f"Error extracting session tasks with Gemini: {e}")
        return None
