"""Add private media object lifecycle.

Revision ID: 20260816_0007
Revises: 20260816_0006
"""

from alembic import op
import sqlalchemy as sa


revision = "20260816_0007"
down_revision = "20260816_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_objects",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("s3_key", sa.String(length=512), nullable=False, unique=True),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attachment_metadata", sa.JSON(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delete_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('avatar', 'post', 'chat')", name="ck_media_objects_kind"),
        sa.CheckConstraint(
            "status IN ('pending', 'ready', 'delete_pending', 'deleted', 'failed')",
            name="ck_media_objects_status",
        ),
        sa.CheckConstraint("size_bytes >= 0", name="ck_media_objects_size_nonnegative"),
    )
    op.create_index("ix_media_owner_status", "media_objects", ["owner_id", "status", "created_at"])
    op.create_index("ix_media_cleanup", "media_objects", ["status", "next_attempt_at", "created_at"])

    op.add_column("users", sa.Column("avatar_media_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_users_avatar_media_id_media_objects",
        "users",
        "media_objects",
        ["avatar_media_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("posts", sa.Column("image_media_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_posts_image_media_id_media_objects",
        "posts",
        "media_objects",
        ["image_media_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("messages", sa.Column("image_media_id", sa.String(length=36), nullable=True))
    op.create_foreign_key(
        "fk_messages_image_media_id_media_objects",
        "messages",
        "media_objects",
        ["image_media_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_messages_content_or_image",
        "messages",
        "length(trim(content)) > 0 OR image_media_id IS NOT NULL OR image_url IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_messages_content_or_image", "messages", type_="check")
    op.drop_constraint("fk_messages_image_media_id_media_objects", "messages", type_="foreignkey")
    op.drop_column("messages", "image_media_id")
    op.drop_constraint("fk_posts_image_media_id_media_objects", "posts", type_="foreignkey")
    op.drop_column("posts", "image_media_id")
    op.drop_constraint("fk_users_avatar_media_id_media_objects", "users", type_="foreignkey")
    op.drop_column("users", "avatar_media_id")
    op.drop_index("ix_media_cleanup", table_name="media_objects")
    op.drop_index("ix_media_owner_status", table_name="media_objects")
    op.drop_table("media_objects")
