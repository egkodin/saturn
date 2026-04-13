"""Add chat message deletion state.

Revision ID: 20260413_0003
Revises: 20260413_0002
Create Date: 2026-04-13
"""

from alembic import op
import sqlalchemy as sa


revision = "20260413_0003"
down_revision = "20260413_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "messages" in tables:
        columns = {column["name"] for column in inspector.get_columns("messages")}
        if "deleted_for_all_at" not in columns:
            op.add_column("messages", sa.Column("deleted_for_all_at", sa.DateTime(timezone=True), nullable=True))

    if "message_deletions" not in tables:
        op.create_table(
            "message_deletions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("message_id", "user_id", name="uq_message_deletions_message_user"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "message_deletions" in tables:
        op.drop_table("message_deletions")

    if "messages" in tables:
        columns = {column["name"] for column in inspector.get_columns("messages")}
        if "deleted_for_all_at" in columns:
            op.drop_column("messages", "deleted_for_all_at")
