"""Remove verified legacy local-media URL columns.

Revision ID: 20260816_0008
Revises: 20260816_0007
"""

from alembic import op
import sqlalchemy as sa


revision = "20260816_0008"
down_revision = "20260816_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    remaining = bind.execute(
        sa.text(
            "SELECT "
            "(SELECT count(*) FROM users WHERE avatar_url IS NOT NULL) + "
            "(SELECT count(*) FROM posts WHERE image_url IS NOT NULL) + "
            "(SELECT count(*) FROM messages WHERE image_url IS NOT NULL)"
        )
    ).scalar_one()
    if remaining:
        raise RuntimeError(
            "Legacy media URLs remain. Run `python -m app.cli media import --dry-run` and then the import before upgrading."
        )
    op.drop_constraint("ck_messages_content_or_image", "messages", type_="check")
    op.drop_column("messages", "image_url")
    op.create_check_constraint(
        "ck_messages_content_or_image",
        "messages",
        "length(trim(content)) > 0 OR image_media_id IS NOT NULL",
    )
    op.drop_column("posts", "image_url")
    op.drop_column("users", "avatar_url")


def downgrade() -> None:
    op.add_column("users", sa.Column("avatar_url", sa.String(length=512), nullable=True))
    op.add_column("posts", sa.Column("image_url", sa.String(length=512), nullable=True))
    op.drop_constraint("ck_messages_content_or_image", "messages", type_="check")
    op.add_column("messages", sa.Column("image_url", sa.String(length=512), nullable=True))
    op.create_check_constraint(
        "ck_messages_content_or_image",
        "messages",
        "length(trim(content)) > 0 OR image_media_id IS NOT NULL OR image_url IS NOT NULL",
    )
