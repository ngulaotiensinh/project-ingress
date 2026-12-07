"""add attachments table for saved Telegram files

Revision ID: 0003_attachments
Revises: 0002_bigint_chat_ids
Create Date: 2026-12-04

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_attachments"
down_revision: Union[str, None] = "0002_bigint_chat_ids"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("attachments"):
        op.create_table(
            "attachments",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("message_id", sa.Integer(), nullable=False),
            sa.Column("file_name", sa.String(length=512), nullable=False),
            sa.Column("mime_type", sa.String(length=255), nullable=True),
            sa.Column("file_size", sa.BigInteger(), nullable=True),
            sa.Column("stored_path", sa.String(length=1024), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.ForeignKeyConstraint(["message_id"], ["messages.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_attachments_id"), "attachments", ["id"], unique=False)
        op.create_index(op.f("ix_attachments_message_id"), "attachments", ["message_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_attachments_message_id"), table_name="attachments")
    op.drop_index(op.f("ix_attachments_id"), table_name="attachments")
    op.drop_table("attachments")
