"""Re-extract tasks from stored Telegram messages grouped into conversation sessions.

Groups messages per chat by time gap (default 15 min) and max count (default 15),
then sends each conversation session + the chat's existing PENDING tasks to the
LLM (local Gemma 4 prioritized, Gemini fallback) to create/update consolidated tasks.

Examples inside the container:
    python reextract_messages.py --since-date 2026-12-05 --reset-tasks --pause 0.1
    python reextract_messages.py --before-date 2026-12-04 --pause 0.1
    python reextract_messages.py --dry-run --before-date 2026-12-04
"""
import argparse
import asyncio
import datetime
import logging
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import Task, TelegramMessage  # noqa: E402
from services.telegram_service import (  # noqa: E402
    process_session_messages,
    should_skip_extraction,
    split_messages_into_sessions,
)
from shared.db_utils import SessionLocal  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def _parse_local_date_utc(date_str: str) -> datetime.datetime:
    dt_local = datetime.datetime.strptime(date_str, "%Y-%m-%d")
    return dt_local - datetime.timedelta(hours=7)


def _reset_range(since_date: str | None, before_date: str | None, chat_id: int | None):
    db = SessionLocal()
    try:
        q = db.query(TelegramMessage)
        if since_date:
            q = q.filter(TelegramMessage.created_at >= _parse_local_date_utc(since_date))
        if before_date:
            q = q.filter(TelegramMessage.created_at < _parse_local_date_utc(before_date))
        if chat_id is not None:
            q = q.filter(TelegramMessage.chat_id == chat_id)
        msg_ids = [r[0] for r in q.with_entities(TelegramMessage.id).all()]
        if not msg_ids:
            return 0
        deleted = (
            db.query(Task)
            .filter(Task.message_id.in_(msg_ids))
            .delete(synchronize_session=False)
        )
        (
            db.query(TelegramMessage)
            .filter(TelegramMessage.id.in_(msg_ids))
            .update({TelegramMessage.ai_processed_at: None}, synchronize_session=False)
        )
        db.commit()
        logging.info(f"Reset {deleted} existing tasks across {len(msg_ids)} messages.")
        return deleted
    finally:
        db.close()


def _load_unprocessed_by_chat(
    since_date: str | None,
    before_date: str | None,
    chat_id: int | None,
    only_without_tasks: bool = True,
):
    db = SessionLocal()
    try:
        query = db.query(TelegramMessage).filter(TelegramMessage.ai_processed_at.is_(None))
        if only_without_tasks:
            query = query.filter(~TelegramMessage.tasks.any())
        if since_date:
            query = query.filter(TelegramMessage.created_at >= _parse_local_date_utc(since_date))
        if before_date:
            query = query.filter(TelegramMessage.created_at < _parse_local_date_utc(before_date))
        if chat_id is not None:
            query = query.filter(TelegramMessage.chat_id == chat_id)

        rows = query.order_by(TelegramMessage.chat_id.asc(), TelegramMessage.created_at.asc(), TelegramMessage.id.asc()).all()
        by_chat = defaultdict(list)
        for m in rows:
            content = (m.content or "").strip()
            att_names = [a.file_name for a in (m.attachments or [])]
            if not content and not att_names:
                continue
            by_chat[m.chat_id].append(
                {
                    "id": m.id,
                    "chat_id": m.chat_id,
                    "chat_title": m.chat_title,
                    "sender": m.sender,
                    "content": content,
                    "att_names": att_names,
                    "created_at": m.created_at,
                    "time_str": (
                        (m.created_at + datetime.timedelta(hours=7)).strftime("%H:%M")
                        if m.created_at
                        else ""
                    ),
                }
            )
        return by_chat
    finally:
        db.close()


async def run_session_reextract(
    since_date: str | None,
    before_date: str | None,
    chat_id: int | None,
    gap_minutes: int,
    max_messages: int,
    pause: float,
    dry_run: bool,
    reset_tasks: bool,
):
    if reset_tasks and not dry_run:
        _reset_range(since_date, before_date, chat_id)

    by_chat = _load_unprocessed_by_chat(
        since_date, before_date, chat_id, only_without_tasks=not reset_tasks
    )
    all_sessions = []
    for cid, msgs in by_chat.items():
        for sess in split_messages_into_sessions(msgs, max_gap_seconds=gap_minutes * 60, max_messages=max_messages):
            if any(not should_skip_extraction(m["content"], m["sender"]) for m in sess):
                all_sessions.append((cid, sess))

    total_msgs = sum(len(s) for _, s in all_sessions)
    logging.info(f"Found {len(all_sessions)} actionable conversation sessions ({total_msgs} messages across {len(by_chat)} chats).")
    if dry_run or not all_sessions:
        return 0, 0

    total_created = 0
    total_updated = 0
    for idx, (cid, sess) in enumerate(all_sessions, 1):
        chat_title = sess[0].get("chat_title") or str(cid)
        created, updated = await process_session_messages(cid, sess, chat_title=chat_title)
        total_created += created
        total_updated += updated
        logging.info(
            f"[{idx}/{len(all_sessions)}] '{chat_title}' ({len(sess)} msgs): "
            f"+{created} created, ~{updated} updated (totals: +{total_created}, ~{total_updated})"
        )
        if pause > 0 and idx < len(all_sessions):
            await asyncio.sleep(pause)

    logging.info(
        f"Session re-extraction complete: +{total_created} created, ~{total_updated} updated "
        f"across {len(all_sessions)} sessions."
    )
    return total_created, total_updated


def main():
    parser = argparse.ArgumentParser(description="Re-extract tasks by conversation session.")
    parser.add_argument("--since-date", help="Only messages on/after YYYY-MM-DD (GMT+7)", default=None)
    parser.add_argument("--before-date", help="Only messages before YYYY-MM-DD (GMT+7)", default=None)
    parser.add_argument("--chat-id", type=int, help="Optional Telegram chat_id filter", default=None)
    parser.add_argument("--gap-minutes", type=int, default=15, help="Gap in minutes that splits sessions (default 15)")
    parser.add_argument("--max-messages", type=int, default=15, help="Max messages per session (default 15)")
    parser.add_argument("--pause", type=float, default=0.2, help="Seconds to pause between LLM calls (default 0.2)")
    parser.add_argument("--reset-tasks", action="store_true", help="Delete existing tasks in range and re-extract cleanly")
    parser.add_argument("--dry-run", action="store_true", help="Count sessions without calling the LLM")
    args = parser.parse_args()

    asyncio.run(
        run_session_reextract(
            args.since_date,
            args.before_date,
            args.chat_id,
            args.gap_minutes,
            args.max_messages,
            args.pause,
            args.dry_run,
            args.reset_tasks,
        )
    )


if __name__ == "__main__":
    main()
