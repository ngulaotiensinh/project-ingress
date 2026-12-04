from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError
import os
import asyncio
import datetime
import logging
from dotenv import load_dotenv

from services.ai_service import extract_tasks
from database import Task, TelegramMessage, TaskComment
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
    "error": None
}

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


def _is_target(chat_id, chat_username) -> bool:
    if not TARGET_GROUPS:
        return True
    return chat_id in TARGET_GROUPS or bool(chat_username and chat_username in TARGET_GROUPS)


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

        # A reply to a stored message becomes a comment on it, not a new task.
        if message.is_reply:
            reply_obj = await message.get_reply_message()
            if reply_obj:
                original_msg = get_message_by_telegram_id(reply_obj.id, chat_id)
                if original_msg:
                    save_comment(original_msg.id, text)
                    return True

        extracted_tasks = await extract_tasks(text)
        if extracted_tasks and db_message:
            logging.info(f"Found {len(extracted_tasks)} tasks in message {message.id}.")
            save_tasks(extracted_tasks, db_message.id)
        return True


async def handle_new_message(event):
    await ingest_message(event.message)


async def backfill_recent_messages(days=None) -> int:
    """Ingest the last `days` days of history from the chats in scope, oldest first.

    Oldest first, so a reply finds the message it answers already stored.
    Returns the number of messages newly ingested.
    """
    days = _backfill_days() if days is None else days
    if days <= 0 or client is None:
        return 0
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    if not TARGET_GROUPS:
        logging.warning("TARGET_GROUPS is empty: the backfill reads every chat, private ones included.")

    ingested = 0
    async for dialog in client.iter_dialogs():
        if dialog.date is None or dialog.date < since:
            continue
        if not _is_target(dialog.id, getattr(dialog.entity, 'username', None)):
            continue
        async for message in client.iter_messages(dialog.entity, offset_date=since, reverse=True):
            if getattr(message, 'action', None) is not None:  # joins, pins, title changes
                continue
            if await ingest_message(message):
                ingested += 1
                await asyncio.sleep(BACKFILL_PAUSE_SECONDS)
    logging.info(f"Telegram backfill done: {ingested} new messages from the last {days} days.")
    return ingested


_handler_registered = False
_backfill_task = None


def _register_handler():
    """Attach the message handler once, after the client is authorized."""
    global _handler_registered
    if _handler_registered:
        return
    client.add_event_handler(handle_new_message, events.NewMessage)
    _handler_registered = True


async def _run_backfill():
    try:
        await backfill_recent_messages()
    except Exception as e:
        logging.error(f"Telegram backfill failed: {e}")


def _on_connected():
    """Start listening, then read recent history once per process in the background."""
    global _backfill_task
    _register_handler()
    if _backfill_task is None and _backfill_days() > 0:
        _backfill_task = asyncio.create_task(_run_backfill())


async def start_telegram_listener():
    """
    Connects to Telegram without ever prompting on stdin.
    - Session already authorized: start listening right away.
    - Not authorized: request a login code and set status CODE_REQUIRED.
      The dashboard then posts the code to /api/auth/telegram/code, and
      submit_verification_code() finishes the login and starts listening.
    """
    print(f"Starting Telegram Client... Listening to: {TARGET_GROUPS}")
    if not (API_ID and API_HASH and PHONE):
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = "API_ID, API_HASH and PHONE_NUMBER must be set"
        print(f"Telegram not started: {telegram_state['error']}")
        return

    if await init_telegram_connection():
        _on_connected()
        print("Telegram Client Started!")
    elif telegram_state["status"] == "CODE_REQUIRED":
        print("Telegram login code sent. Enter it on the dashboard to start listening.")
    else:
        print(f"Telegram connection failed: {telegram_state['error']}")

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
        # Check if exists (dedup)
        existing = db.query(TelegramMessage).filter(TelegramMessage.telegram_id == telegram_id, TelegramMessage.chat_id == chat_id).first()
        if existing:
            return existing
            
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
    except Exception as e:
        print(f"Error saving message: {e}")
        return None
    finally:
        db.close()

def save_comment(message_id, content):
    db = SessionLocal()
    try:
        new_comment = TaskComment(
            message_id=message_id,
            content=content
        )
        db.add(new_comment)
        db.commit()
    except Exception as e:
        print(f"Error saving comment: {e}")
    finally:
        db.close()

def save_tasks(tasks_data, message_id):
    db = SessionLocal()
    try:
        for task_item in tasks_data:
            new_task = Task(
                title=task_item.get("title", "No Title"),
                description=task_item.get("description", ""),
                status="PENDING",
                assignee=task_item.get("assignee"),
                due_date=task_item.get("due_date"),
                message_id=message_id 
            )
            db.add(new_task)
        db.commit()
    except Exception as e:
        print(f"Error saving tasks: {e}")
    finally:
        db.close()

async def stop_telegram_listener():
    global telegram_state
    if client:
        await client.disconnect()
    telegram_state["status"] = "DISCONNECTED"

def get_telegram_status():
    """Returns current Telegram connection status."""
    return {
        "status": telegram_state["status"],
        "error": telegram_state["error"],
        "connected": telegram_state["status"] == "CONNECTED"
    }

async def submit_verification_code(code: str):
    """Submits the Telegram verification code."""
    global telegram_state

    if telegram_state["status"] == "CONNECTED":
        return {"status": "success", "message": "Telegram already connected"}

    # No code was ever requested (e.g. startup failed): request one now.
    if not telegram_state["phone_code_hash"]:
        await init_telegram_connection()
        if telegram_state["status"] == "CONNECTED":
            _on_connected()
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
        _on_connected()
        print("Telegram Client Started!")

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
    global telegram_state
    
    try:
        ensure_client()
        if not client.is_connected():
            await client.connect()
        
        if await client.is_user_authorized():
            telegram_state["status"] = "CONNECTED"
            telegram_state["error"] = None
            return True

        # Request code
        result = await client.send_code_request(PHONE)
        telegram_state["phone_code_hash"] = result.phone_code_hash
        telegram_state["status"] = "CODE_REQUIRED"
        telegram_state["error"] = None
        return False
        
    except Exception as e:
        telegram_state["status"] = "DISCONNECTED"
        telegram_state["error"] = str(e)
        return False
