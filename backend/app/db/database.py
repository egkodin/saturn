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


_engine: Optional[AsyncEngine] = None
_SessionLocal: Optional[async_sessionmaker[AsyncSession]] = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            _build_url(),
            echo=settings.DEBUG,
            hide_parameters=True,
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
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


async def check_database_connection():
    for attempt in range(1, 16):
        try:
            logger.info("Connecting to database (attempt %s/15)", attempt)
            engine = get_engine()
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            logger.info("Database connection ready")
            return
        except Exception as e:
            logger.warning("Database not ready yet: %s", e)
            if attempt == 15:
                raise
            await asyncio.sleep(4)


async def database_is_ready() -> bool:
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def close_database() -> None:
    global _engine, _SessionLocal
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _SessionLocal = None
