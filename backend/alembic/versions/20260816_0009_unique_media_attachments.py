"""Prevent a media object from being attached more than once.

Revision ID: 20260816_0009
Revises: 20260816_0008
"""

from alembic import op
import sqlalchemy as sa


revision = "20260816_0009"
down_revision = "20260816_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    for table, column in (
        ("users", "avatar_media_id"),
        ("posts", "image_media_id"),
        ("messages", "image_media_id"),
    ):
        duplicates = bind.execute(
            sa.text(
                f"SELECT count(*) FROM (SELECT 1 FROM {table} "
                f"WHERE {column} IS NOT NULL GROUP BY {column} HAVING count(*) > 1) "
                "AS duplicate_media"
            )
        ).scalar_one()
        if duplicates:
            raise RuntimeError(
                f"{table}.{column} contains {duplicates} duplicated media attachments. "
                "Back up the database and detach duplicates before retrying."
            )
    op.create_unique_constraint(
        "uq_users_avatar_media_id", "users", ["avatar_media_id"]
    )
    op.create_unique_constraint(
        "uq_posts_image_media_id", "posts", ["image_media_id"]
    )
    op.create_unique_constraint(
        "uq_messages_image_media_id", "messages", ["image_media_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_messages_image_media_id", "messages", type_="unique")
    op.drop_constraint("uq_posts_image_media_id", "posts", type_="unique")
    op.drop_constraint("uq_users_avatar_media_id", "users", type_="unique")
