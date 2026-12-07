from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError
from telethon.tl.types import Channel, Chat, User
import os
import asyncio
import datetime
import inspect
import logging
import re
from dotenv import load_dotenv
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from services import ai_service
from services.ai_service import extract_tasks, extract_tasks_from_session
from database import Task, TelegramMessage, TaskComment, MessageAttachment
from shared.db_utils import SessionLocal

load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
PHONE = os.getenv("PHONE_NUMBER")

# Persist Telegram session file on configurable path (named Docker volume in production)
session_path = os.getenv("TELEGRAM_SESSION_PATH", "anon").strip() or "anon"
session_dir = os.path.dirname(session_path)
if session_dir:
    os.makedirs(session_dir, exist_ok=True)

client = None

def ensure_client():
    global client
    if client:
        return client
    
    # Initialize client lazy to avoid "no event loop" error at import time
    if API_ID:
        # We don't pass loop explicitly, letting Telethon find the current running loop
        # This function must be called from within an async context or where loop exists
        client = TelegramClient(session_path, int(API_ID), API_HASH)
    else:
        client = TelegramClient(session_path, 0, "missing")
    return client

# Telegram connection state
telegram_state = {
    "status": "DISCONNECTED",  # DISCONNECTED, CODE_REQUIRED, CONNECTED, 2FA_REQUIRED
    "phone_code_hash": None,
    "error": None,
    "last_heartbeat_at": None,
}

DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 120
_heartbeat_task = None
_had_outage = False


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _heartbeat_interval_seconds() -> float:
    raw = os.getenv("TELEGRAM_HEARTBEAT_INTERVAL_SECONDS", "").strip()
    if not raw:
        return float(DEFAULT_HEARTBEAT_INTERVAL_SECONDS)
    try:
        value = float(raw)
        return value if value > 0 else float(DEFAULT_HEARTBEAT_INTERVAL_SECONDS)
    except ValueError:
        logging.warning(f"Ignoring TELEGRAM_HEARTBEAT_INTERVAL_SECONDS={raw!r}: not a positive number.")
        return float(DEFAULT_HEARTBEAT_INTERVAL_SECONDS)


async def send_saved_messages_alert(message: str) -> bool:
    """Sole outbound Telegram send helper (AD-9 / INV-1).

    Hardcoded to Saved Messages ("me") with no caller-supplied recipient.
    """
    if client is None:
        return False
    try:
        if not client.is_connected() or not await client.is_user_authorized():
            return False
        await client.send_message("me", message)
        return True
    except Exception as e:
        logging.error(f"Failed to send Saved Messages alert: {e}")
        return False

# Parse target groups from env
TARGET_GROUPS = []
target_groups_str = os.getenv("TARGET_GROUPS", "")
if target_groups_str:
    # Split by comma and strip whitespace
    items = [item.strip() for item in target_groups_str.split(",") if item.strip()]
    
    # Try to convert to int (IDs), otherwise keep as string (usernames)
    for item in items:
        try:
            TARGET_GROUPS.append(int(item))
        except ValueError:
            TARGET_GROUPS.append(item)

# Backfill: on each connect, read this many days of history from the chats in
# scope, so a fresh install and any downtime shorter than this are covered.
# Messages already in the DB are skipped, so re-runs cost nothing extra.
DEFAULT_BACKFILL_DAYS = 7
# Pause after each newly ingested history message, to stay under the Gemini
# rate limit while a backfill works through many messages.
BACKFILL_PAUSE_SECONDS = 4.0


def _backfill_days() -> int:
    raw = os.getenv("TELEGRAM_BACKFILL_DAYS", "").strip()
    if not raw:
        return DEFAULT_BACKFILL_DAYS
    try:
        return max(0, int(raw))
    except ValueError:
        logging.warning(f"Ignoring TELEGRAM_BACKFILL_DAYS={raw!r}: not a whole number.")
        return DEFAULT_BACKFILL_DAYS


def _is_group_chat(chat) -> bool:
    """Return True only for Telegram groups and supergroups (never DMs, bots, or broadcast channels)."""
    if chat is None:
        return False
    if isinstance(chat, User):
        return False
    if isinstance(chat, Channel):
        return bool(getattr(chat, "megagroup", False))
    if isinstance(chat, Chat):
        return True
    # Duck-typed fallback for test doubles; fail closed on unrecognized entities.
    if getattr(chat, "bot", False):
        return False
    if getattr(chat, "broadcast", False) and not getattr(chat, "megagroup", False):
        return False
    if getattr(chat, "megagroup", False):
        return True
    is_group = getattr(chat, "is_group", None)
    if is_group is not None:
        return bool(is_group)
    return False


def _is_target(chat_id, chat_username) -> bool:
    if not TARGET_GROUPS:
        return True
    return chat_id in TARGET_GROUPS or bool(chat_username and chat_username in TARGET_GROUPS)


def _files_dir() -> str:
    path = os.getenv("FILES_DIR", "/app/files").strip() or "/app/files"
    os.makedirs(path, exist_ok=True)
    return path


def _max_attachment_bytes() -> int:
    raw = os.getenv("MAX_ATTACHMENT_MB", "25").strip()
    try:
        mb = max(1, int(raw))
    except ValueError:
        mb = 25
    return mb * 1024 * 1024


