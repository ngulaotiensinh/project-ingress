from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime

class TaskBase(BaseModel):
    title: str
    description: Optional[str] = None
    status: Optional[str] = "PENDING"
    due_date: Optional[str] = None
    assignee: Optional[str] = None

class TaskCreate(TaskBase):
    original_message_id: Optional[int] = None
    chat_id: Optional[int] = None
    sender: Optional[str] = None

class CommentBase(BaseModel):
    content: str

class CommentCreate(CommentBase):
    pass

class CommentResponse(CommentBase):
    id: int
    task_id: Optional[int]
    message_id: Optional[int]
    created_at: datetime

    class Config:
        from_attributes = True

class TaskResponse(TaskBase):
    id: int
    created_at: datetime
    original_message_id: Optional[int]
    chat_id: Optional[int]
    sender: Optional[str]
    message_id: Optional[int]
    due_date: Optional[str]
    assignee: Optional[str]
    chat_title: Optional[str]
    message_time: Optional[datetime] = None
    comments: List[CommentResponse] = []

    class Config:
        from_attributes = True


class GroupResponse(BaseModel):
    chat_id: int
    chat_title: Optional[str]
    task_count: int
    pending_count: int
