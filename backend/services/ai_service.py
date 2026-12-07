"""Task extraction from chat messages with Local LLM + Google Gemini (REST API over httpx)."""
import asyncio
import datetime
import json
import logging
import math
import os
import re
import weakref
from typing import Any, Dict, List, Literal, Optional, Tuple

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

load_dotenv()

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_LOCAL_LLM_MODEL = "gemma-4"
DEFAULT_MONTHLY_SPEND_CAP_USD = 10.0
DEFAULT_GEMINI_INPUT_COST_PER_1M_USD = 0.10
DEFAULT_GEMINI_OUTPUT_COST_PER_1M_USD = 0.40
REQUEST_TIMEOUT_SECONDS = 30.0
# Gemini answers 429/5xx when a model is briefly overloaded; one retry is enough
# for a listener that handles messages one at a time.
RETRY_STATUSES = {429, 500, 503}
RETRY_DELAY_SECONDS = 2.0

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Tracks the outcome of the most recent extract_tasks() call ("ok", "cap_reached",
# "error", "unconfigured") so callers like ingest_message() know whether to stamp
# ai_processed_at or leave it NULL for later recovery.
_last_extract_status: Optional[str] = None
_spend_alert_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _get_spend_alert_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _spend_alert_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _spend_alert_locks[loop] = lock
    return lock


def _parse_non_negative_float(raw: Optional[str], default: float, var_name: str) -> float:
    text = (raw or "").strip()
    if not text:
        return default
    try:
        val = float(text)
        if not math.isfinite(val) or val < 0:
            logging.warning("Ignoring invalid %s=%r; using default %.4f.", var_name, raw, default)
            return default
        return val
    except ValueError:
        logging.warning("Ignoring invalid %s=%r; using default %.4f.", var_name, raw, default)
        return default


def get_ai_config() -> Dict[str, Any]:
    """Read all LLM model, endpoint, and spend-cap settings from environment config."""
    return {
        "gemini_api_key": os.getenv("GEMINI_API_KEY", "").strip(),
        "gemini_model": os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL,
        "local_llm_url": os.getenv("LOCAL_LLM_URL", "").strip(),
        "local_llm_model": os.getenv("LOCAL_LLM_MODEL", "").strip() or DEFAULT_LOCAL_LLM_MODEL,
        "local_llm_api_key": os.getenv("LOCAL_LLM_API_KEY", "").strip(),
        "monthly_spend_cap_usd": _parse_non_negative_float(
            os.getenv("AI_MONTHLY_SPEND_CAP_USD"),
            DEFAULT_MONTHLY_SPEND_CAP_USD,
            "AI_MONTHLY_SPEND_CAP_USD",
        ),
        "gemini_input_cost_per_1m_usd": _parse_non_negative_float(
            os.getenv("GEMINI_INPUT_COST_PER_1M_USD"),
            DEFAULT_GEMINI_INPUT_COST_PER_1M_USD,
            "GEMINI_INPUT_COST_PER_1M_USD",
        ),
        "gemini_output_cost_per_1m_usd": _parse_non_negative_float(
            os.getenv("GEMINI_OUTPUT_COST_PER_1M_USD"),
            DEFAULT_GEMINI_OUTPUT_COST_PER_1M_USD,
            "GEMINI_OUTPUT_COST_PER_1M_USD",
        ),
    }


def _normalize_assignee(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        parts = [str(x).strip() for x in value if x is not None and str(x).strip()]
        return ", ".join(parts) if parts else None
    if isinstance(value, str):
        return value.strip() or None
    raise ValueError("assignee must be a string, list of strings, or null")


def _normalize_due_date(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("due_date must be a YYYY-MM-DD string or null")
    val = value.strip()
    if val.lower() in ("", "null", "none"):
        return None
    if not _ISO_DATE_RE.match(val):
        raise ValueError(f"due_date must match YYYY-MM-DD: {value!r}")
    try:
        datetime.date.fromisoformat(val)
    except ValueError as exc:
        raise ValueError(f"invalid calendar due_date: {value!r}") from exc
    return val


def _validate_strict_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field_name} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            return int(stripped)
    raise ValueError(f"{field_name} must be an integer")


def _validate_optional_str(value: Any, field_name: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string or null")
    return value.strip() or None


class ExtractedTask(BaseModel):
    """Pydantic v2 contract for one single-message extracted task (AD-5 / E02-REQ-01)."""

    model_config = ConfigDict(extra="ignore")

    title: str
    description: Optional[str] = None
    assignee: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a non-empty string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("description", mode="before")
    @classmethod
    def _validate_description(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("description must be a string or null")
        return value.strip()

    @field_validator("assignee", mode="before")
    @classmethod
    def _validate_assignee(cls, value: Any) -> Optional[str]:
        return _normalize_assignee(value)

    @field_validator("due_date", mode="before")
    @classmethod
    def _validate_due_date(cls, value: Any) -> Optional[str]:
        return _normalize_due_date(value)


class SessionCreateAction(BaseModel):
    """Pydantic v2 contract for one Method C 'create' action (E02-REQ-01)."""

    model_config = ConfigDict(extra="ignore")

    source_message_id: int
    title: str
    description: str = ""
    assignee: Optional[str] = None
    due_date: Optional[str] = None

    @field_validator("source_message_id", mode="before")
    @classmethod
    def _validate_source_message_id(cls, value: Any) -> int:
        return _validate_strict_int(value, "source_message_id")

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a non-empty string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("description", mode="before")
    @classmethod
    def _validate_description(cls, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("description must be a string")
        return value.strip()

    @field_validator("assignee", mode="before")
    @classmethod
    def _validate_assignee(cls, value: Any) -> Optional[str]:
        return _normalize_assignee(value)

    @field_validator("due_date", mode="before")
    @classmethod
    def _validate_due_date(cls, value: Any) -> Optional[str]:
        return _normalize_due_date(value)


class SessionUpdateAction(BaseModel):
    """Pydantic v2 contract for one Method C 'update' action (E02-REQ-01)."""

    model_config = ConfigDict(extra="ignore")

    task_id: int
    title: Optional[str] = None
    append_description: Optional[str] = None
    assignee: Optional[str] = None
    due_date: Optional[str] = None
    comment: Optional[str] = None

    @field_validator("task_id", mode="before")
    @classmethod
    def _validate_task_id(cls, value: Any) -> int:
        return _validate_strict_int(value, "task_id")

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> Optional[str]:
        return _validate_optional_str(value, "title")

    @field_validator("append_description", mode="before")
    @classmethod
    def _validate_append_description(cls, value: Any) -> Optional[str]:
        return _validate_optional_str(value, "append_description")

    @field_validator("assignee", mode="before")
    @classmethod
    def _validate_assignee(cls, value: Any) -> Optional[str]:
        return _normalize_assignee(value)

    @field_validator("due_date", mode="before")
    @classmethod
    def _validate_due_date(cls, value: Any) -> Optional[str]:
        return _normalize_due_date(value)

    @field_validator("comment", mode="before")
    @classmethod
    def _validate_comment(cls, value: Any) -> Optional[str]:
        return _validate_optional_str(value, "comment")


class ProgressInferenceResult(BaseModel):
    """Pydantic v2 contract for reply progress inference (AD-5 / E02-REQ-09, E02-REQ-10)."""

    model_config = ConfigDict(extra="ignore")

    progress: Literal["done", "not_done", "no_change"]

    @field_validator("progress", mode="before")
    @classmethod
    def _normalize_progress(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("progress must be a string")
        return value.strip().lower().replace("-", "_").replace(" ", "_")


# --- UTC Monthly Cloud AI Spend Tracking & Cap Enforcement (E02-REQ-06..08, INV-1) ---

def _current_utc_year_month(now: Optional[datetime.datetime] = None) -> str:
    dt = now or datetime.datetime.now(datetime.timezone.utc)
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc)
    return dt.strftime("%Y-%m")


def _estimate_gemini_cost(
    payload: Dict[str, Any],
    prompt_text: str,
    response_text: str,
) -> Tuple[int, int, float]:
    """Compute (input_tokens, output_tokens, cost_usd) from Gemini usageMetadata or char fallback."""
    usage = payload.get("usageMetadata") if isinstance(payload, dict) else None
    usage = usage if isinstance(usage, dict) else {}

    raw_in = usage.get("promptTokenCount")
    if isinstance(raw_in, int) and not isinstance(raw_in, bool) and raw_in >= 0:
        input_tokens = raw_in
    else:
        input_tokens = max(1, len(prompt_text) // 4) if prompt_text else 0

    raw_out = usage.get("candidatesTokenCount")
    if isinstance(raw_out, int) and not isinstance(raw_out, bool) and raw_out >= 0:
        output_tokens = raw_out
    else:
        output_tokens = max(1, len(response_text) // 4) if response_text else 0

    cfg = get_ai_config()
    cost_usd = (
        (input_tokens / 1_000_000.0) * cfg["gemini_input_cost_per_1m_usd"]
        + (output_tokens / 1_000_000.0) * cfg["gemini_output_cost_per_1m_usd"]
    )
    return input_tokens, output_tokens, cost_usd


def _get_monthly_spend_status(year_month: Optional[str] = None) -> Tuple[float, bool]:
    """Return (estimated_cost_usd, cap_alert_sent) for the given UTC YYYY-MM."""
    ym = year_month or _current_utc_year_month()
    try:
        import database
        from shared import db_utils

        db = db_utils.SessionLocal()
        try:
            row = (
                db.query(database.AIMonthlySpend)
                .filter(database.AIMonthlySpend.year_month == ym)
                .first()
            )
            if row is None:
                return 0.0, False
            return float(row.estimated_cost_usd or 0.0), row.cap_alert_sent_at is not None
        finally:
            db.close()
    except Exception as exc:
        logging.warning("Could not read ai_monthly_spend for %s: %s", ym, exc)
        return 0.0, False


def _record_ai_spend(
    input_tokens: int,
    output_tokens: int,
    cost_usd: float,
    year_month: Optional[str] = None,
) -> Tuple[float, bool]:
    """Accumulate tokens & USD cost into ai_monthly_spend for the UTC month.

    Returns (updated_total_cost_usd, cap_alert_sent). Never raises.
    """
    ym = year_month or _current_utc_year_month()
    try:
        import database
        from shared import db_utils

        db = db_utils.SessionLocal()
        try:
            row = (
                db.query(database.AIMonthlySpend)
                .filter(database.AIMonthlySpend.year_month == ym)
                .first()
            )
            now = datetime.datetime.utcnow()
            if row is None:
                row = database.AIMonthlySpend(
                    year_month=ym,
                    input_tokens=max(0, int(input_tokens)),
                    output_tokens=max(0, int(output_tokens)),
                    estimated_cost_usd=max(0.0, float(cost_usd)),
                    cap_alert_sent_at=None,
                    updated_at=now,
                )
                db.add(row)
            else:
                row.input_tokens = int(row.input_tokens or 0) + max(0, int(input_tokens))
                row.output_tokens = int(row.output_tokens or 0) + max(0, int(output_tokens))
                row.estimated_cost_usd = float(row.estimated_cost_usd or 0.0) + max(0.0, float(cost_usd))
                row.updated_at = now
            db.commit()
            return float(row.estimated_cost_usd), row.cap_alert_sent_at is not None
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:
        logging.warning("Could not record ai_monthly_spend for %s: %s", ym, exc)
        return float(cost_usd), False


def _mark_spend_cap_alert_sent(year_month: str) -> None:
    try:
        import database
        from shared import db_utils

        db = db_utils.SessionLocal()
        try:
            row = (
                db.query(database.AIMonthlySpend)
                .filter(database.AIMonthlySpend.year_month == year_month)
                .first()
            )
            now = datetime.datetime.utcnow()
            if row is None:
                row = database.AIMonthlySpend(
                    year_month=year_month,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=0.0,
                    cap_alert_sent_at=now,
                    updated_at=now,
                )
                db.add(row)
            else:
                row.cap_alert_sent_at = now
                row.updated_at = now
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:
        logging.warning("Could not stamp cap_alert_sent_at for %s: %s", year_month, exc)


async def _notify_spend_cap_reached(year_month: str, spend_usd: float, cap_usd: float) -> bool:
    """Alert owner's Saved Messages once per UTC month via send_saved_messages_alert (INV-1)."""
    async with _get_spend_alert_lock():
        _, already_sent = _get_monthly_spend_status(year_month)
        if already_sent:
            return False

        alert_text = (
            f"[Ingress Alert] Monthly cloud AI spend cap reached for {year_month}: "
            f"${spend_usd:.4f} / ${cap_usd:.2f}. Paid Gemini calls are paused until next UTC month; "
            "raw messages will continue to be stored."
        )
        try:
            from services.telegram_service import send_saved_messages_alert

            sent = await send_saved_messages_alert(alert_text)
            if sent:
                _mark_spend_cap_alert_sent(year_month)
            return bool(sent)
        except Exception as exc:
            logging.error("Failed to send monthly AI spend cap alert: %s", exc)
            return False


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


def _parse_json_tasks(content: str) -> List[Dict[str, Any]]:
    cleaned = _strip_code_fences(content)
    if not cleaned:
        return []
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logging.warning("Skipping unparseable task extraction JSON: %s", exc)
        return []

    tasks = data.get("tasks", []) if isinstance(data, dict) else data
    if not isinstance(tasks, list):
        logging.warning("Skipping task extraction output: expected 'tasks' list, got %s", type(tasks).__name__)
        return []

    cleaned_tasks: List[Dict[str, Any]] = []
    for idx, raw in enumerate(tasks):
        if not isinstance(raw, dict):
            logging.warning("Skipping non-object task item at index %d: %r", idx, raw)
            continue
        try:
            validated = ExtractedTask.model_validate(raw)
        except ValidationError as exc:
            logging.warning("Skipping malformed extracted task at index %d: %s", idx, exc)
            continue
        cleaned_tasks.append(validated.model_dump(exclude_unset=True))
    return cleaned_tasks


def _extract_gemini_text(payload: Dict[str, Any]) -> Tuple[bool, str]:
    """Return (has_candidates, combined_text) from a Gemini generateContent response."""
    candidates = payload.get("candidates") or []
    if not candidates:
        logging.warning(f"Gemini returned no candidates: {payload.get('promptFeedback')}")
        return False, ""
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return True, "".join(part.get("text", "") for part in parts).strip()


def _parse_tasks(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    has_candidates, content = _extract_gemini_text(payload)
    if not has_candidates or not content:
        return []
    return _parse_json_tasks(content)


async def _extract_with_local_llm(
    url: str,
    text: str,
    context_messages: Optional[List[Dict[str, Any]]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Call an OpenAI-compatible local LLM (e.g. Gemma 4 on localhost:8080).

    Returns a list of tasks on success (recording $0 spend), or None if
    unreachable/failed so the caller can fall back to Gemini.
    """
    cfg = get_ai_config()
    model = cfg["local_llm_model"]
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
    api_key = cfg["local_llm_api_key"]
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
        _record_ai_spend(0, 0, 0.0)
        return _parse_json_tasks(content)
    except Exception as e:
        logging.warning(f"Local LLM ({model}) unavailable ({e}); falling back to Gemini.")
        return None


async def extract_tasks(
    text: str,
    context_messages: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    global _last_extract_status
    if not text or not text.strip():
        _last_extract_status = "ok"
        return []

    cfg = get_ai_config()
    local_url = cfg["local_llm_url"]
    if local_url:
        local_result = await _extract_with_local_llm(local_url, text, context_messages)
        if local_result is not None:
            _last_extract_status = "ok"
            return local_result

    api_key = cfg["gemini_api_key"]
    if not api_key:
        logging.warning("GEMINI_API_KEY is not configured; skipping task extraction.")
        _last_extract_status = "unconfigured"
        return []

    ym = _current_utc_year_month()
    cap_usd = cfg["monthly_spend_cap_usd"]
    current_spend, alert_sent = _get_monthly_spend_status(ym)
    if current_spend >= cap_usd:
        logging.warning(
            "Monthly cloud AI spend cap reached for %s ($%.4f / $%.2f); skipping Gemini task extraction.",
            ym,
            current_spend,
            cap_usd,
        )
        if not alert_sent:
            await _notify_spend_cap_reached(ym, current_spend, cap_usd)
        _last_extract_status = "cap_reached"
        return []

    model = cfg["gemini_model"]
    url = GEMINI_API_URL.format(model=model)
    # The key goes in a header, never in the URL, so it stays out of logs.
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    request_body = _build_request(text, context_messages)
    prompt_text = (
        request_body["systemInstruction"]["parts"][0]["text"]
        + "\n"
        + request_body["contents"][0]["parts"][0]["text"]
    )

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            for attempt in (1, 2):
                resp = await client.post(url, headers=headers, json=request_body)
                if resp.status_code in RETRY_STATUSES and attempt == 1:
                    logging.warning(f"Gemini {model} answered {resp.status_code}; retrying once.")
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                break
        if resp.status_code != 200:
            logging.error(f"Gemini {model} task extraction failed: HTTP {resp.status_code} {resp.text[:300]}")
            _last_extract_status = "error"
            return []
        payload = resp.json()
        has_candidates, response_text = _extract_gemini_text(payload)
        in_tok, out_tok, cost_usd = _estimate_gemini_cost(payload, prompt_text, response_text)
        new_total, alert_sent = _record_ai_spend(in_tok, out_tok, cost_usd, ym)
        if new_total >= cap_usd and not alert_sent:
            await _notify_spend_cap_reached(ym, new_total, cap_usd)
        _last_extract_status = "ok"
        if not has_candidates or not response_text:
            return []
        return _parse_json_tasks(response_text)
    except Exception as e:
        logging.error(f"Error extracting tasks with Gemini: {e}")
        _last_extract_status = "error"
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


def _parse_session_actions(
    content: str,
    valid_msg_ids: List[int],
    valid_task_ids: set,
) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    cleaned = _strip_code_fences(content)
    if not cleaned:
        return {"create": [], "update": []}
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logging.warning("Unparseable JSON in session extraction output: %s", exc)
        return None
    if not isinstance(data, dict):
        logging.warning("Invalid session extraction root type %s; expected JSON object.", type(data).__name__)
        return None

    valid_msg_set = set(valid_msg_ids)

    raw_creates = data.get("create")
    if raw_creates is None:
        raw_creates = []
    elif not isinstance(raw_creates, list):
        logging.warning("Ignoring non-list 'create' field in session output: %r", raw_creates)
        raw_creates = []

    creates: List[Dict[str, Any]] = []
    for idx, raw in enumerate(raw_creates):
        if not isinstance(raw, dict):
            logging.warning("Skipping non-object session create action at index %d: %r", idx, raw)
            continue
        try:
            validated = SessionCreateAction.model_validate(raw)
        except ValidationError as exc:
            logging.warning("Skipping malformed session create action at index %d: %s", idx, exc)
            continue
        if validated.source_message_id not in valid_msg_set:
            logging.warning(
                "Skipping session create action at index %d: source_message_id=%s not in session messages %s",
                idx,
                validated.source_message_id,
                valid_msg_ids,
            )
            continue
        creates.append(validated.model_dump())

    raw_updates = data.get("update")
    if raw_updates is None:
        raw_updates = []
    elif not isinstance(raw_updates, list):
        logging.warning("Ignoring non-list 'update' field in session output: %r", raw_updates)
        raw_updates = []

    updates: List[Dict[str, Any]] = []
    for idx, raw in enumerate(raw_updates):
        if not isinstance(raw, dict):
            logging.warning("Skipping non-object session update action at index %d: %r", idx, raw)
            continue
        try:
            validated = SessionUpdateAction.model_validate(raw)
        except ValidationError as exc:
            logging.warning("Skipping malformed session update action at index %d: %s", idx, exc)
            continue
        if validated.task_id not in valid_task_ids:
            logging.warning(
                "Skipping session update action at index %d: task_id=%s not in valid open tasks",
                idx,
                validated.task_id,
            )
            continue
        upd = validated.model_dump()
        if any(upd[k] for k in ("title", "append_description", "assignee", "due_date", "comment")):
            updates.append(upd)

    return {"create": creates, "update": updates}


async def extract_tasks_from_session(
    messages: List[Dict[str, Any]],
    existing_tasks: Optional[List[Dict[str, Any]]] = None,
    chat_title: str = "",
) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """Analyze a conversation session and return {'create': [...], 'update': [...]}.

    Returns None on complete LLM failure, unparseable output, or spend-cap skip so
    the caller leaves messages unprocessed (ai_processed_at IS NULL).
    """
    if not messages:
        return {"create": [], "update": []}

    existing_tasks = existing_tasks or []
    valid_msg_ids = [int(m["id"]) for m in messages]
    valid_task_ids = {int(t["id"]) for t in existing_tasks}
    today = datetime.date.today().isoformat()
    sys_prompt = f"{SESSION_SYSTEM_PROMPT}\nToday's date is {today}; resolve relative dates against it."
    user_prompt = _format_session_prompt(messages, existing_tasks, chat_title)

    cfg = get_ai_config()

    # 1. Try local OpenAI-compatible LLM (Gemma 4) first when configured ($0 spend, unaffected by cloud cap)
    local_url = cfg["local_llm_url"]
    if local_url:
        model = cfg["local_llm_model"]
        headers = {"Content-Type": "application/json"}
        local_key = cfg["local_llm_api_key"]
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
                choices = resp.json().get("choices") or []
                if choices:
                    content = (choices[0].get("message") or {}).get("content") or ""
                    _record_ai_spend(0, 0, 0.0)
                    return _parse_session_actions(content, valid_msg_ids, valid_task_ids)
            logging.warning(f"Local LLM ({model}) session call returned HTTP {resp.status_code}; falling back to Gemini.")
        except Exception as e:
            logging.warning(f"Local LLM ({model}) session call failed ({e}); falling back to Gemini.")

    # 2. Fallback to Google Gemini (subject to monthly spend cap)
    api_key = cfg["gemini_api_key"]
    if not api_key:
        logging.warning("Neither LOCAL_LLM_URL nor GEMINI_API_KEY succeeded; skipping session extraction.")
        return None

    ym = _current_utc_year_month()
    cap_usd = cfg["monthly_spend_cap_usd"]
    current_spend, alert_sent = _get_monthly_spend_status(ym)
    if current_spend >= cap_usd:
        logging.warning(
            "Monthly cloud AI spend cap reached for %s ($%.4f / $%.2f); skipping Gemini session extraction.",
            ym,
            current_spend,
            cap_usd,
        )
        if not alert_sent:
            await _notify_spend_cap_reached(ym, current_spend, cap_usd)
        return None

    model = cfg["gemini_model"]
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
    prompt_text = f"{sys_prompt}\n{user_prompt}"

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
        resp_payload = resp.json()
        has_candidates, response_text = _extract_gemini_text(resp_payload)
        in_tok, out_tok, cost_usd = _estimate_gemini_cost(resp_payload, prompt_text, response_text)
        new_total, alert_sent = _record_ai_spend(in_tok, out_tok, cost_usd, ym)
        if new_total >= cap_usd and not alert_sent:
            await _notify_spend_cap_reached(ym, new_total, cap_usd)
        if not has_candidates:
            return {"create": [], "update": []}
        return _parse_session_actions(response_text, valid_msg_ids, valid_task_ids)
    except Exception as e:
        logging.error(f"Error extracting session tasks with Gemini: {e}")
        return None


# --- Reply Progress Inference (E02-REQ-09, E02-REQ-10, AD-4, AD-5) ---

PROGRESS_SYSTEM_PROMPT = """
You are a Vietnamese/English project manager assistant. A team member replied to a Telegram message that produced one or more tasks.
Classify whether the reply indicates a clear change in task completion status.

Return JSON with exactly one field: {"progress": "done" | "not_done" | "no_change"}

RULES:
- "done": The reply clearly states the task is completed, finished, fixed, delivered, or resolved
  (e.g., "xong rồi", "em làm xong rồi ạ", "đã hoàn thành", "done", "fixed", "đã gửi bản mới rồi anh").
- "not_done": The reply clearly states the task is NOT done, reopened, still broken, rejected, or needs rework
  (e.g., "chưa xong", "vẫn lỗi anh ơi", "chưa được", "reopen", "làm lại giúp em", "chưa gửi được").
- "no_change": The reply is an acknowledgement ("ok anh", "dạ vâng", "để em làm"), a question, a clarification,
  a partial note without clear completion/reopen intent, an FYI, or unrelated chatter.
When uncertain or ambiguous, ALWAYS return {"progress": "no_change"}.
"""

PROGRESS_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "progress": {
            "type": "STRING",
            "enum": ["done", "not_done", "no_change"],
        }
    },
    "required": ["progress"],
}


def _format_progress_prompt(
    reply_text: str,
    tasks: List[Dict[str, Any]],
    source_message_text: str = "",
) -> str:
    parts = []
    if source_message_text and source_message_text.strip():
        parts.append(f"ORIGINAL MESSAGE:\n{source_message_text.strip()}\n")
    parts.append("LINKED TASKS:")
    for t in tasks:
        title = t.get("title") or "Untitled"
        status = t.get("status") or "PENDING"
        desc = (t.get("description") or "").replace("\n", " ")[:180]
        parts.append(f"- [{status}] {title}" + (f" ({desc})" if desc else ""))
    parts.append(f"\nREPLY MESSAGE:\n{reply_text.strip()}")
    return "\n".join(parts)


def _parse_progress_result(content: str) -> str:
    """Validate LLM progress output via Pydantic v2; log and return 'no_change' on malformed data."""
    cleaned = _strip_code_fences(content or "")
    if not cleaned:
        logging.warning("Skipping empty progress inference output; defaulting to no_change.")
        return "no_change"
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logging.warning("Skipping unparseable progress inference JSON: %s", exc)
        return "no_change"
    if not isinstance(data, dict):
        logging.warning(
            "Skipping malformed progress inference output: expected JSON object, got %s",
            type(data).__name__,
        )
        return "no_change"
    try:
        validated = ProgressInferenceResult.model_validate(data)
    except ValidationError as exc:
        logging.warning("Skipping malformed progress inference result: %s", exc)
        return "no_change"
    return validated.progress


async def infer_task_progress(
    reply_text: str,
    tasks: List[Dict[str, Any]],
    source_message_text: str = "",
) -> str:
    """Infer task progress ('done' | 'not_done' | 'no_change') from a Telegram reply.

    Reuses get_ai_config(), Local LLM $0 path, and Gemini UTC monthly spend-cap enforcement.
    Never raises; returns 'no_change' on unconfigured provider, spend-cap skip, error, or malformed output.
    """
    if not reply_text or not reply_text.strip() or not tasks:
        return "no_change"

    user_prompt = _format_progress_prompt(reply_text, tasks, source_message_text)
    cfg = get_ai_config()

    # 1. Try local OpenAI-compatible LLM first when configured ($0 spend, unaffected by cloud cap)
    local_url = cfg["local_llm_url"]
    if local_url:
        model = cfg["local_llm_model"]
        headers = {"Content-Type": "application/json"}
        local_key = cfg["local_llm_api_key"]
        if local_key:
            headers["Authorization"] = f"Bearer {local_key}"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": PROGRESS_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
                resp = await client.post(local_url, headers=headers, json=payload)
            if resp.status_code == 200:
                choices = resp.json().get("choices") or []
                if choices:
                    content = (choices[0].get("message") or {}).get("content") or ""
                    _record_ai_spend(0, 0, 0.0)
                    return _parse_progress_result(content)
            logging.warning(
                "Local LLM (%s) progress call returned HTTP %s; falling back to Gemini.",
                model,
                resp.status_code,
            )
        except Exception as exc:
            logging.warning(
                "Local LLM (%s) progress call failed (%s); falling back to Gemini.",
                model,
                exc,
            )

    # 2. Fallback to Google Gemini (subject to UTC monthly spend cap)
    api_key = cfg["gemini_api_key"]
    if not api_key:
        logging.warning("GEMINI_API_KEY is not configured; skipping reply progress inference.")
        return "no_change"

    ym = _current_utc_year_month()
    cap_usd = cfg["monthly_spend_cap_usd"]
    current_spend, alert_sent = _get_monthly_spend_status(ym)
    if current_spend >= cap_usd:
        logging.warning(
            "Monthly cloud AI spend cap reached for %s ($%.4f / $%.2f); skipping Gemini progress inference.",
            ym,
            current_spend,
            cap_usd,
        )
        if not alert_sent:
            await _notify_spend_cap_reached(ym, current_spend, cap_usd)
        return "no_change"

    model = cfg["gemini_model"]
    url = GEMINI_API_URL.format(model=model)
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    body = {
        "systemInstruction": {"parts": [{"text": PROGRESS_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": PROGRESS_RESPONSE_SCHEMA,
            "temperature": 0,
        },
    }
    prompt_text = f"{PROGRESS_SYSTEM_PROMPT}\n{user_prompt}"

    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            for attempt in (1, 2):
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in RETRY_STATUSES and attempt == 1:
                    logging.warning("Gemini %s progress call answered %s; retrying once.", model, resp.status_code)
                    await asyncio.sleep(RETRY_DELAY_SECONDS)
                    continue
                break
        if resp.status_code != 200:
            logging.error(
                "Gemini %s progress inference failed: HTTP %s %s",
                model,
                resp.status_code,
                resp.text[:300],
            )
            return "no_change"
        resp_payload = resp.json()
        has_candidates, response_text = _extract_gemini_text(resp_payload)
        in_tok, out_tok, cost_usd = _estimate_gemini_cost(resp_payload, prompt_text, response_text)
        new_total, alert_sent = _record_ai_spend(in_tok, out_tok, cost_usd, ym)
        if new_total >= cap_usd and not alert_sent:
            await _notify_spend_cap_reached(ym, new_total, cap_usd)
        if not has_candidates or not response_text:
            return "no_change"
        return _parse_progress_result(response_text)
    except Exception as exc:
        logging.error("Error inferring task progress with Gemini: %s", exc)
        return "no_change"
