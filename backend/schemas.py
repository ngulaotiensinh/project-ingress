from enum import Enum
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    DONE = "DONE"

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

class AttachmentResponse(BaseModel):
    id: int
    message_id: int
    file_name: str
    mime_type: Optional[str] = None
    file_size: Optional[int] = None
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
    status_updated_at: Optional[datetime] = None
    comments: List[CommentResponse] = []
    attachments: List[AttachmentResponse] = []

    class Config:
        from_attributes = True


class ContextMessageResponse(BaseModel):
    id: int
    telegram_id: Optional[int] = None
    sender: Optional[str] = None
    content: Optional[str] = None
    created_at: datetime
    is_source: bool = False
    attachments: List[AttachmentResponse] = []


class TaskContextResponse(BaseModel):
    task_id: int
    chat_id: Optional[int] = None
    chat_title: Optional[str] = None
    source_message_id: Optional[int] = None
    messages: List[ContextMessageResponse] = []


class FileItemResponse(BaseModel):
    id: int
    message_id: int
    file_name: str
    mime_type: Optional[str] = None
    file_size: Optional[int] = None
    created_at: datetime
    chat_id: Optional[int] = None
    chat_title: Optional[str] = None
    sender: Optional[str] = None
    message_content: Optional[str] = None


class GroupResponse(BaseModel):
    chat_id: int
    chat_title: Optional[str]
    task_count: int
    pending_count: int
