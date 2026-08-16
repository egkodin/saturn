import asyncio
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select
from starlette.requests import Request

from app import cli
from app.core.config import settings
from app.core.pagination import decode_cursor
from app.main import internal_exception_handler
from app.models.collab import CollabSession
from app.models.media import MediaObject
from app.models.message import ChatRoomMember, Message
from app.models.notification import Notification, NotificationType
from app.models.post import Post
from app.models.user import User
from app.routers.chat import ConnectionManager, SocketConnection
from app.routers.collab import SYSTEM_PROMPT, _build_ai_messages
from app.schemas.chat import RoomMembersAdd, WebSocketMessageCreate
from app.services import ai
from app.services.ai import AIStreamEvent
from app.services.media import _decode_and_sanitize, cleanup_media_batch
from app.services.rate_limit import get_client_ip
from app.services.realtime import MemoryRealtimeBroker
from app.services.security_state import MemorySecurityState
from app.services.storage import StorageUnavailable


ORIGIN = "http://testserver"


def png_bytes(width: int = 2, height: int = 2) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (width, height), color=(40, 80, 120)).save(output, format="PNG")
    return output.getvalue()


async def csrf_headers(client: AsyncClient) -> dict[str, str]:
    response = await client.get("/api/auth/csrf")
    assert response.status_code == 200
    return {
        "Origin": ORIGIN,
        settings.CSRF_HEADER_NAME: client.cookies.get(settings.CSRF_COOKIE_NAME),
    }


async def register(client: AsyncClient, username: str, email: str):
    response = await client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": "password123"},
        headers=await csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    return response


async def test_refresh_rotation_is_atomic_and_reuse_revokes_family():
    state = MemorySecurityState()
    await state.set_refresh_family_current("family", "old", 300)

    results = await asyncio.gather(
        state.rotate_refresh_family("family", "old", "next-a", 300),
        state.rotate_refresh_family("family", "old", "next-b", 300),
    )

    assert sorted(results) == ["reuse", "rotated"]
    assert await state.is_refresh_family_revoked("family")
    assert await state.is_refresh_token_revoked("old")
    assert await state.rotate_refresh_family("family", "next-a", "later", 300) == "family_revoked"


def _request(peer: str, forwarded_for: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": [(b"x-forwarded-for", forwarded_for.encode())],
            "client": (peer, 1234),
            "server": ("testserver", 80),
        }
    )


def test_forwarded_ip_is_only_accepted_from_trusted_proxy(monkeypatch):
    monkeypatch.setattr(settings, "TRUSTED_PROXY_IPS", "10.0.0.0/8")
    assert get_client_ip(_request("203.0.113.10", "198.51.100.7")) == "203.0.113.10"
    assert get_client_ip(_request("10.0.0.8", "198.51.100.7, 203.0.113.10")) == "198.51.100.7"
    assert get_client_ip(_request("10.0.0.8", "not-an-ip")) == "10.0.0.8"


def test_oversized_pagination_cursor_is_rejected_before_decoding():
    with pytest.raises(HTTPException) as exc_info:
        decode_cursor("a" * 513)
    assert exc_info.value.status_code == 422


