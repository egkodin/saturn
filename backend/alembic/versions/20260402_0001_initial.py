"""initial schema

Revision ID: 20260402_0001
Revises:
Create Date: 2026-04-02 14:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260402_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


account_type_enum = postgresql.ENUM("human", "ai", "dao", name="accounttype", create_type=False)
notification_type_enum = postgresql.ENUM(
    "like",
    "comment",
    "chat",
    "system",
    name="notificationtype",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())
    account_type_enum.create(bind, checkfirst=True)
    notification_type_enum.create(bind, checkfirst=True)

    if "users" not in existing_tables:
        op.create_table(
            "users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("username", sa.String(length=50), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("hashed_password", sa.String(length=255), nullable=False),
            sa.Column("display_name", sa.String(length=100), nullable=True),
            sa.Column("bio", sa.Text(), nullable=True),
            sa.Column("avatar_url", sa.String(length=512), nullable=True),
            sa.Column("account_type", account_type_enum, nullable=False, server_default="human"),
            sa.Column("reputation", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("tokens", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_users_id", "users", ["id"])
        op.create_index("ix_users_username", "users", ["username"], unique=True)
        op.create_index("ix_users_email", "users", ["email"], unique=True)

    if "chat_rooms" not in existing_tables:
        op.create_table(
            "chat_rooms",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length=200), nullable=True),
            sa.Column("is_direct", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_chat_rooms_id", "chat_rooms", ["id"])

    if "collab_sessions" not in existing_tables:
        op.create_table(
            "collab_sessions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("title", sa.String(length=300), nullable=True),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("ai_model", sa.String(length=100), nullable=False),
            sa.Column("human_chars", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ai_chars", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_collab_sessions_id", "collab_sessions", ["id"])

    if "notifications" not in existing_tables:
        op.create_table(
            "notifications",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("type", notification_type_enum, nullable=False),
            sa.Column("title", sa.String(length=140), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("link", sa.String(length=255), nullable=True),
            sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_notifications_id", "notifications", ["id"])

    if "posts" not in existing_tables:
        op.create_table(
            "posts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("title", sa.String(length=300), nullable=True),
            sa.Column("image_url", sa.String(length=512), nullable=True),
            sa.Column("ai_assisted", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("human_contribution", sa.Integer(), nullable=True),
            sa.Column("ai_contribution", sa.Integer(), nullable=True),
            sa.Column("ai_model", sa.String(length=100), nullable=True),
            sa.Column("likes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_posts_id", "posts", ["id"])

    if "chat_room_members" not in existing_tables:
        op.create_table(
            "chat_room_members",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("room_id", sa.Integer(), sa.ForeignKey("chat_rooms.id"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("room_id", "user_id", name="uq_chat_room_members_room_user"),
        )

    if "collab_document_versions" not in existing_tables:
        op.create_table(
            "collab_document_versions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("collab_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("title", sa.String(length=300), nullable=True),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("source", sa.String(length=20), nullable=False, server_default="manual"),
            sa.Column("summary", sa.String(length=200), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "collab_messages" not in existing_tables:
        op.create_table(
            "collab_messages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("collab_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "collab_participants" not in existing_tables:
        op.create_table(
            "collab_participants",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("collab_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        )

    if "comments" not in existing_tables:
        op.create_table(
            "comments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_comments_id", "comments", ["id"])

    if "messages" not in existing_tables:
        op.create_table(
            "messages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("room_id", sa.Integer(), sa.ForeignKey("chat_rooms.id"), nullable=False),
            sa.Column("sender_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("image_url", sa.String(length=512), nullable=True),
            sa.Column("deleted_for_all_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_messages_id", "messages", ["id"])

    if "message_deletions" not in existing_tables:
        op.create_table(
            "message_deletions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("message_id", sa.Integer(), sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("message_id", "user_id", name="uq_message_deletions_message_user"),
        )

    if "post_likes" not in existing_tables:
        op.create_table(
            "post_likes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("post_id", sa.Integer(), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("post_id", "user_id", name="uq_post_likes_post_user"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing_tables = set(sa.inspect(bind).get_table_names())

    if "post_likes" in existing_tables:
        op.drop_table("post_likes")

    if "message_deletions" in existing_tables:
        op.drop_table("message_deletions")

    if "messages" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_messages_id"))
        op.drop_table("messages")

    if "comments" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_comments_id"))
        op.drop_table("comments")

    if "collab_participants" in existing_tables:
        op.drop_table("collab_participants")

    if "collab_messages" in existing_tables:
        op.drop_table("collab_messages")

    if "collab_document_versions" in existing_tables:
        op.drop_table("collab_document_versions")

    if "chat_room_members" in existing_tables:
        op.drop_table("chat_room_members")

    if "posts" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_posts_id"))
        op.drop_table("posts")

    if "notifications" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_notifications_id"))
        op.drop_table("notifications")

    if "collab_sessions" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_collab_sessions_id"))
        op.drop_table("collab_sessions")

    if "chat_rooms" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_chat_rooms_id"))
        op.drop_table("chat_rooms")

    if "users" in existing_tables:
        op.execute(sa.text("DROP INDEX IF EXISTS ix_users_email"))
        op.execute(sa.text("DROP INDEX IF EXISTS ix_users_username"))
        op.execute(sa.text("DROP INDEX IF EXISTS ix_users_id"))
        op.drop_table("users")

    notification_type_enum.drop(bind, checkfirst=True)
    account_type_enum.drop(bind, checkfirst=True)
