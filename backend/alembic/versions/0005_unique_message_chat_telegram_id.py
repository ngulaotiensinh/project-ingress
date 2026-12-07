"""enforce unique (chat_id, telegram_id) on messages

Deduplicate any pre-existing (chat_id, telegram_id) rows by keeping MIN(id) and
re-pointing child foreign keys in tasks, comments, and attachments before adding
the unique constraint uq_messages_chat_id_telegram_id.

Revision ID: 0005_unique_message_chat_telegram_id
Revises: 0004_message_ai_processed_at
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_unique_message_chat_telegram_id"
down_revision: Union[str, None] = "0004_message_ai_processed_at"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT_NAME = "uq_messages_chat_id_telegram_id"
_CHILD_TABLES = ("tasks", "comments", "attachments")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    dup_groups = bind.execute(
        sa.text(
            "SELECT chat_id, telegram_id, MIN(id) AS keep_id "
            "FROM messages "
            "WHERE chat_id IS NOT NULL AND telegram_id IS NOT NULL "
            "GROUP BY chat_id, telegram_id "
            "HAVING COUNT(*) > 1"
        )
    ).fetchall()

    for chat_id, telegram_id, keep_id in dup_groups:
        dup_ids = [
            row[0]
            for row in bind.execute(
                sa.text(
                    "SELECT id FROM messages "
                    "WHERE chat_id = :chat_id AND telegram_id = :telegram_id AND id != :keep_id"
                ),
                {"chat_id": chat_id, "telegram_id": telegram_id, "keep_id": keep_id},
            ).fetchall()
        ]
        for dup_id in dup_ids:
            for child_table in _CHILD_TABLES:
                if child_table in existing_tables:
                    bind.execute(
                        sa.text(
                            f"UPDATE {child_table} SET message_id = :keep_id WHERE message_id = :dup_id"
                        ),
                        {"keep_id": keep_id, "dup_id": dup_id},
                    )
            bind.execute(
                sa.text("DELETE FROM messages WHERE id = :dup_id"),
                {"dup_id": dup_id},
            )

    existing_uqs = {uc["name"] for uc in inspector.get_unique_constraints("messages")}
    if _CONSTRAINT_NAME not in existing_uqs:
        with op.batch_alter_table("messages") as batch:
            batch.create_unique_constraint(_CONSTRAINT_NAME, ["chat_id", "telegram_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_uqs = {uc["name"] for uc in inspector.get_unique_constraints("messages")}
    if _CONSTRAINT_NAME in existing_uqs:
        with op.batch_alter_table("messages") as batch:
            batch.drop_constraint(_CONSTRAINT_NAME, type_="unique")
