from sqlalchemy import BigInteger, Column, Float, Integer, String, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
import datetime
import logging
import os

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
    __table_args__ = (
        UniqueConstraint("chat_id", "telegram_id", name="uq_messages_chat_id_telegram_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(Integer, index=True)
    # Supergroup/channel ids look like -100xxxxxxxxxx: past int4 range.
    chat_id = Column(BigInteger)
    chat_title = Column(String, nullable=True)
    content = Column(Text)
    sender = Column(String)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    ai_processed_at = Column(DateTime, nullable=True, index=True)

    tasks = relationship("Task", back_populates="message")
    comments = relationship("TaskComment", back_populates="message")
    attachments = relationship("MessageAttachment", back_populates="message", cascade="all, delete-orphan")


class MessageAttachment(Base):
    __tablename__ = "attachments"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=False, index=True)
    file_name = Column(String(512), nullable=False)
    mime_type = Column(String(255), nullable=True)
    file_size = Column(BigInteger, nullable=True)
    stored_path = Column(String(1024), nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    message = relationship("TelegramMessage", back_populates="attachments")

class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, index=True)
    description = Column(Text)
    status = Column(String, default="PENDING")
    
    due_date = Column(String, nullable=True)
    assignee = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    status_updated_at = Column(DateTime, nullable=True)
    
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=True)
    original_message_id = Column(Integer, nullable=True)
    chat_id = Column(BigInteger, nullable=True)
    sender = Column(String, nullable=True)

    message = relationship("TelegramMessage", back_populates="tasks")
    comments = relationship("TaskComment", back_populates="task", cascade="all, delete-orphan")

    def apply_status_event(self, new_status: str, event_time: datetime.datetime) -> bool:
        """Apply a status change only if its UTC event time is strictly later than status_updated_at (AD-11)."""
        if event_time.tzinfo is not None:
            normalized = event_time.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        else:
            normalized = event_time

        current = self.status_updated_at
        if current is not None and current.tzinfo is not None:
            current = current.astimezone(datetime.timezone.utc).replace(tzinfo=None)

        if current is not None and normalized <= current:
            return False

        self.status = new_status
        self.status_updated_at = normalized
        return True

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


class AIMonthlySpend(Base):
    """Tracks UTC monthly cloud AI token usage, estimated USD cost, and cap alert state."""
    __tablename__ = "ai_monthly_spend"

    year_month = Column(String(7), primary_key=True)  # UTC YYYY-MM
    input_tokens = Column(BigInteger, default=0, nullable=False)
    output_tokens = Column(BigInteger, default=0, nullable=False)
    estimated_cost_usd = Column(Float, default=0.0, nullable=False)
    cap_alert_sent_at = Column(DateTime, nullable=True)
    updated_at = Column(
        DateTime,
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
        nullable=False,
    )


def seed_owner_user(session_factory=SessionLocal):
    """Seed the configured owner as ADMIN only when the users table is empty (E04-REQ-08)."""
    owner_email = (os.getenv("OWNER_EMAIL") or os.getenv("ADMIN_EMAIL") or "").strip()

    session = session_factory()
    try:
        if session.query(User).count() == 0:
            if not owner_email:
                logging.warning("The users table is empty and OWNER_EMAIL is unset: nobody can sign in.")
                return
            owner_name = (os.getenv("OWNER_NAME") or os.getenv("ADMIN_NAME") or "Owner").strip() or "Owner"
            session.add(User(
                email=owner_email,
                full_name=owner_name,
                role="ADMIN",
            ))
            session.commit()
    finally:
        session.close()


def run_migrations():
    """Run Alembic migrations to head (E04-REQ-17)."""
    from alembic import command
    from alembic.config import Config

    backend_dir = os.path.dirname(os.path.abspath(__file__))
    alembic_ini = os.path.join(backend_dir, "alembic.ini")
    cfg = Config(alembic_ini)
    cfg.set_main_option("script_location", os.path.join(backend_dir, "alembic"))
    cfg.attributes["skip_logging_config"] = True
    try:
        command.upgrade(cfg, "head")
    except Exception:
        logging.exception("Database migration failed.")
        raise


def init_db():
    Base.metadata.create_all(bind=engine)
    seed_owner_user()
