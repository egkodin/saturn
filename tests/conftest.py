import os
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SECRET_KEY", "test-secret-key-should-be-long-and-random-12345")
os.environ.setdefault("FRONTEND_URL", "http://testserver")

from app.db.database import Base, get_db
from app.main import app
from app.models import collab, media, message, moderation, notification, post, user  # noqa: F401
from app.services.security_state import MemorySecurityState
from app.services.realtime import MemoryRealtimeBroker
from app.services.storage import MemoryObjectStorage


@pytest.fixture
async def test_app(tmp_path: Path):
    db_path = tmp_path / "test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
    session_local = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def override_get_db():
        async with session_local() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    original_security_state = getattr(app.state, "security_state", None)
    original_session_local = getattr(app.state, "session_local", None)
    original_storage = getattr(app.state, "storage", None)
    original_realtime = getattr(app.state, "realtime", None)
    app.state.security_state = MemorySecurityState()
    app.state.storage = MemoryObjectStorage()
    app.state.realtime = MemoryRealtimeBroker()
    await app.state.realtime.start(__import__("app.routers.chat", fromlist=["manager"]).manager.handle_event)
    app.state.session_local = session_local
    try:
        yield app
    finally:
        app.dependency_overrides.clear()
        await app.state.security_state.close()
        await app.state.storage.close()
        await app.state.realtime.close()
        if original_security_state is not None:
            app.state.security_state = original_security_state
        else:
            delattr(app.state, "security_state")
        if original_session_local is not None:
            app.state.session_local = original_session_local
        else:
            delattr(app.state, "session_local")
        if original_storage is not None:
            app.state.storage = original_storage
        else:
            delattr(app.state, "storage")
        if original_realtime is not None:
            app.state.realtime = original_realtime
        else:
            delattr(app.state, "realtime")
        await engine.dispose()


@pytest.fixture
async def client(test_app):
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
    ) as ac:
        yield ac
