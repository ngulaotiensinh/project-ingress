from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from typing import List

import schemas
import database
from database import Task, TaskComment
from shared.db_utils import get_db_session as get_db
from services.auth_service import validate_user

router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

# Auth Dependency
def get_current_user(request: Request):
    user = validate_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user

# We can also check role if needed:
def get_current_admin(request: Request):
    user = validate_user(request)
    if not user or user.get('role') != 'ADMIN':
        raise HTTPException(status_code=403, detail="Forbidden")
    return user


@router.get("/", response_model=List[schemas.TaskResponse])
def read_tasks(skip: int = 0, limit: int = 100, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    tasks = db.query(Task).order_by(Task.created_at.desc()).offset(skip).limit(limit).all()
    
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
            "chat_id": t.chat_id,
            "sender": t.message.sender if t.message else (t.sender or "Unknown"),
            "message_id": t.message_id,
            "due_date": t.due_date,
            "assignee": t.assignee,
            "comments": all_comments,
            "chat_title": t.message.chat_title if t.message else "Unknown"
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

@router.put("/{task_id}/status", response_model=schemas.TaskResponse)
def update_task_status(task_id: int, status: str, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    task.status = status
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
