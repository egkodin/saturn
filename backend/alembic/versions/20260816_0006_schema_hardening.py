"""Harden integrity, indexes, and idempotency fields.

Revision ID: 20260816_0006
Revises: 20260510_0005
"""

from alembic import op
import sqlalchemy as sa


revision = "20260816_0006"
down_revision = "20260510_0005"
branch_labels = None
depends_on = None


def _replace_fk(table: str, column: str, referred_table: str, ondelete: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for foreign_key in sa.inspect(bind).get_foreign_keys(table):
        if foreign_key.get("constrained_columns") == [column]:
            if foreign_key.get("name"):
                op.drop_constraint(foreign_key["name"], table, type_="foreignkey")
            break
    op.create_foreign_key(
        f"fk_{table}_{column}_{referred_table}",
        table,
        referred_table,
        [column],
        ["id"],
        ondelete=ondelete,
    )


def upgrade() -> None:
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "collab_sessions",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("messages", sa.Column("client_id", sa.String(length=36), nullable=True))
    op.add_column("notifications", sa.Column("dedupe_key", sa.String(length=255), nullable=True))

    bind = op.get_bind()
    invalid_reputations = bind.execute(
        sa.text("SELECT count(*) FROM users WHERE reputation < 0")
    ).scalar_one()
    invalid_contributions = bind.execute(
        sa.text(
            "SELECT count(*) FROM posts "
            "WHERE (human_contribution IS NULL) <> (ai_contribution IS NULL) "
            "OR human_contribution NOT BETWEEN 0 AND 100 "
            "OR ai_contribution NOT BETWEEN 0 AND 100 "
            "OR human_contribution + ai_contribution <> 100"
        )
    ).scalar_one()
    duplicate_participants = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            "SELECT 1 FROM collab_participants "
            "GROUP BY session_id, user_id HAVING count(*) > 1"
            ") AS duplicates"
        )
    ).scalar_one()
    if invalid_reputations or invalid_contributions or duplicate_participants:
        raise RuntimeError(
            "Schema hardening found invalid existing data: "
            f"negative reputations={invalid_reputations}, "
            f"invalid post contributions={invalid_contributions}, "
            f"duplicate collaboration participants={duplicate_participants}. "
            "Back up the database and resolve these rows explicitly before retrying."
        )

    op.drop_column("users", "tokens")
    op.drop_column("posts", "likes")
    op.drop_column("messages", "is_read")

    op.create_check_constraint("ck_users_reputation_nonnegative", "users", "reputation >= 0")
    op.create_check_constraint(
        "ck_posts_contribution_percentages",
        "posts",
        "(human_contribution IS NULL AND ai_contribution IS NULL) OR "
        "(human_contribution BETWEEN 0 AND 100 AND ai_contribution BETWEEN 0 AND 100 "
        "AND human_contribution + ai_contribution = 100)",
    )
    op.create_check_constraint(
        "ck_collab_sessions_revision_nonnegative", "collab_sessions", "revision >= 0"
    )
    op.create_check_constraint(
        "ck_collab_sessions_content_length", "collab_sessions", "length(content) <= 20000"
    )
    op.create_check_constraint(
        "ck_collab_messages_role", "collab_messages", "role IN ('user', 'assistant', 'system')"
    )
    op.create_check_constraint(
        "ck_collab_versions_source",
        "collab_document_versions",
        "source IN ('manual', 'autosave', 'ai', 'rollback')",
    )
    op.create_unique_constraint(
        "uq_collab_participants_session_user",
        "collab_participants",
        ["session_id", "user_id"],
    )
    op.create_unique_constraint(
        "uq_messages_sender_client", "messages", ["sender_id", "client_id"]
    )
    op.create_unique_constraint(
        "uq_notifications_user_dedupe", "notifications", ["user_id", "dedupe_key"]
    )

    _replace_fk("chat_room_members", "room_id", "chat_rooms", "CASCADE")
    _replace_fk("chat_room_members", "user_id", "users", "CASCADE")
    _replace_fk("messages", "room_id", "chat_rooms", "CASCADE")
    _replace_fk("message_deletions", "user_id", "users", "CASCADE")
    _replace_fk("moderation_actions", "admin_id", "users", "RESTRICT")
    _replace_fk("moderation_actions", "target_user_id", "users", "SET NULL")

    op.create_index("ix_posts_feed", "posts", ["is_published", "created_at", "id"])
    op.create_index("ix_posts_author_feed", "posts", ["author_id", "is_published", "created_at", "id"])
    op.create_index("ix_comments_post_created", "comments", ["post_id", "created_at", "id"])
    op.create_index("ix_messages_room_created", "messages", ["room_id", "created_at", "id"])
    op.create_index("ix_chat_members_user_room", "chat_room_members", ["user_id", "room_id"])
    op.create_index("ix_notifications_user_read_created", "notifications", ["user_id", "is_read", "created_at", "id"])
    op.create_index("ix_collab_sessions_owner_updated", "collab_sessions", ["owner_id", "updated_at", "id"])
    op.create_index("ix_collab_participants_user_session", "collab_participants", ["user_id", "session_id"])
    op.create_index("ix_collab_messages_session_created", "collab_messages", ["session_id", "created_at", "id"])
    op.create_index("ix_collab_versions_session_created", "collab_document_versions", ["session_id", "created_at", "id"])
    op.create_index("ix_moderation_actions_created", "moderation_actions", ["created_at", "id"])
    op.create_index("ix_moderation_actions_target_user", "moderation_actions", ["target_user_id", "created_at", "id"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.create_index(
            "ix_users_username_trgm",
            "users",
            ["username"],
            postgresql_using="gin",
            postgresql_ops={"username": "gin_trgm_ops"},
        )
        op.create_index(
            "ix_users_display_name_trgm",
            "users",
            ["display_name"],
            postgresql_using="gin",
            postgresql_ops={"display_name": "gin_trgm_ops"},
        )
        op.create_index(
            "ix_posts_title_trgm",
            "posts",
            ["title"],
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        )
        op.create_index(
            "ix_posts_content_trgm",
            "posts",
            ["content"],
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for name, table in (
            ("ix_posts_content_trgm", "posts"),
            ("ix_posts_title_trgm", "posts"),
            ("ix_users_display_name_trgm", "users"),
            ("ix_users_username_trgm", "users"),
        ):
            op.drop_index(name, table_name=table)

    for name, table in (
        ("ix_moderation_actions_target_user", "moderation_actions"),
        ("ix_moderation_actions_created", "moderation_actions"),
        ("ix_collab_versions_session_created", "collab_document_versions"),
        ("ix_collab_messages_session_created", "collab_messages"),
        ("ix_collab_participants_user_session", "collab_participants"),
        ("ix_collab_sessions_owner_updated", "collab_sessions"),
        ("ix_notifications_user_read_created", "notifications"),
        ("ix_chat_members_user_room", "chat_room_members"),
        ("ix_messages_room_created", "messages"),
        ("ix_comments_post_created", "comments"),
        ("ix_posts_author_feed", "posts"),
        ("ix_posts_feed", "posts"),
    ):
        op.drop_index(name, table_name=table)

    op.drop_constraint("uq_notifications_user_dedupe", "notifications", type_="unique")
    op.drop_constraint("uq_messages_sender_client", "messages", type_="unique")
    op.drop_constraint("uq_collab_participants_session_user", "collab_participants", type_="unique")
    op.drop_constraint("ck_collab_versions_source", "collab_document_versions", type_="check")
    op.drop_constraint("ck_collab_messages_role", "collab_messages", type_="check")
    op.drop_constraint("ck_collab_sessions_content_length", "collab_sessions", type_="check")
    op.drop_constraint("ck_collab_sessions_revision_nonnegative", "collab_sessions", type_="check")
    op.drop_constraint("ck_posts_contribution_percentages", "posts", type_="check")
    op.drop_constraint("ck_users_reputation_nonnegative", "users", type_="check")

    op.add_column("messages", sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("posts", sa.Column("likes", sa.Integer(), nullable=False, server_default="0"))
    op.execute("UPDATE posts SET likes = (SELECT count(*) FROM post_likes WHERE post_likes.post_id = posts.id)")
    op.add_column("users", sa.Column("tokens", sa.Integer(), nullable=False, server_default="100"))
    op.drop_column("notifications", "dedupe_key")
    op.drop_column("messages", "client_id")
    op.drop_column("collab_sessions", "revision")
    op.drop_column("users", "deleted_at")