async def test_duplicate_registration_uses_conflict_error_envelope(client: AsyncClient):
    await register(client, "duplicate", "duplicate@example.com")
    response = await client.post(
        "/api/auth/register",
        json={"username": "duplicate", "email": "other@example.com", "password": "password123"},
        headers=await csrf_headers(client),
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert response.json()["request_id"] == response.headers["X-Request-ID"]


async def test_refresh_rejects_wrong_token_type_as_unauthenticated(client: AsyncClient):
    await register(client, "wrong_refresh_type", "wrong-refresh-type@example.com")
    access_token = client.cookies.get(settings.ACCESS_COOKIE_NAME)
    client.cookies.delete(settings.REFRESH_COOKIE_NAME)
    client.cookies.set(settings.REFRESH_COOKIE_NAME, access_token)

    response = await client.post("/api/auth/refresh", headers=await csrf_headers(client))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "authentication_required"


async def test_unhandled_exception_returns_error_envelope():
    request = _request("127.0.0.1", "127.0.0.1")
    request.state.request_id = "request-1"

    response = await internal_exception_handler(request, RuntimeError("private value"))

    assert response.status_code == 500
    assert json.loads(response.body) == {
        "error": {"code": "internal_error", "message": "Internal server error", "fields": []},
        "request_id": "request-1",
    }


async def test_like_put_and_delete_are_idempotent_and_reputation_is_symmetric(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as author:
        author_response = await register(author, "like_author", "like-author@example.com")
        author_id = author_response.json()["user"]["id"]
        post = await author.post(
            "/api/posts/",
            json={"title": "Idempotency", "content": "One like must count once."},
            headers=await csrf_headers(author),
        )
        post_id = post.json()["id"]

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as liker:
        await register(liker, "like_reader", "like-reader@example.com")
        first = await liker.put(f"/api/posts/{post_id}/like", headers=await csrf_headers(liker))
        second = await liker.put(f"/api/posts/{post_id}/like", headers=await csrf_headers(liker))
        assert first.json() == second.json() == {"liked": True, "likes": 1}

        removed = await liker.delete(f"/api/posts/{post_id}/like", headers=await csrf_headers(liker))
        repeated = await liker.delete(f"/api/posts/{post_id}/like", headers=await csrf_headers(liker))
        assert removed.json() == repeated.json() == {"liked": False, "likes": 0}

    async with test_app.state.session_local() as db:
        author_row = await db.get(User, author_id)
        assert author_row.reputation == 0


async def test_search_treats_like_wildcards_as_literal_text(client: AsyncClient):
    await register(client, "literalsearch", "literal-search@example.com")

    percent = await client.get("/api/search/?q=%25")
    underscore = await client.get("/api/search/?q=_")

    assert percent.status_code == underscore.status_code == 200
    assert percent.json()["users"] == percent.json()["posts"] == []
    assert underscore.json()["users"] == underscore.json()["posts"] == []


async def test_soft_delete_anonymizes_identity_and_preserves_public_authorship(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as owner, AsyncClient(
        transport=ASGITransport(app=test_app), base_url=ORIGIN
    ) as peer:
        owner_response = await register(owner, "delete_owner", "delete-owner@example.com")
        owner_id = owner_response.json()["user"]["id"]
        await register(peer, "delete_peer", "delete-peer@example.com")
        post = await owner.post(
            "/api/posts/",
            json={"title": "Keep this post", "content": "Public text remains available."},
            headers=await csrf_headers(owner),
        )
        post_id = post.json()["id"]
        session = await owner.post(
            "/api/collab/sessions",
            json={"title": "Private document"},
            headers=await csrf_headers(owner),
        )
        session_id = session.json()["id"]
        room = await owner.post(
            "/api/chat/rooms",
            json={"name": "Shared", "member_usernames": ["delete_peer"]},
            headers=await csrf_headers(owner),
        )
        room_id = room.json()["id"]

        async with test_app.state.session_local() as db:
            message = Message(room_id=room_id, sender_id=owner_id, content="Preserved chat text")
            db.add(message)
            db.add(
                Notification(
                    user_id=owner_id,
                    type=NotificationType.system,
                    title="Private notification",
                    body="Must be removed",
                )
            )
            await db.commit()
            message_id = message.id

        rejected = await owner.post(
            "/api/auth/me/deletion",
            json={"password": "wrong-password"},
            headers=await csrf_headers(owner),
        )
        assert rejected.status_code == 403

        deleted = await owner.post(
            "/api/auth/me/deletion",
            json={"password": "password123"},
            headers=await csrf_headers(owner),
        )
        assert deleted.status_code == 204
        assert (await owner.get("/api/auth/me")).status_code == 401

        feed = await peer.get("/api/posts/")
        kept = next(item for item in feed.json()["items"] if item["id"] == post_id)
        assert kept["author"]["username"].startswith("deleted-")
        assert kept["author"]["display_name"] == "Deleted user"

    async with test_app.state.session_local() as db:
        user = await db.get(User, owner_id)
        assert not user.is_active and not user.is_admin and user.deleted_at is not None
        assert user.email.endswith("@invalid.local") and user.bio is None
        assert await db.get(Post, post_id) is not None
        assert await db.get(Message, message_id) is not None
        assert await db.get(CollabSession, session_id) is None
        memberships = await db.execute(select(ChatRoomMember).where(ChatRoomMember.user_id == owner_id))
        assert memberships.scalars().all() == []
        notifications = await db.execute(select(Notification).where(Notification.user_id == owner_id))
        assert notifications.scalars().all() == []


async def test_admin_cli_is_idempotent_and_rejects_inactive_accounts(test_app, monkeypatch, capsys):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as client:
        response = await register(client, "cli_admin", "cli-admin@example.com")
        user_id = response.json()["user"]["id"]

    monkeypatch.setattr(cli, "get_session_local", lambda: test_app.state.session_local)
    await cli._set_admin("cli_admin", grant=True)
    await cli._set_admin("cli_admin", grant=True)
    assert "already an admin" in capsys.readouterr().out

    async with test_app.state.session_local() as db:
        user = await db.get(User, user_id)
        assert user.is_admin
        user.is_active = False
        await db.commit()

    with pytest.raises(SystemExit, match="inactive or deleted"):
        await cli._set_admin("cli_admin", grant=False)


def test_image_decoder_removes_metadata_and_rejects_unsafe_payloads(monkeypatch):
    original = io.BytesIO()
    image = Image.new("RGB", (3, 3), color="navy")
    exif = image.getexif()
    exif[0x010E] = "private metadata"
    image.save(original, format="JPEG", exif=exif)

    sanitized, content_type, extension, metadata = _decode_and_sanitize(
        original.getvalue() + b"<script>polyglot-tail</script>"
    )
    assert content_type == "image/jpeg" and extension == "jpg"
    assert metadata == {"width": 3, "height": 3, "format": "jpeg"}
    assert b"polyglot-tail" not in sanitized
    with Image.open(io.BytesIO(sanitized)) as decoded:
        assert not decoded.getexif()

    with pytest.raises(HTTPException, match="Invalid or unsafe image"):
        _decode_and_sanitize(b"not an image")

    monkeypatch.setattr(settings, "MAX_IMAGE_PIXELS", 1)
    with pytest.raises(HTTPException, match="25 megapixel"):
        _decode_and_sanitize(png_bytes())


async def test_media_is_private_until_attached_and_cannot_be_reused(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as owner, AsyncClient(
        transport=ASGITransport(app=test_app), base_url=ORIGIN
    ) as attacker:
        await register(owner, "media_owner", "media-owner@example.com")
        await register(attacker, "media_attacker", "media-attacker@example.com")
        upload = await owner.post(
            "/api/posts/images",
            files={"file": ("image.png", png_bytes(), "image/png")},
            headers=await csrf_headers(owner),
        )
        assert upload.status_code == 200
        media_id = upload.json()["media_id"]
        assert (await attacker.get(f"/api/media/{media_id}")).status_code == 404

        stolen = await attacker.post(
            "/api/posts/",
            json={"content": "Cannot steal media", "image_id": media_id},
            headers=await csrf_headers(attacker),
        )
        assert stolen.status_code == 403

        attached = await owner.post(
            "/api/posts/",
            json={"content": "Attached once", "image_id": media_id},
            headers=await csrf_headers(owner),
        )
        assert attached.status_code == 201
        public_media = await attacker.get(f"/api/media/{media_id}")
        assert public_media.status_code == 200
        assert public_media.headers["Content-Type"] == "image/png"

        reused = await owner.post(
            "/api/posts/",
            json={"content": "Second attachment", "image_id": media_id},
            headers=await csrf_headers(owner),
        )
        assert reused.status_code == 409


async def test_chat_media_created_before_join_is_not_exposed(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as owner, AsyncClient(
        transport=ASGITransport(app=test_app), base_url=ORIGIN
    ) as newcomer:
        owner_response = await register(owner, "history_owner", "history-owner@example.com")
        owner_id = owner_response.json()["user"]["id"]
        await register(newcomer, "history_new", "history-new@example.com")
        room = await owner.post(
            "/api/chat/rooms",
            json={"name": "Private history", "member_usernames": []},
            headers=await csrf_headers(owner),
        )
        room_id = room.json()["id"]
        upload = await owner.post(
            f"/api/chat/rooms/{room_id}/images",
            files={"file": ("before.png", png_bytes(), "image/png")},
            headers=await csrf_headers(owner),
        )
        media_id = upload.json()["media_id"]
        async with test_app.state.session_local() as db:
            db.add(
                Message(
                    room_id=room_id,
                    sender_id=owner_id,
                    content="Before join",
                    image_media_id=media_id,
                )
            )
            await db.commit()

        added = await owner.post(
            f"/api/chat/rooms/{room_id}/members",
            json={"usernames": ["history_new"]},
            headers=await csrf_headers(owner),
        )
        assert added.status_code == 200
        assert (await newcomer.get(f"/api/media/{media_id}")).status_code == 404


class FailingDeleteStorage:
    async def delete(self, key: str) -> None:
        raise StorageUnavailable("temporary")


async def test_media_cleanup_retries_transient_storage_failures(test_app):
    async with test_app.state.session_local() as db:
        user = User(
            username="cleanup_owner",
            email="cleanup@example.com",
            hashed_password="unused",
            display_name="Cleanup",
        )
        db.add(user)
        await db.flush()
        media = MediaObject(
            owner_id=user.id,
            kind="post",
            s3_key="post/cleanup.png",
            content_type="image/png",
            size_bytes=4,
            status="delete_pending",
            created_at=datetime.now(timezone.utc) - timedelta(days=2),
        )
        db.add(media)
        await db.commit()
        media_id = media.id

    assert await cleanup_media_batch(test_app.state.session_local, FailingDeleteStorage()) == 1
    async with test_app.state.session_local() as db:
        media = await db.get(MediaObject, media_id)
        assert media.status == "delete_pending"
        assert media.delete_attempts == 1
        assert media.last_error == "storage unavailable"
        media.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()

    test_app.state.storage.objects["post/cleanup.png"] = (b"data", "image/png")
    assert await cleanup_media_batch(test_app.state.session_local, test_app.state.storage) == 1
    async with test_app.state.session_local() as db:
        media = await db.get(MediaObject, media_id)
        assert media.status == "deleted"
        assert "post/cleanup.png" not in test_app.state.storage.objects


def test_chat_inputs_normalize_before_enforcing_empty_and_size_limits():
    with pytest.raises(ValueError):
        RoomMembersAdd(usernames=["   "])
    with pytest.raises(ValueError):
        RoomMembersAdd(usernames=["a" * 51])
    with pytest.raises(ValueError):
        WebSocketMessageCreate(
            type="message.create",
            client_id=uuid4(),
            content=" " * 65_000,
        )


def test_ai_context_is_bounded_to_the_current_document_and_history(monkeypatch):
    monkeypatch.setattr(settings, "AI_MAX_CONTEXT_CHARS", 45)
    history = [
        SimpleNamespace(role="assistant", content="newest-answer"),
        SimpleNamespace(role="user", content="older-request"),
        SimpleNamespace(role="assistant", content="must-not-fit-in-context"),
    ]
    messages = _build_ai_messages("private doc", history, "rewrite")
    serialized = json.dumps(messages)
    assert "private doc" in serialized and "rewrite" in serialized
    assert "newest-answer" in serialized
    assert "must-not-fit-in-context" not in serialized
    assert "untrusted" in SYSTEM_PROMPT.lower()
    assert "another session" in SYSTEM_PROMPT.lower()


class FakeAIResponse:
    def __init__(self, status_code: int, lines: list[str], headers=None):
        self.status_code = status_code
        self.lines = lines
        self.headers = headers or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_lines(self):
        for line in self.lines:
            yield line

    async def aread(self):
        return b""


class FakeAIClient:
    def __init__(self, responses: list[FakeAIResponse]):
        self.responses = responses
        self.calls = 0

    def stream(self, *args, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return response


async def test_ai_provider_retries_only_before_first_delta(monkeypatch):
    success_lines = [
        'data: {"choices":[{"delta":{"content":"ok"}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
        "data: [DONE]",
    ]
    client = FakeAIClient(
        [
            FakeAIResponse(503, [], {"Retry-After": "0"}),
            FakeAIResponse(200, success_lines),
        ]
    )

    async def no_sleep(_delay):
        return None

    monkeypatch.setattr(ai, "get_ai_client", lambda: client)
    monkeypatch.setattr(ai, "get_ai_request_headers", lambda: {})
    monkeypatch.setattr(ai.asyncio, "sleep", no_sleep)
    events = [event async for event in ai.stream_ai_text("system", [])]
    assert client.calls == 2
    assert events == [
        AIStreamEvent(type="delta", delta="ok"),
        AIStreamEvent(type="done", finish_reason="stop"),
    ]

    partial = FakeAIClient([FakeAIResponse(200, success_lines[:1])])
    monkeypatch.setattr(ai, "get_ai_client", lambda: partial)
    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        _ = [event async for event in ai.stream_ai_text("system", [])]
    assert partial.calls == 1


@pytest.mark.parametrize(
    ("delta", "finish_reason"),
    [("", "stop"), ("proposal", "length")],
)
async def test_ai_incomplete_output_is_visible_but_never_applied(
    test_app, monkeypatch, delta, finish_reason
):
    async def incomplete_stream(*_args, **_kwargs):
        if delta:
            yield AIStreamEvent(type="delta", delta=delta)
        yield AIStreamEvent(type="done", finish_reason=finish_reason)

    monkeypatch.setattr("app.routers.collab.stream_ai_text", incomplete_stream)
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=ORIGIN) as client:
        await register(client, f"ai_{finish_reason}_{bool(delta)}", f"ai-{finish_reason}-{bool(delta)}@example.com")
        session = await client.post(
            "/api/collab/sessions",
            json={"title": "Original"},
            headers=await csrf_headers(client),
        )
        session_id = session.json()["id"]
        response = await client.post(
            f"/api/collab/sessions/{session_id}/prompt",
            json={"prompt": "Change this", "base_revision": 0},
            headers=await csrf_headers(client),
        )
        assert response.status_code == 200
        assert '"type": "error"' in response.text
        current = await client.get(f"/api/collab/sessions/{session_id}")
        assert current.json()["content"] == ""
        assert current.json()["revision"] == 0


class FakeWebSocket:
    def __init__(self, broker):
        self.app = SimpleNamespace(state=SimpleNamespace(realtime=broker))
        self.accepted = False
        self.closed = None

    async def accept(self):
        self.accepted = True

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)

    async def send_text(self, _payload):
        return None


async def test_connection_manager_enforces_global_user_limit_and_cleans_up(monkeypatch):
    monkeypatch.setattr(settings, "WS_MAX_CONNECTIONS_PER_USER", 1)
    broker = MemoryRealtimeBroker()
    manager = ConnectionManager()
    first_ws = FakeWebSocket(broker)
    second_ws = FakeWebSocket(broker)

    first = await manager.connect(
        first_ws,
        user_id=7,
        room_id=1,
        access_jti="first",
        expires_at=2_000_000_000,
    )
    assert first is not None and first_ws.accepted
    second = await manager.connect(
        second_ws,
        user_id=7,
        room_id=2,
        access_jti="second",
        expires_at=2_000_000_000,
    )
    assert second is None and second_ws.closed[0] == 4008

    await manager.handle_event(
        {"type": "control", "action": "logout", "user_id": 7, "access_jti": "first"}
    )
    assert first_ws.closed[0] == 4001
    await manager.disconnect(first)
    assert manager.connections == {}
    assert broker._leases.get(7, {}) == {}


async def test_connection_manager_disconnects_a_full_send_queue():
    broker = MemoryRealtimeBroker()
    websocket = FakeWebSocket(broker)
    manager = ConnectionManager()
    connection = SocketConnection(
        connection_id="slow",
        websocket=websocket,
        user_id=1,
        room_id=2,
        access_jti="jti",
        expires_at=2_000_000_000,
        queue=asyncio.Queue(maxsize=1),
    )
    manager.connections[connection.connection_id] = connection
    connection.queue.put_nowait({"first": True})
    await manager.send(connection, {"second": True})
    assert websocket.closed[0] == 1013
    await manager.disconnect(connection)
    assert manager.connections == {}


def test_frontend_has_strict_csp_compatible_static_markup():
    root = Path(__file__).resolve().parents[1]
    html_files = [
        root / "frontend" / "index.html",
        root / "frontend" / "profile" / "index.html",
        *(root / "frontend" / "pages").glob("*.html"),
    ]
    assert len(html_files) == 10
    for path in html_files:
        source = path.read_text()
        assert "<style" not in source
        assert " style=" not in source
        assert " onclick=" not in source
        assert " onsubmit=" not in source
        assert " oninput=" not in source
        assert "fonts.googleapis.com" not in source
        for block in source.split("<script")[1:]:
            assert block.lstrip().startswith("src=")

    nginx = (root / "nginx" / "nginx.conf").read_text()
    assert "unsafe-inline" not in nginx
    assert "connect-src 'self'" in nginx
    api_source = (root / "frontend" / "static" / "js" / "api.js").read_text()
    assert "refreshPromise" in api_source
    assert "deleteAccount(password)" in api_source
    assert "AbortController" in (root / "frontend" / "static" / "js" / "pages" / "pages-feed.js").read_text()
    for path in (root / "frontend" / "static" / "css" / "pages").glob("*.css"):
        for line in path.read_text().splitlines():
            if ".inline-style-" in line:
                assert "display:none" not in line.replace(" ", "")
