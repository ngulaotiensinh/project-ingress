from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
import datetime

from shared.db_utils import engine, SessionLocal

Base = declarative_base()

class User(Base):
    """
    Mapping for existing public.users table.
    """
    __tablename__ = "users"
    email = Column(String(255), primary_key=True)
    full_name = Column(String(255), nullable=True)
    role = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)


class TelegramMessage(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(Integer, index=True)
    chat_id = Column(Integer)
    chat_title = Column(String, nullable=True)
    content = Column(Text)
    sender = Column(String)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    tasks = relationship("Task", back_populates="message")
    comments = relationship("TaskComment", back_populates="message")

class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True)
    description = Column(Text)
    status = Column(String, default="PENDING")
    
    due_date = Column(String, nullable=True)
    assignee = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=True)
    original_message_id = Column(Integer, nullable=True)
    chat_id = Column(Integer, nullable=True)
    sender = Column(String, nullable=True)

    message = relationship("TelegramMessage", back_populates="tasks")
    comments = relationship("TaskComment", back_populates="task", cascade="all, delete-orphan")

    @property
    def chat_title(self):
        return self.message.chat_title if self.message else "Unknown"


class TaskComment(Base):
    __tablename__ = "comments"

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=True)
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=True)
    content = Column(Text)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    task = relationship("Task", back_populates="comments")
    message = relationship("TelegramMessage", back_populates="comments")


def init_db():
    Base.metadata.create_all(bind=engine)