def _safe_filename(raw_name: str, fallback: str) -> str:
    base = os.path.basename((raw_name or "").replace("\\", "/")).strip()
    base = re.sub(r"[^\w.\- ()\[\]]+", "_", base)
    base = base.strip(" .")
    return base[:180] if base else fallback


async def _download_and_save_attachment(message, db_message) -> list:
    """Download Telegram document/photo media to persistent storage and record it."""
    if not db_message:
        return []
    has_media = getattr(message, "document", None) is not None or getattr(message, "photo", None) is not None
    if not has_media:
        return []

    file_obj = getattr(message, "file", None)
    ext = (getattr(file_obj, "ext", None) or "") if file_obj else ""
    if not ext and getattr(message, "photo", None) is not None:
        ext = ".jpg"
    raw_name = getattr(file_obj, "name", None) if file_obj else None
    safe_name = _safe_filename(raw_name, f"file_{message.id}{ext}")
    mime_type = getattr(file_obj, "mime_type", None) if file_obj else None
    file_size = getattr(file_obj, "size", None) if file_obj else None

    if file_size and file_size > _max_attachment_bytes():
        logging.warning(
            f"Skipping attachment '{safe_name}' ({file_size} bytes) on message {message.id}: exceeds size limit."
        )
        return []

    files_root = _files_dir()
    chat_folder = str(message.chat_id)
    rel_dir = chat_folder
    abs_dir = os.path.join(files_root, rel_dir)
    os.makedirs(abs_dir, exist_ok=True)

    disk_name = f"{message.id}_{safe_name}"
    rel_path = f"{rel_dir}/{disk_name}"
    abs_path = os.path.join(abs_dir, disk_name)

    try:
        saved_path = await message.download_media(file=abs_path)
        if not saved_path or not os.path.isfile(saved_path):
            return []
        actual_size = os.path.getsize(saved_path)
        # Telethon may append an extension if abs_path had none
        rel_final = os.path.relpath(saved_path, files_root).replace("\\", "/")
        att = save_attachment_to_db(
            message_id=db_message.id,
            file_name=safe_name,
            mime_type=mime_type,
            file_size=actual_size,
            stored_path=rel_final,
        )
        return [att] if att else []
    except Exception as e:
        logging.error(f"Failed to download attachment for message {message.id}: {e}")
        return []


def save_attachment_to_db(message_id, file_name, mime_type, file_size, stored_path):
    db = SessionLocal()
    try:
        att = MessageAttachment(
            message_id=message_id,
            file_name=file_name,
            mime_type=mime_type,
            file_size=file_size,
            stored_path=stored_path,
        )
        db.add(att)
        db.commit()
        db.refresh(att)
        return att
    except Exception as e:
        logging.error(f"Error saving attachment: {e}")
        return None
    finally:
        db.close()


def get_recent_context_messages(chat_id, before_message_id, limit=5):
    """Fetch up to `limit` preceding messages in the same chat for LLM context."""
    db = SessionLocal()
    try:
        rows = (
            db.query(TelegramMessage)
            .filter(
                TelegramMessage.chat_id == chat_id,
                TelegramMessage.id < before_message_id,
            )
            .order_by(TelegramMessage.created_at.desc(), TelegramMessage.id.desc())
            .limit(limit)
            .all()
        )
        rows.reverse()
        return [{"sender": r.sender, "content": r.content} for r in rows if (r.content or "").strip()]
    finally:
        db.close()


_ALERT_MARKERS = ("[WARNING]", "[CRITICAL]", "[PHỤC HỒI]", "[TỔNG HỢP CẢNH BÁO]")


def should_skip_extraction(text: str, sender: str = "") -> bool:
    """Deterministic pre-filter before calling the LLM: skip file-only drops,
    monitoring bot alerts, and ultra-short acknowledgements."""
    stripped = (text or "").strip()
    if not stripped:
        return True
    if stripped.startswith("[File:") and stripped.endswith("]"):
        return True
    if any(marker in stripped for marker in _ALERT_MARKERS):
        return True
    if "monitor" in (sender or "").lower():
        return True
    if len(stripped) <= 12 and "@" not in stripped:
        return True
    return False


async def _call_extract_tasks(text: str, context_messages=None):
    sig = inspect.signature(extract_tasks)
    if "context_messages" in sig.parameters:
        return await extract_tasks(text, context_messages=context_messages)
    return await extract_tasks(text)


_PROGRESS_TO_STATUS = {
    "done": "DONE",
    "not_done": "PENDING",
}


async def _handle_reply_progress(original_msg, comment_text: str, reply_sent_at) -> int:
    """Infer progress from a reply to a task-linked message and apply latest-event-wins status (AD-4, AD-11)."""
    if not original_msg or not comment_text or not comment_text.strip():
        return 0

    db = SessionLocal()
    try:
        linked_tasks = db.query(Task).filter(Task.message_id == original_msg.id).all()
        if not linked_tasks:
            return 0
        task_payload = [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "status": t.status,
            }
            for t in linked_tasks
        ]
    finally:
        db.close()

    try:
        progress = await ai_service.infer_task_progress(
            comment_text,
            task_payload,
            source_message_text=getattr(original_msg, "content", None) or "",
        )
    except Exception as exc:
        logging.error("Reply progress inference failed for message %s: %s", original_msg.id, exc)
        return 0

    target_status = _PROGRESS_TO_STATUS.get(progress)
    if not target_status:
        return 0

    event_time = _to_naive_utc(reply_sent_at) or datetime.datetime.utcnow()
    updated = 0
    db = SessionLocal()
    try:
        tasks = db.query(Task).filter(Task.message_id == original_msg.id).all()
        for task in tasks:
            if task.apply_status_event(target_status, event_time):
                updated += 1
        if updated:
            db.commit()
        return updated
    except Exception as exc:
        db.rollback()
        logging.error("Error applying reply progress status for message %s: %s", original_msg.id, exc)
        return 0
    finally:
        db.close()


