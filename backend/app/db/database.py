import asyncio
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings
from app.core.logging import get_logger


logger = get_logger(__name__)


class Base(DeclarativeBase):
    pass


def _build_url() -> str:
    safe_url = (
        settings.database_url.replace(settings.POSTGRES_PASSWORD, "***")
        if settings.POSTGRES_PASSWORD and settings.POSTGRES_PASSWORD in settings.database_url
        else settings.database_url
    )
    logger.info("Connecting to database %s", safe_url)
    return settings.database_url


# Глобальные переменные — заполняются в create_tables()
_engine: Optional[AsyncEngine] = None
_SessionLocal: Optional[async_sessionmaker[AsyncSession]] = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            _build_url(),
            echo=settings.DEBUG,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
        )
    return _engine


def get_session_local() -> async_sessionmaker[AsyncSession]:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = async_sessionmaker(
            get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _SessionLocal


async def get_db():
    async with get_session_local()() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def create_tables():
    from app.models import collab, message, moderation, notification, post, user  # noqa

    for attempt in range(1, 16):
        try:
            logger.info("Connecting to database (attempt %s/15)", attempt)
            engine = get_engine()
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                dialect = conn.engine.dialect.name
                if dialect == "postgresql":
                    await conn.execute(
                        text("UPDATE users SET account_type = 'human' WHERE account_type::text = 'hybrid'")
                    )
                    await conn.execute(
                        text("ALTER TABLE messages ADD COLUMN IF NOT EXISTS image_url VARCHAR(512)")
                    )
                    await conn.execute(
                        text("ALTER TABLE messages ADD COLUMN IF NOT EXISTS deleted_for_all_at TIMESTAMP WITH TIME ZONE")
                    )
                    await conn.execute(
                        text("ALTER TABLE posts ADD COLUMN IF NOT EXISTS image_url VARCHAR(512)")
                    )
                    await conn.execute(
                        text("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT false")
                    )
                    await conn.execute(
                        text("ALTER TABLE posts ADD COLUMN IF NOT EXISTS moderation_reason TEXT")
                    )
                    await conn.execute(
                        text("ALTER TABLE posts ADD COLUMN IF NOT EXISTS moderated_at TIMESTAMP WITH TIME ZONE")
                    )
                    await conn.execute(
                        text("ALTER TABLE posts ADD COLUMN IF NOT EXISTS moderated_by_id INTEGER REFERENCES users(id)")
                    )
                    await conn.execute(
                        text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT false")
                    )
                    await conn.execute(
                        text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS moderation_reason TEXT")
                    )
                    await conn.execute(
                        text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS moderated_at TIMESTAMP WITH TIME ZONE")
                    )
                    await conn.execute(
                        text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS moderated_by_id INTEGER REFERENCES users(id)")
                    )
                    await conn.execute(
                        text(
                            "CREATE TABLE IF NOT EXISTS moderation_actions ("
                            "id SERIAL PRIMARY KEY, "
                            "admin_id INTEGER NOT NULL REFERENCES users(id), "
                            "target_type VARCHAR(40) NOT NULL, "
                            "target_id INTEGER NOT NULL, "
                            "target_user_id INTEGER REFERENCES users(id), "
                            "action VARCHAR(40) NOT NULL, "
                            "reason TEXT NOT NULL, "
                            "snapshot TEXT, "
                            "created_at TIMESTAMP WITH TIME ZONE NOT NULL"
                            ")"
                        )
                    )
                    for username in settings.admin_usernames:
                        await conn.execute(
                            text("UPDATE users SET is_admin = true WHERE username = :username"),
                            {"username": username},
                        )
                    await conn.execute(
                        text(
                            "CREATE TABLE IF NOT EXISTS message_deletions ("
                            "id SERIAL PRIMARY KEY, "
                            "message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE, "
                            "user_id INTEGER NOT NULL REFERENCES users(id), "
                            "created_at TIMESTAMP WITH TIME ZONE NOT NULL, "
                            "CONSTRAINT uq_message_deletions_message_user UNIQUE (message_id, user_id)"
                            ")"
                        )
                    )
                await conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_post_likes_post_user_unique "
                        "ON post_likes (post_id, user_id)"
                    )
                )
                await conn.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_room_members_room_user_unique "
                        "ON chat_room_members (room_id, user_id)"
                    )
                )
            logger.info("Database connection ready")
            return
        except Exception as e:
            logger.warning("Database not ready yet: %s", e)
            if attempt == 15:
                raise
            await asyncio.sleep(4)
