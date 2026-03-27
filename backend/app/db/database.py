import asyncio
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text

from app.core.config import settings


class Base(DeclarativeBase):
    pass


def _build_url() -> str:
    print(
        "[Saturn] DB:",
        settings.database_url.replace(settings.POSTGRES_PASSWORD, "***")
        if settings.POSTGRES_PASSWORD and settings.POSTGRES_PASSWORD in settings.database_url
        else settings.database_url,
        flush=True,
    )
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
    from app.models import user, post, message, collab  # noqa

    for attempt in range(1, 16):
        try:
            print(f"[Saturn] Connecting (attempt {attempt}/15)...", flush=True)
            engine = get_engine()
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                await conn.execute(
                    text("UPDATE users SET account_type = 'human' WHERE account_type::text = 'hybrid'")
                )
            print("[Saturn] ✓ DB connected and tables created!", flush=True)
            return
        except Exception as e:
            print(f"[Saturn] Not ready: {e}", flush=True)
            if attempt == 15:
                raise
            await asyncio.sleep(4)