# One message at a time: live messages and the backfill must not both pass the
# "already stored?" check for the same message and extract its tasks twice.
_ingest_lock = asyncio.Lock()


async def ingest_message(message) -> bool:
    """Ingestion pipeline for one Telegram message (AD-4), live or from history.

    Returns True when the message was new and in scope, False when skipped.
    """
    chat_id = message.chat_id
    async with _ingest_lock:
        if get_message_by_telegram_id(message.id, chat_id):
            return False

        chat = await message.get_chat()
        if not _is_group_chat(chat):
            return False
        chat_username = getattr(chat, 'username', None)
        if not _is_target(chat_id, chat_username):
            return False
        chat_title = getattr(chat, 'title', None) or getattr(chat, 'first_name', None) or 'Private Chat'

        sender = await message.get_sender()
        sender_name = "Unknown"
        if sender:
            # First name -> username -> title (channels)
            sender_name = (getattr(sender, 'first_name', None)
                           or getattr(sender, 'username', None)
                           or getattr(sender, 'title', None)
                           or "Unknown")

        text = message.message or ""
        logging.info(f"Telegram message {message.id} from {sender_name} in '{chat_title}' ({chat_id})")

        db_message = save_message_to_db(message.id, chat_id, text, sender_name, chat_title,
                                        sent_at=getattr(message, 'date', None))
        if db_message is None:
            return False

        attachments = await _download_and_save_attachment(message, db_message)
        if attachments and db_message and not text.strip():
            file_labels = ", ".join(a.file_name for a in attachments)
            update_message_content(db_message.id, f"[File: {file_labels}]")

        # A reply to a stored message becomes a comment on it, not a new task.
        if message.is_reply:
            reply_obj = await message.get_reply_message()
            if reply_obj:
                original_msg = get_message_by_telegram_id(reply_obj.id, chat_id)
                if original_msg:
                    comment_text = text or (f"[File: {', '.join(a.file_name for a in attachments)}]" if attachments else "")
                    if comment_text:
                        save_comment(original_msg.id, comment_text, created_at=getattr(message, "date", None))
                    mark_messages_processed([db_message.id])
                    if comment_text:
                        await _handle_reply_progress(original_msg, comment_text, getattr(message, "date", None))
                    return True

        if should_skip_extraction(text, sender_name):
            mark_messages_processed([db_message.id])
            return True

        ai_input = text
        if attachments:
            file_labels = ", ".join(a.file_name for a in attachments)
            ai_input = f"{text}\n[Đính kèm file: {file_labels}]".strip()

        recent_ctx = get_recent_context_messages(chat_id, db_message.id) if db_message else []
        ai_service._last_extract_status = None
        extracted_tasks = await _call_extract_tasks(ai_input, context_messages=recent_ctx)
        if extracted_tasks and db_message:
            logging.info(f"Found {len(extracted_tasks)} tasks in message {message.id}.")
            save_tasks(extracted_tasks, db_message.id)
        if db_message and ai_service._last_extract_status in (None, "ok"):
            mark_messages_processed([db_message.id])
        return True


def update_message_content(message_id: int, content: str):
    db = SessionLocal()
    try:
        msg = db.query(TelegramMessage).filter(TelegramMessage.id == message_id).first()
        if msg:
            msg.content = content
            db.commit()
    finally:
        db.close()


async def handle_new_message(event):
    """Live Telegram message handler: persist immediately, then consolidate by
    conversation session (debounce 3 min idle, max 15 min / 15 msgs)."""
    try:
        await ingest_message_buffered(event.message)
    except Exception as e:
        logging.error(f"Telegram message handler failed: {e}")
        await send_saved_messages_alert(f"[Ingress Alert] Telegram message handler error: {e}")


# --- Conversation-session batching & task upsert (Method C) ---

def _session_idle_seconds() -> int:
    try:
        return max(5, int(os.getenv("SESSION_IDLE_SECONDS", "180")))
    except ValueError:
        return 180


def _session_max_age_seconds() -> int:
    try:
        return max(60, int(os.getenv("SESSION_MAX_AGE_SECONDS", "900")))
    except ValueError:
        return 900


def _session_max_messages() -> int:
    try:
        return max(1, int(os.getenv("SESSION_MAX_MESSAGES", "15")))
    except ValueError:
        return 15


_pending_sessions = {}  # chat_id -> {"msg_ids": [int], "first_at": float, "timer": asyncio.Task | None}


def split_messages_into_sessions(messages, max_gap_seconds=900, max_messages=15):
    """Split a chronological list of message dicts (same chat) into conversation sessions."""
    sessions = []
    current = []
    prev_time = None

    for msg in messages:
        msg_time = msg.get("created_at")
        gap_exceeded = (
            prev_time is not None
            and msg_time is not None
            and (msg_time - prev_time).total_seconds() > max_gap_seconds
        )
        if current and (gap_exceeded or len(current) >= max_messages):
            sessions.append(current)
            current = []
        current.append(msg)
        prev_time = msg_time

    if current:
        sessions.append(current)
    return sessions


