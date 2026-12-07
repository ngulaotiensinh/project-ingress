import datetime
import os
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, selectinload
from typing import List, Optional

import schemas
import database
from database import Task, TaskComment, TelegramMessage, MessageAttachment
from routers.auth import require_user
from shared.db_utils import get_db_session
from services.auth_service import validate_user


def get_db():
    session = get_db_session()
    try:
        yield session
    finally:
        session.close()

router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

# Reuse api_router's require_user so FastAPI caches the auth check per request
get_current_user = require_user

# We can also check role if needed:
def get_current_admin(request: Request):
    user = validate_user(request)
    if not user or user.get('role') != 'ADMIN':
        raise HTTPException(status_code=403, detail="Forbidden")
    return user


@router.get("/groups", response_model=List[schemas.GroupResponse])
def read_groups(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    """The Telegram chats that produced tasks, for the dashboard's group filter."""
    pending = func.sum(case((Task.status != 'DONE', 1), else_=0))
    rows = (
        db.query(
            TelegramMessage.chat_id,
            func.max(TelegramMessage.chat_title),
            func.count(Task.id),
            pending,
        )
        .join(Task, Task.message_id == TelegramMessage.id)
        .filter(TelegramMessage.chat_id.isnot(None))
        .group_by(TelegramMessage.chat_id)
        .all()
    )
    groups = [
        {"chat_id": chat_id, "chat_title": title, "task_count": total, "pending_count": int(pending_count or 0)}
        for chat_id, title, total, pending_count in rows
    ]
    groups.sort(key=lambda g: (g["chat_title"] or "").lower())
    return groups


@router.get("/", response_model=List[schemas.TaskResponse])
def read_tasks(skip: int = 0, limit: int = Query(500, ge=1, le=2000), chat_id: Optional[int] = None,
               db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    query = db.query(Task).options(
        selectinload(Task.comments),
        selectinload(Task.message).selectinload(TelegramMessage.comments),
        selectinload(Task.message).selectinload(TelegramMessage.attachments),
    )
    if chat_id is not None:
        query = query.join(TelegramMessage, Task.message_id == TelegramMessage.id).filter(
            TelegramMessage.chat_id == chat_id)
    tasks = query.order_by(Task.created_at.desc()).offset(skip).limit(limit).all()
    
    # Post-process to include Message comments
    results = []
    for t in tasks:
        # Convert SQLAlchemy model to Pydantic-compatible dict/obj
        # We need to manually aggregate comments because TaskResponse expects a listing
        
        # Get tasks direct comments
        task_comments = t.comments or []
        
        # Get parent message comments (replies)
        msg_comments = []
        if t.message:
            msg_comments = t.message.comments or []
            
        # Combine
        all_comments = list(task_comments) + list(msg_comments)
        
        # Sort by date
        all_comments.sort(key=lambda x: x.created_at)
        
        task_dict = {
            "id": t.id,
            "title": t.title,
            "description": t.description,
            "status": t.status,
            "created_at": t.created_at,
            "original_message_id": t.original_message_id,
            "chat_id": t.message.chat_id if t.message else t.chat_id,
            "sender": t.message.sender if t.message else (t.sender or "Unknown"),
            "message_id": t.message_id,
            "due_date": t.due_date,
            "assignee": t.assignee,
            "comments": all_comments,
            "attachments": list(t.message.attachments) if t.message else [],
            "chat_title": t.message.chat_title if t.message else "Unknown",
            "message_time": t.message.created_at if t.message else None,
            "status_updated_at": t.status_updated_at,
        }
        results.append(task_dict)
        
    # Custom Sort Logic
    def sort_key(t):
        # 1. Status: PENDING (0) before DONE (1)
        is_done = 1 if t['status'] == 'DONE' else 0
        
        # 2. Due Date: 
        # For PENDING: Earliest date first. No date (None) -> Treat as far future (or end of list)?
        # Let's say: Dates first (asc), then No Date.
        # "2024-01-01" < "2024-02-01" < "None"
        import datetime
        
        due_date_val = t['due_date']
        if not due_date_val:
            due_date_val = "9999-12-31" # Push to end
            
        # Try to ensure it's comparable string, fallback if garbage
        return (is_done, due_date_val, t['created_at'])

    results.sort(key=sort_key)
    
    # Apply pagination manually if needed, OR (better) apply to the final list 
    # But since we limit DB query first, sorting only the page might be inconsistent if done this way.
    # ideally we sort in DB. But `due_date` is string and mixed...
    # For now, let's sort the fetched results.
        
    return results

@router.get("/files", response_model=List[schemas.FileItemResponse])
def list_files(
    chat_id: Optional[int] = None,
    q: Optional[str] = None,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """List saved Telegram file attachments, filterable by group and search query."""
    query = db.query(MessageAttachment, TelegramMessage).join(
        TelegramMessage, MessageAttachment.message_id == TelegramMessage.id
    )
    if chat_id is not None:
        query = query.filter(TelegramMessage.chat_id == chat_id)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                MessageAttachment.file_name.ilike(like),
                TelegramMessage.sender.ilike(like),
                TelegramMessage.content.ilike(like),
            )
        )
    rows = (
        query.order_by(TelegramMessage.created_at.desc(), MessageAttachment.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return [
        {
            "id": att.id,
            "message_id": att.message_id,
            "file_name": att.file_name,
            "mime_type": att.mime_type,
            "file_size": att.file_size,
            "created_at": msg.created_at or att.created_at,
            "chat_id": msg.chat_id,
            "chat_title": msg.chat_title,
            "sender": msg.sender,
            "message_content": msg.content,
        }
        for att, msg in rows
    ]


@router.get("/attachments/{attachment_id}")
def download_attachment(
    attachment_id: int,
    inline: bool = False,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Serve a saved Telegram attachment behind Cloudflare Access authentication."""
    att = db.query(MessageAttachment).filter(MessageAttachment.id == attachment_id).first()
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found")

    files_root = os.path.realpath(os.getenv("FILES_DIR", "/app/files").strip() or "/app/files")
    abs_path = os.path.realpath(os.path.join(files_root, att.stored_path))
    if not abs_path.startswith(files_root + os.sep) or not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="File not found on storage")

    disposition = "inline" if inline else "attachment"
    return FileResponse(
        abs_path,
        media_type=att.mime_type or "application/octet-stream",
        filename=att.file_name,
        content_disposition_type=disposition,
    )


@router.get("/{task_id}/context", response_model=schemas.TaskContextResponse)
def read_task_context(
    task_id: int,
    before: int = Query(5, ge=0, le=20),
    after: int = Query(5, ge=0, le=20),
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Return surrounding chat messages (before and after) for a task's source message."""
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    src = task.message
    if not src:
        return {
            "task_id": task.id,
            "chat_id": task.chat_id,
            "chat_title": task.chat_title,
            "source_message_id": None,
            "messages": [],
        }

    prev_msgs = []
    if before > 0:
        prev_msgs = (
            db.query(TelegramMessage)
            .filter(
                TelegramMessage.chat_id == src.chat_id,
                or_(
                    TelegramMessage.created_at < src.created_at,
                    (TelegramMessage.created_at == src.created_at) & (TelegramMessage.id < src.id),
                ),
            )
            .order_by(TelegramMessage.created_at.desc(), TelegramMessage.id.desc())
            .limit(before)
            .all()
        )
        prev_msgs.reverse()

    next_msgs = []
    if after > 0:
        next_msgs = (
            db.query(TelegramMessage)
            .filter(
                TelegramMessage.chat_id == src.chat_id,
                or_(
                    TelegramMessage.created_at > src.created_at,
                    (TelegramMessage.created_at == src.created_at) & (TelegramMessage.id > src.id),
                ),
            )
            .order_by(TelegramMessage.created_at.asc(), TelegramMessage.id.asc())
            .limit(after)
            .all()
        )

    combined = prev_msgs + [src] + next_msgs
    return {
        "task_id": task.id,
        "chat_id": src.chat_id,
        "chat_title": src.chat_title,
        "source_message_id": src.id,
        "messages": [
            {
                "id": m.id,
                "telegram_id": m.telegram_id,
                "sender": m.sender,
                "content": m.content,
                "created_at": m.created_at,
                "is_source": m.id == src.id,
                "attachments": list(m.attachments or []),
            }
            for m in combined
        ],
    }


@router.put("/{task_id}/status", response_model=schemas.TaskResponse)
def update_task_status(
    task_id: int,
    status: schemas.TaskStatus,
    db: Session = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if task.apply_status_event(status.value, datetime.datetime.utcnow()):
        db.commit()
        db.refresh(task)
    return task

@router.post("/{task_id}/comments", response_model=schemas.CommentResponse)
def create_comment(task_id: int, comment: schemas.CommentCreate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    new_comment = TaskComment(
        task_id=task_id,
        content=comment.content
    )
    db.add(new_comment)
    db.commit()
    db.refresh(new_comment)
    return new_comment
