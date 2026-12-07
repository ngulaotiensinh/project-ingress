"""add ai_processed_at to messages for conversation-session tracking

Revision ID: 0004_message_ai_processed_at
Revises: 0003_attachments
Create Date: 2026-12-05

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_message_ai_processed_at"
down_revision: Union[str, None] = "0003_attachments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("messages")}
    if "ai_processed_at" not in cols:
        op.add_column("messages", sa.Column("ai_processed_at", sa.DateTime(), nullable=True))
        op.create_index(op.f("ix_messages_ai_processed_at"), "messages", ["ai_processed_at"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_messages_ai_processed_at"), table_name="messages")
    op.drop_column("messages", "ai_processed_at")