def get_open_tasks_for_chat(chat_id: int, limit: int = 25):
    """Return recent PENDING tasks for a chat so the LLM can update instead of duplicating."""
    db = SessionLocal()
    try:
        rows = (
            db.query(Task)
            .outerjoin(TelegramMessage, Task.message_id == TelegramMessage.id)
            .filter(
                Task.status != "DONE",
                (TelegramMessage.chat_id == chat_id) | (Task.chat_id == chat_id),
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": t.id,
                "title": t.title,
                "description": t.description,
                "assignee": t.assignee,
                "due_date": t.due_date,
            }
            for t in rows
        ]
    finally:
        db.close()


def mark_messages_processed(message_ids):
    if not message_ids:
        return
    db = SessionLocal()
    try:
        now = datetime.datetime.utcnow()
        (
            db.query(TelegramMessage)
            .filter(TelegramMessage.id.in_(list(message_ids)))
            .update({TelegramMessage.ai_processed_at: now}, synchronize_session=False)
        )
        db.commit()
    finally:
        db.close()


def apply_session_actions(chat_id: int, session_messages, actions):
    """Persist 'create' and 'update' actions from a conversation session, then mark processed."""
    db = SessionLocal()
    created = 0
    updated = 0
    msg_by_id = {m["id"]: m for m in session_messages}
    try:
        existing_msg_ids = (
            {
                row[0]
                for row in db.query(TelegramMessage.id)
                .filter(TelegramMessage.id.in_(list(msg_by_id.keys())))
                .all()
            }
            if msg_by_id
            else set()
        )
        for item in actions.get("create") or []:
            src_id = item.get("source_message_id")
            src = msg_by_id.get(src_id)
            if src is None or src["id"] not in existing_msg_ids:
                logging.warning(
                    "Skipping session task %r: source_message_id=%r does not match a stored message.",
                    item.get("title"),
                    src_id,
                )
                continue
            new_task = Task(
                title=item.get("title", "No Title"),
                description=item.get("description", ""),
                status="PENDING",
                assignee=item.get("assignee"),
                due_date=item.get("due_date"),
                message_id=src["id"],
                chat_id=chat_id,
                sender=src.get("sender"),
            )
            db.add(new_task)
            created += 1

        for upd in actions.get("update") or []:
            task = (
                db.query(Task)
                .outerjoin(TelegramMessage, Task.message_id == TelegramMessage.id)
                .filter(
                    Task.id == upd["task_id"],
                    (TelegramMessage.chat_id == chat_id) | (Task.chat_id == chat_id),
                )
                .first()
            )
            if not task:
                continue
            if upd.get("title"):
                task.title = upd["title"]
            if upd.get("append_description"):
                extra = upd["append_description"]
                existing_desc = (task.description or "").strip()
                if extra not in existing_desc:
                    task.description = f"{existing_desc}\n- {extra}" if existing_desc else extra
            if upd.get("assignee"):
                task.assignee = upd["assignee"]
            if upd.get("due_date"):
                task.due_date = upd["due_date"]
            if upd.get("comment"):
                db.add(TaskComment(task_id=task.id, content=upd["comment"]))
            updated += 1

        now = datetime.datetime.utcnow()
        msg_ids = [m["id"] for m in session_messages]
        if msg_ids:
            (
                db.query(TelegramMessage)
                .filter(TelegramMessage.id.in_(msg_ids))
                .update({TelegramMessage.ai_processed_at: now}, synchronize_session=False)
            )
        db.commit()
        return created, updated
    except Exception as e:
        db.rollback()
        logging.error(f"Error applying session actions for chat {chat_id}: {e}")
        return 0, 0
    finally:
        db.close()


async def process_session_messages(chat_id: int, session_messages, chat_title: str = ""):
    """Run session-level AI extraction & upsert on a batch of messages from one chat."""
    if not session_messages:
        return 0, 0

    # If every single message in the session is noise/file-only/bot alert, skip the LLM
    if all(should_skip_extraction(m.get("content", ""), m.get("sender", "")) for m in session_messages):
        mark_messages_processed([m["id"] for m in session_messages])
        return 0, 0

    existing_tasks = get_open_tasks_for_chat(chat_id)
    actions = await extract_tasks_from_session(
        session_messages,
        existing_tasks=existing_tasks,
        chat_title=chat_title or (session_messages[0].get("chat_title") or ""),
    )
    if actions is None:
        return 0, 0
    created, updated = apply_session_actions(chat_id, session_messages, actions)
    if created > 0:
        valid_msg_ids = {m["id"] for m in session_messages}
        created_src_ids = {
            item.get("source_message_id")
            for item in (actions.get("create") or [])
            if item.get("source_message_id") in valid_msg_ids
        }
        if created_src_ids:
            replay_items = []
            db = SessionLocal()
            try:
                src_msgs = {
                    m.id: m
                    for m in db.query(TelegramMessage)
                    .filter(TelegramMessage.id.in_(list(created_src_ids)))
                    .all()
                }
                comments = (
                    db.query(TaskComment)
                    .filter(TaskComment.message_id.in_(list(created_src_ids)))
                    .order_by(TaskComment.created_at.asc(), TaskComment.id.asc())
                    .all()
                )
                for comment in comments:
                    src_msg = src_msgs.get(comment.message_id)
                    if src_msg is not None and comment.content:
                        # Touch attributes before closing session
                        _ = (src_msg.id, src_msg.content)
                        replay_items.append((src_msg, comment.content, comment.created_at))
            finally:
                db.close()

            for src_msg, content, created_at in replay_items:
                await _handle_reply_progress(src_msg, content, created_at)
    return created, updated


