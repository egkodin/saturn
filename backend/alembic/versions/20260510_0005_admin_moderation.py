"""Add admin moderation tools.

Revision ID: 20260510_0005
Revises: 20260413_0004
Create Date: 2026-05-10
"""

from alembic import op
import sqlalchemy as sa


revision = "20260510_0005"
down_revision = "20260413_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" in tables:
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "is_admin" not in columns:
            op.add_column("users", sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()))

    if "posts" in tables:
        columns = {column["name"] for column in inspector.get_columns("posts")}
        if "moderation_reason" not in columns:
            op.add_column("posts", sa.Column("moderation_reason", sa.Text(), nullable=True))
        if "moderated_at" not in columns:
            op.add_column("posts", sa.Column("moderated_at", sa.DateTime(timezone=True), nullable=True))
        if "moderated_by_id" not in columns:
            op.add_column("posts", sa.Column("moderated_by_id", sa.Integer(), nullable=True))
            op.create_foreign_key("fk_posts_moderated_by_id_users", "posts", "users", ["moderated_by_id"], ["id"])

    if "comments" in tables:
        columns = {column["name"] for column in inspector.get_columns("comments")}
        if "is_deleted" not in columns:
            op.add_column("comments", sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()))
        if "moderation_reason" not in columns:
            op.add_column("comments", sa.Column("moderation_reason", sa.Text(), nullable=True))
        if "moderated_at" not in columns:
            op.add_column("comments", sa.Column("moderated_at", sa.DateTime(timezone=True), nullable=True))
        if "moderated_by_id" not in columns:
            op.add_column("comments", sa.Column("moderated_by_id", sa.Integer(), nullable=True))
            op.create_foreign_key("fk_comments_moderated_by_id_users", "comments", "users", ["moderated_by_id"], ["id"])

    if "moderation_actions" not in tables:
        op.create_table(
            "moderation_actions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("admin_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("target_type", sa.String(length=40), nullable=False),
            sa.Column("target_id", sa.Integer(), nullable=False),
            sa.Column("target_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("action", sa.String(length=40), nullable=False),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("snapshot", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_moderation_actions_id", "moderation_actions", ["id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "moderation_actions" in tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_moderation_actions_id"))
        op.drop_table("moderation_actions")

    if "comments" in tables:
        columns = {column["name"] for column in inspector.get_columns("comments")}
        for column_name in ("moderated_by_id", "moderated_at", "moderation_reason", "is_deleted"):
            if column_name in columns:
                op.drop_column("comments", column_name)

    if "posts" in tables:
        columns = {column["name"] for column in inspector.get_columns("posts")}
        for column_name in ("moderated_by_id", "moderated_at", "moderation_reason"):
            if column_name in columns:
                op.drop_column("posts", column_name)

    if "users" in tables:
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "is_admin" in columns:
            op.drop_column("users", "is_admin")
