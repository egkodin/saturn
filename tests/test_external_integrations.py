import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.services.realtime import RedisRealtimeBroker
from app.services.storage import S3ObjectStorage


@pytest.mark.skipif(not os.getenv("POSTGRES_TEST_URL"), reason="PostgreSQL integration is not configured")
async def test_postgres_migrations_constraints_indexes_and_room_cascade():
    engine = create_async_engine(os.environ["POSTGRES_TEST_URL"])
    expected_indexes = {
        "ix_posts_feed",
        "ix_posts_author_feed",
        "ix_comments_post_created",
        "ix_messages_room_created",
        "ix_notifications_user_read_created",
        "ix_collab_versions_session_created",
        "ix_users_username_trgm",
        "ix_posts_content_trgm",
        "ix_media_cleanup",
    }
    expected_constraints = {
        "ck_users_reputation_nonnegative",
        "ck_posts_contribution_percentages",
        "uq_collab_participants_session_user",
        "uq_messages_sender_client",
        "uq_notifications_user_dedupe",
        "uq_users_avatar_media_id",
        "uq_posts_image_media_id",
        "uq_messages_image_media_id",
    }
    try:
        async with engine.connect() as connection:
            assert (
                await connection.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one() == "20260816_0009"
            assert (
                await connection.execute(
                    text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')")
                )
            ).scalar_one()
            indexes = set(
                (
                    await connection.execute(
                        text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")
                    )
                ).scalars()
            )
            constraints = set(
                (
                    await connection.execute(
                        text(
                            "SELECT conname FROM pg_constraint "
                            "WHERE connamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
                        )
                    )
                ).scalars()
            )
            assert expected_indexes <= indexes
            assert expected_constraints <= constraints

            await connection.rollback()
            transaction = await connection.begin()
            suffix = uuid4().hex
            user_id = (
                await connection.execute(
                    text(
                        "INSERT INTO users "
                        "(username, email, hashed_password, created_at, updated_at) "
                        "VALUES (:username, :email, 'test', now(), now()) RETURNING id"
                    ),
                    {"username": f"cascade_{suffix}", "email": f"cascade-{suffix}@example.com"},
                )
            ).scalar_one()
            room_id = (
                await connection.execute(
                    text("INSERT INTO chat_rooms (name, created_at) VALUES ('cascade', now()) RETURNING id")
                )
            ).scalar_one()
            await connection.execute(
                text(
                    "INSERT INTO chat_room_members (room_id, user_id, joined_at) "
                    "VALUES (:room_id, :user_id, now())"
                ),
                {"room_id": room_id, "user_id": user_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO messages (room_id, sender_id, content, created_at) "
                    "VALUES (:room_id, :user_id, 'cascade', now())"
                ),
                {"room_id": room_id, "user_id": user_id},
            )
            await connection.execute(
                text("DELETE FROM chat_rooms WHERE id = :room_id"), {"room_id": room_id}
            )
            assert (
                await connection.execute(
                    text("SELECT count(*) FROM messages WHERE room_id = :room_id"),
                    {"room_id": room_id},
                )
            ).scalar_one() == 0
            assert (
                await connection.execute(
                    text("SELECT count(*) FROM chat_room_members WHERE room_id = :room_id"),
                    {"room_id": room_id},
                )
            ).scalar_one() == 0
            await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.skipif(not os.getenv("REDIS_INTEGRATION_URL"), reason="Redis integration is not configured")
async def test_redis_pubsub_delivers_between_brokers_and_shares_connection_limit(monkeypatch):
    first = RedisRealtimeBroker(os.environ["REDIS_INTEGRATION_URL"])
    second = RedisRealtimeBroker(os.environ["REDIS_INTEGRATION_URL"])
    received = asyncio.Event()
    remote_events = []

    async def first_handler(_event):
        return None

    async def second_handler(event):
        remote_events.append(event)
        received.set()

    monkeypatch.setattr(settings, "WS_MAX_CONNECTIONS_PER_USER", 1)
    try:
        await first.start(first_handler)
        await second.start(second_handler)
        await first.publish({"type": "message.created", "room_id": 7, "message": {"id": 1}})
        await asyncio.wait_for(received.wait(), timeout=5)
        assert remote_events[0]["room_id"] == 7
        assert remote_events[0]["source_instance"] == first.instance_id

        assert await first.acquire_connection(9001, "first")
        assert not await second.acquire_connection(9001, "second")
        await first.release_connection(9001, "first")
        assert await second.acquire_connection(9001, "second")
        await second.release_connection(9001, "second")
    finally:
        await first.close()
        await second.close()


@pytest.mark.skipif(not os.getenv("S3_INTEGRATION"), reason="S3 integration is not configured")
async def test_private_s3_round_trip():
    storage = S3ObjectStorage()
    key = f"integration/{uuid4().hex}.txt"
    try:
        assert await storage.ready()
        await storage.put(key, b"private saturn media", "text/plain")
        stored = await storage.stream(key)
        payload = b"".join([chunk async for chunk in stored.body])
        assert payload == b"private saturn media"
        assert stored.content_type == "text/plain"
        await storage.delete(key)
    finally:
        await storage.close()