async def flush_chat_session(chat_id: int):
    """Flush buffered live messages for `chat_id` into one AI conversation session."""
    entry = _pending_sessions.pop(chat_id, None)
    if not entry:
        return 0, 0
    timer = entry.get("timer")
    if timer and not timer.done() and timer is not asyncio.current_task():
        timer.cancel()

    msg_ids = entry.get("msg_ids") or []
    if not msg_ids:
        return 0, 0

    db = SessionLocal()
    try:
        rows = (
            db.query(TelegramMessage)
            .filter(TelegramMessage.id.in_(msg_ids))
            .order_by(TelegramMessage.created_at.asc(), TelegramMessage.id.asc())
            .all()
        )
        session_messages = [
            {
                "id": m.id,
                "chat_id": m.chat_id,
                "chat_title": m.chat_title,
                "sender": m.sender,
                "content": (m.content or "").strip(),
                "att_names": [a.file_name for a in (m.attachments or [])],
                "created_at": m.created_at,
                "time_str": ((m.created_at + datetime.timedelta(hours=7)).strftime("%H:%M") if m.created_at else ""),
            }
            for m in rows
        ]
    finally:
        db.close()

    if not session_messages:
        return 0, 0

    created, updated = await process_session_messages(
        chat_id, session_messages, chat_title=session_messages[0].get("chat_title") or ""
    )
    if created or updated:
        logging.info(
            f"Session flushed for '{session_messages[0].get('chat_title')}' ({len(session_messages)} msgs): "
            f"+{created} created, ~{updated} updated."
        )
    return created, updated


async def _delayed_flush(chat_id: int, delay: float):
    try:
        await asyncio.sleep(delay)
        await flush_chat_session(chat_id)
    except asyncio.CancelledError:
        return
    except Exception as e:
        logging.error(f"Delayed session flush failed for chat {chat_id}: {e}")


async def ingest_message_buffered(message) -> bool:
    """Persist a live Telegram message + attachment immediately, then buffer for session AI."""
    chat_id = message.chat_id
    async with _ingest_lock:
        if get_message_by_telegram_id(message.id, chat_id):
            return False

        chat = await message.get_chat()
        if not _is_group_chat(chat):
            return False
        chat_username = getattr(chat, "username", None)
        if not _is_target(chat_id, chat_username):
            return False
        chat_title = getattr(chat, "title", None) or getattr(chat, "first_name", None) or "Private Chat"

        sender = await message.get_sender()
        sender_name = "Unknown"
        if sender:
            sender_name = (
                getattr(sender, "first_name", None)
                or getattr(sender, "username", None)
                or getattr(sender, "title", None)
                or "Unknown"
            )

        text = message.message or ""
        logging.info(f"Telegram live message {message.id} from {sender_name} in '{chat_title}' ({chat_id})")

        db_message = save_message_to_db(
            message.id, chat_id, text, sender_name, chat_title, sent_at=getattr(message, "date", None)
        )
        if db_message is None:
            return False
        attachments = await _download_and_save_attachment(message, db_message)
        if attachments and db_message and not text.strip():
            file_labels = ", ".join(a.file_name for a in attachments)
            update_message_content(db_message.id, f"[File: {file_labels}]")

        # Replies to known messages become comments right away (AD-4)
        if message.is_reply:
            reply_obj = await message.get_reply_message()
            if reply_obj:
                original_msg = get_message_by_telegram_id(reply_obj.id, chat_id)
                if original_msg:
                    comment_text = text or (
                        f"[File: {', '.join(a.file_name for a in attachments)}]" if attachments else ""
                    )
                    if comment_text:
                        save_comment(original_msg.id, comment_text, created_at=getattr(message, "date", None))
                    if db_message:
                        mark_messages_processed([db_message.id])
                    if comment_text:
                        await _handle_reply_progress(original_msg, comment_text, getattr(message, "date", None))
                    return True

        if not db_message:
            return True

    # Buffer message outside the DB ingest lock and debounce flush
    now = asyncio.get_running_loop().time()
    entry = _pending_sessions.get(chat_id)
    if entry is None:
        entry = {"msg_ids": [], "first_at": now, "timer": None}
        _pending_sessions[chat_id] = entry

    entry["msg_ids"].append(db_message.id)
    if entry["timer"] and not entry["timer"].done():
        entry["timer"].cancel()

    max_msgs = _session_max_messages()
    max_age = _session_max_age_seconds()
    if len(entry["msg_ids"]) >= max_msgs or (now - entry["first_at"]) >= max_age:
        asyncio.create_task(flush_chat_session(chat_id))
    else:
        entry["timer"] = asyncio.create_task(_delayed_flush(chat_id, _session_idle_seconds()))
    return True


