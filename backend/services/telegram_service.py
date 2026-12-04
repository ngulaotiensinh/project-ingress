from telethon import TelegramClient, events
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneCodeExpiredError
import os
import asyncio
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

async def handle_new_message(event):
    """Ingestion pipeline for one Telegram message (AD-4)."""
    chat_id = event.chat_id

    sender = await event.get_sender()
    sender_name = "Unknown"
    if sender:
        # Try First Name -> Username -> Title (if channel)
        sender_name = getattr(sender, 'first_name', None)
        if not sender_name:
            sender_name = getattr(sender, 'username', None)
        if not sender_name:
            sender_name = getattr(sender, 'title', 'Unknown')
    
    text = event.message.message
    
    # DEBUG: Print everything so user can find the ID
    print(f"DEBUG: Msg from {sender_name} | Chat ID: {chat_id} | Username: {getattr(await event.get_chat(), 'username', 'N/A')}")

    # Helper to get username if it's a channel/group with username
    chat = await event.get_chat()
    chat_username = getattr(chat, 'username', '')
    chat_title = getattr(chat, 'title', None)
    if not chat_title:
         # Fallback for private chats or where title is missing
         chat_title = getattr(chat, 'first_name', 'Private Chat')

    print(f"DEBUG: Extracted Chat Title: '{chat_title}' for Chat ID: {chat_id}")


    
    # Filter Logic
    is_allowed = False
    if not TARGET_GROUPS:
         is_allowed = True
    else:
        if chat_id in TARGET_GROUPS:
            is_allowed = True
        elif chat_username and chat_username in TARGET_GROUPS:
             is_allowed = True
    
    if not is_allowed:
        print(f"-> Skipped (Not in TARGET_GROUPS)")
        return

    # SAVE MESSAGE TO DB
    db_message = save_message_to_db(event.id, chat_id, text, sender_name, chat_title)
    
    # CHECK IF REPLY
    if event.is_reply:
        reply_obj = await event.get_reply_message()
        if reply_obj:
             # Check if the original message exists in our DB
            original_msg = get_message_by_telegram_id(reply_obj.id, chat_id)
            if original_msg:
                print(f"-> This is a REPLY to Message ID {original_msg.id}. Saving as comment.")
                save_comment(original_msg.id, text)
                return # Stop processing as new task since it's a comment

    # Call AI Service for Task Extraction
    print(f"-> Processing message content for tasks...")
    extracted_tasks = await extract_tasks(text)
    
    if extracted_tasks and db_message:
        print(f"Found {len(extracted_tasks)} tasks.")
        save_tasks(extracted_tasks, db_message.id)


_handler_registered = False

def _register_handler():
    """Attach the message handler once, after the client is authorized."""
    global _handler_registered
    if _handler_registered:
        return
    client.add_event_handler(handle_new_message, events.NewMessage)
    _handler_registered = True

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
        _register_handler()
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

def save_message_to_db(telegram_id, chat_id, content, sender, chat_title=None):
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
            chat_title=chat_title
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
            _register_handler()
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
        _register_handler()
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
