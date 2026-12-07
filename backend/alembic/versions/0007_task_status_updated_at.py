"""add status_updated_at column to tasks for latest-event-wins status updates

Revision ID: 0007_task_status_updated_at
Revises: 0006_ai_monthly_spend
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_task_status_updated_at"
down_revision: Union[str, None] = "0006_ai_monthly_spend"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_NAME = "tasks"
_COLUMN_NAME = "status_updated_at"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _TABLE_NAME not in set(inspector.get_table_names()):
        return
    existing_cols = {c["name"] for c in inspector.get_columns(_TABLE_NAME)}
    if _COLUMN_NAME not in existing_cols:
        op.add_column(_TABLE_NAME, sa.Column(_COLUMN_NAME, sa.DateTime(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _TABLE_NAME not in set(inspector.get_table_names()):
        return
    existing_cols = {c["name"] for c in inspector.get_columns(_TABLE_NAME)}
    if _COLUMN_NAME in existing_cols:
        with op.batch_alter_table(_TABLE_NAME) as batch_op:
            batch_op.drop_column(_COLUMN_NAME)