async def backfill_recent_messages(days=None) -> int:
    """Ingest missed history from target groups, oldest first.

    For groups with stored messages, resumes after MAX(telegram_id) (min_id).
    For groups with no stored messages yet, reads the last `days` days.
    Oldest first, so a reply finds the message it answers already stored.
    Returns the number of messages newly ingested.
    """
    days = _backfill_days() if days is None else days
    if days <= 0 or client is None:
        return 0
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    if not TARGET_GROUPS:
        logging.warning("TARGET_GROUPS is empty: the backfill reads every group and supergroup.")

    ingested = 0
    async for dialog in client.iter_dialogs():
        if not _is_group_chat(dialog.entity):
            continue
        if not _is_target(dialog.id, getattr(dialog.entity, 'username', None)):
            continue
        checkpoint = get_chat_checkpoint(dialog.id)
        if checkpoint is not None:
            history_iter = client.iter_messages(dialog.entity, min_id=checkpoint, reverse=True)
        else:
            if dialog.date is None or dialog.date < since:
                continue
            history_iter = client.iter_messages(dialog.entity, offset_date=since, reverse=True)
        async for message in history_iter:
            if getattr(message, 'action', None) is not None:  # joins, pins, title changes
                continue
            if await ingest_message(message):
                ingested += 1
                await asyncio.sleep(BACKFILL_PAUSE_SECONDS)
    logging.info(f"Telegram backfill done: {ingested} new messages.")
    return ingested


_handler_registered = False
_backfill_task = None
_recovery_task = None


async def recover_unprocessed_messages():
    """Recover stored non-reply group messages with ai_processed_at IS NULL via Method C (E02-REQ-05)."""
    by_chat = {}
    already_linked_ids = []
    async with _ingest_lock:
        pending_ids = {
            mid
            for entry in _pending_sessions.values()
            for mid in (entry.get("msg_ids") or [])
        }
        db = SessionLocal()
        try:
            query = db.query(TelegramMessage).filter(TelegramMessage.ai_processed_at.is_(None))
            if pending_ids:
                query = query.filter(~TelegramMessage.id.in_(list(pending_ids)))
            rows = (
                query.order_by(
                    TelegramMessage.chat_id.asc(),
                    TelegramMessage.created_at.asc(),
                    TelegramMessage.id.asc(),
                )
                .all()
            )
            if not rows:
                return 0, 0

            all_ids = [r.id for r in rows]
            linked_msg_ids = {
                row[0]
                for row in db.query(Task.message_id)
                .filter(Task.message_id.in_(all_ids))
                .all()
                if row[0] is not None
            }

            for m in rows:
                if m.id in linked_msg_ids:
                    already_linked_ids.append(m.id)
                    continue
                by_chat.setdefault(m.chat_id, []).append(
                    {
                        "id": m.id,
                        "chat_id": m.chat_id,
                        "chat_title": m.chat_title,
                        "sender": m.sender,
                        "content": (m.content or "").strip(),
                        "att_names": [a.file_name for a in (m.attachments or [])],
                        "created_at": m.created_at,
                        "time_str": (
                            (m.created_at + datetime.timedelta(hours=7)).strftime("%H:%M")
                            if m.created_at
                            else ""
                        ),
                    }
                )
        finally:
            db.close()

        if already_linked_ids:
            mark_messages_processed(already_linked_ids)

    total_created = 0
    total_updated = 0
    max_gap = _session_max_age_seconds()
    max_msgs = _session_max_messages()

    for chat_id, msgs in by_chat.items():
        sessions = split_messages_into_sessions(msgs, max_gap_seconds=max_gap, max_messages=max_msgs)
        for sess in sessions:
            try:
                created, updated = await process_session_messages(
                    chat_id, sess, chat_title=sess[0].get("chat_title") or ""
                )
                total_created += created
                total_updated += updated
            except Exception as e:
                logging.error(f"Startup recovery failed for chat {chat_id}: {e}")

    if total_created or total_updated:
        logging.info(
            f"Startup recovery finished: +{total_created} created, ~{total_updated} updated."
        )
    return total_created, total_updated


async def _run_recovery():
    try:
        await recover_unprocessed_messages()
    except Exception as e:
        logging.error(f"Startup unprocessed message recovery failed: {e}")


def _register_handler():
    """Attach the message handler once, after the client is authorized."""
    global _handler_registered
    if _handler_registered:
        return
    client.add_event_handler(handle_new_message, events.NewMessage)
    _handler_registered = True


async def _run_backfill():
    if _recovery_task is not None and not _recovery_task.done():
        try:
            await _recovery_task
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
    try:
        await backfill_recent_messages()
    except Exception as e:
        logging.error(f"Telegram backfill failed: {e}")
        await send_saved_messages_alert(f"[Ingress Alert] Telegram backfill failed: {e}")


async def check_telegram_heartbeat() -> bool:
    """Verify Telegram connection & authorization and update telegram_state (AD-12 / E01-REQ-10)."""
    global telegram_state, _had_outage

    def _mark_unhealthy(reason: str):
        global _had_outage
        _had_outage = True
        if telegram_state["status"] not in ("CODE_REQUIRED", "2FA_REQUIRED"):
            telegram_state["status"] = "DISCONNECTED"
            telegram_state["error"] = reason
        logging.warning(f"Telegram heartbeat unhealthy: {reason}")

    if client is None:
        _mark_unhealthy("Telegram client not initialized")
        return False

    try:
        if not client.is_connected():
            _mark_unhealthy("Telegram client disconnected")
            return False
        if not await client.is_user_authorized():
            _mark_unhealthy("Telegram session is no longer authorized")
            return False

        recovered = telegram_state["status"] != "CONNECTED" or _had_outage
        telegram_state["status"] = "CONNECTED"
        telegram_state["error"] = None
        telegram_state["last_heartbeat_at"] = _utc_now_iso()
        _had_outage = False
        if recovered:
            _on_connected()
            await send_saved_messages_alert("[Ingress Alert] Telegram session recovered and connected.")
        return True
    except Exception as e:
        _mark_unhealthy(str(e))
        return False


async def _heartbeat_loop():
    """Periodically check Telegram session health."""
    while True:
        try:
            await asyncio.sleep(_heartbeat_interval_seconds())
            await check_telegram_heartbeat()
        except asyncio.CancelledError:
            return
        except Exception as e:
            logging.error(f"Unexpected error in Telegram heartbeat loop: {e}")


def _ensure_heartbeat_loop():
    """Start the periodic heartbeat task if an event loop is running and none is active."""
    global _heartbeat_task
    if _heartbeat_task is not None and not _heartbeat_task.done():
        return _heartbeat_task
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None
    _heartbeat_task = asyncio.create_task(_heartbeat_loop())
    return _heartbeat_task


def _on_connected():
    """Start listening, then recover unprocessed messages before running missed-history backfill."""
    global _backfill_task, _recovery_task
    _register_handler()
    _ensure_heartbeat_loop()
    if _recovery_task is None or _recovery_task.done():
        try:
            asyncio.get_running_loop()
            _recovery_task = asyncio.create_task(_run_recovery())
        except RuntimeError:
            pass
    if (_backfill_task is None or _backfill_task.done()) and _backfill_days() > 0:
        _backfill_task = asyncio.create_task(_run_backfill())


async def start_telegram_listener():
    """
    Connects to Telegram without ever prompting on stdin.
    - Session already authorized: start listening right away.
    - Not authorized: request a login code and set status CODE_REQUIRED.
      The dashboard then posts the code to /api/auth/telegram/code, and
      submit_verification_code() finishes the login and starts listening.
    """
    logging.info(f"Starting Telegram Client... Listening to: {TARGET_GROUPS}")
    if not (API_ID and API_HASH and PHONE):
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = "API_ID, API_HASH and PHONE_NUMBER must be set"
        logging.warning(f"Telegram not started: {telegram_state['error']}")
        return

    if await init_telegram_connection():
        _on_connected()
        logging.info("Telegram Client Started!")
    elif telegram_state["status"] == "CODE_REQUIRED":
        _ensure_heartbeat_loop()
        logging.info("Telegram login code sent. Enter it on the dashboard to start listening.")
    else:
        _ensure_heartbeat_loop()
        logging.warning(f"Telegram connection failed: {telegram_state['error']}")

def get_chat_checkpoint(chat_id):
    """Return the highest stored telegram_id for `chat_id`, or None if no messages are stored."""
    db = SessionLocal()
    try:
        return (
            db.query(func.max(TelegramMessage.telegram_id))
            .filter(TelegramMessage.chat_id == chat_id)
            .scalar()
        )
    finally:
        db.close()


def get_message_by_telegram_id(telegram_id, chat_id):
    db = SessionLocal()
    try:
        return db.query(TelegramMessage).filter(
            TelegramMessage.telegram_id == telegram_id,
            TelegramMessage.chat_id == chat_id
        ).first()
    finally:
        db.close()

def _to_naive_utc(value):
    """Telegram dates are aware UTC; the DB columns hold naive UTC (utcnow)."""
    if not isinstance(value, datetime.datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return value


def save_message_to_db(telegram_id, chat_id, content, sender, chat_title=None, sent_at=None):
    db = SessionLocal()
    try:
        new_msg = TelegramMessage(
            telegram_id=telegram_id,
            chat_id=chat_id,
            content=content,
            sender=sender,
            chat_title=chat_title,
            # The time it was sent on Telegram, so backfilled messages keep their real time.
            created_at=_to_naive_utc(sent_at) or datetime.datetime.utcnow(),
        )
        db.add(new_msg)
        db.commit()
        db.refresh(new_msg)
        return new_msg
    except IntegrityError:
        db.rollback()
        logging.info(f"Skipping duplicate Telegram message {telegram_id} in chat {chat_id}.")
        return None
    except Exception as e:
        db.rollback()
        logging.error(f"Error saving message {telegram_id} in chat {chat_id}: {e}")
        return None
    finally:
        db.close()

def save_comment(message_id, content, created_at=None):
    db = SessionLocal()
    try:
        new_comment = TaskComment(
            message_id=message_id,
            content=content,
            created_at=_to_naive_utc(created_at) or datetime.datetime.utcnow(),
        )
        db.add(new_comment)
        db.commit()
    except Exception as e:
        db.rollback()
        logging.error(f"Error saving comment: {e}")
    finally:
        db.close()

def save_tasks(tasks_data, message_id):
    if message_id is None:
        logging.warning("Skipping save_tasks: missing valid source message_id.")
        return
    db = SessionLocal()
    try:
        source_msg = db.query(TelegramMessage).filter(TelegramMessage.id == message_id).first()
        if source_msg is None:
            logging.warning(f"Skipping save_tasks: source message_id={message_id} not found.")
            return
        for task_item in tasks_data:
            new_task = Task(
                title=task_item.get("title", "No Title"),
                description=task_item.get("description", ""),
                status="PENDING",
                assignee=task_item.get("assignee"),
                due_date=task_item.get("due_date"),
                message_id=source_msg.id,
                chat_id=source_msg.chat_id,
                sender=source_msg.sender,
            )
            db.add(new_task)
        db.commit()
    except Exception as e:
        db.rollback()
        logging.error(f"Error saving tasks: {e}")
    finally:
        db.close()

async def stop_telegram_listener():
    global telegram_state, _heartbeat_task, _backfill_task, _recovery_task
    if _heartbeat_task and not _heartbeat_task.done():
        _heartbeat_task.cancel()
        try:
            await _heartbeat_task
        except asyncio.CancelledError:
            pass
    _heartbeat_task = None
    if _backfill_task and not _backfill_task.done():
        _backfill_task.cancel()
        try:
            await _backfill_task
        except asyncio.CancelledError:
            pass
    _backfill_task = None
    if _recovery_task and not _recovery_task.done():
        _recovery_task.cancel()
        try:
            await _recovery_task
        except asyncio.CancelledError:
            pass
    _recovery_task = None
    if client:
        await client.disconnect()
    telegram_state["status"] = "DISCONNECTED"

def get_telegram_status():
    """Returns current Telegram connection status."""
    return {
        "status": telegram_state["status"],
        "error": telegram_state["error"],
        "connected": telegram_state["status"] == "CONNECTED",
        "last_heartbeat_at": telegram_state["last_heartbeat_at"],
    }


async def request_login_code():
    """Request a fresh Telegram login code for dashboard-initiated re-login (E01-REQ-15)."""
    global telegram_state, _had_outage

    if not PHONE:
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = "PHONE_NUMBER must be set"
        _had_outage = True
        return {"status": "error", "message": telegram_state["error"]}

    try:
        ensure_client()
        if not client.is_connected():
            await client.connect()

        if await client.is_user_authorized():
            recovered = telegram_state["status"] != "CONNECTED" or _had_outage
            telegram_state["status"] = "CONNECTED"
            telegram_state["error"] = None
            telegram_state["phone_code_hash"] = None
            telegram_state["last_heartbeat_at"] = _utc_now_iso()
            _had_outage = False
            _on_connected()
            if recovered:
                await send_saved_messages_alert("[Ingress Alert] Telegram session recovered and connected.")
            return {"status": "success", "message": "Telegram already connected"}

        result = await client.send_code_request(PHONE)
        telegram_state["phone_code_hash"] = result.phone_code_hash
        telegram_state["status"] = "CODE_REQUIRED"
        telegram_state["error"] = None
        _had_outage = True
        return {"status": "code_sent", "message": "Login code sent to Telegram."}

    except Exception as e:
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = str(e)
        _had_outage = True
        logging.error(f"Failed to request Telegram login code: {e}")
        return {"status": "error", "message": str(e)}


async def submit_verification_code(code: str):
    """Submits the Telegram verification code."""
    global telegram_state, _had_outage

    if telegram_state["status"] == "CONNECTED":
        return {"status": "success", "message": "Telegram already connected"}

    # No code was ever requested (e.g. startup failed): request one now.
    if not telegram_state["phone_code_hash"]:
        await init_telegram_connection()
        if telegram_state["status"] == "CONNECTED":
            telegram_state["last_heartbeat_at"] = _utc_now_iso()
            _had_outage = False
            _on_connected()
            await send_saved_messages_alert("[Ingress Alert] Telegram session re-authenticated and connected.")
            return {"status": "success", "message": "Telegram connected successfully"}
        return {"status": "error", "message": telegram_state["error"] or "A new code was sent to Telegram. Enter that code."}

    try:
        ensure_client()
        if not client.is_connected():
            await client.connect()

        # Sign in with the code
        await client.sign_in(PHONE, code, phone_code_hash=telegram_state["phone_code_hash"])

        telegram_state["status"] = "CONNECTED"
        telegram_state["error"] = None
        telegram_state["phone_code_hash"] = None
        telegram_state["last_heartbeat_at"] = _utc_now_iso()
        _had_outage = False
        _on_connected()
        await send_saved_messages_alert("[Ingress Alert] Telegram session re-authenticated and connected.")
        logging.info("Telegram Client Started!")

        return {"status": "success", "message": "Telegram connected successfully"}

    except PhoneCodeInvalidError:
        telegram_state["error"] = "Invalid code"
        return {"status": "error", "message": "Invalid code, please try again"}

    except PhoneCodeExpiredError:
        telegram_state["phone_code_hash"] = None
        await init_telegram_connection()
        return {"status": "error", "message": telegram_state["error"] or "Code expired. A new code was sent to Telegram."}

    except SessionPasswordNeededError:
        telegram_state["status"] = "2FA_REQUIRED"
        telegram_state["error"] = "Two-factor authentication required"
        return {"status": "error", "message": "2FA required - not supported yet"}
        
    except Exception as e:
        telegram_state["error"] = str(e)
        return {"status": "error", "message": str(e)}

async def init_telegram_connection():
    """Initializes Telegram connection, may require code."""
    global telegram_state, _had_outage
    
    try:
        ensure_client()
        if not client.is_connected():
            await client.connect()
        
        if await client.is_user_authorized():
            telegram_state["status"] = "CONNECTED"
            telegram_state["error"] = None
            telegram_state["last_heartbeat_at"] = _utc_now_iso()
            return True

        # Request code
        result = await client.send_code_request(PHONE)
        telegram_state["phone_code_hash"] = result.phone_code_hash
        telegram_state["status"] = "CODE_REQUIRED"
        telegram_state["error"] = None
        _had_outage = True
        return False
        
    except Exception as e:
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = str(e)
        _had_outage = True
        return False
