import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from PIL import Image
from httpx import ASGITransport, AsyncClient
from fastapi import HTTPException
from sqlalchemy import select
from starlette.datastructures import Headers

from app.core.config import Settings, settings
from app.core.security import get_websocket_token, require_valid_websocket_origin
from app.models.message import Message
from app.models.notification import Notification, NotificationType
from app.models.user import User


TEST_ORIGIN = "http://testserver"


def valid_png() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (2, 2), color=(40, 80, 120)).save(output, format="PNG")
    return output.getvalue()


def error_message(response) -> str:
    return response.json()["error"]["message"]


async def prime_csrf(client: AsyncClient) -> dict[str, str]:
    response = await client.get("/api/auth/csrf")
    assert response.status_code == 200
    csrf_token = client.cookies.get(settings.CSRF_COOKIE_NAME)
    assert csrf_token
    return {
        "Origin": TEST_ORIGIN,
        settings.CSRF_HEADER_NAME: csrf_token,
    }


async def register_user(
    client: AsyncClient,
    username: str,
    email: str,
    password: str = "password123",
):
    headers = await prime_csrf(client)
    response = await client.post(
        "/api/auth/register",
        json={
            "username": username,
            "email": email,
            "password": password,
            "display_name": username.title(),
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response


async def promote_to_admin(test_app, username: str):
    async with test_app.state.session_local() as session:
        result = await session.execute(select(User).where(User.username == username))
        user = result.scalar_one()
        user.is_admin = True
        session.add(user)
        await session.commit()


class MockStreamResponse:
    def __init__(self, status_code: int, lines: list[str], json_data=None, text: str = ""):
        self.status_code = status_code
        self._lines = lines
        self._json_data = json_data
        self.text = text
        self.headers = {}
        self.request = httpx.Request("POST", "https://api.zveno.ai/v1/chat/completions")

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "Upstream error",
                request=self.request,
                response=httpx.Response(
                    self.status_code,
                    request=self.request,
                    json=self._json_data,
                    content=self.text.encode(),
                ),
            )

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self):
        return self.text.encode()


class MockAsyncClient:
    last_request = None
    response_factory = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def stream(self, method, url, headers=None, json=None):
        MockAsyncClient.last_request = {
            "method": method,
            "url": url,
            "headers": headers or {},
            "json": json or {},
        }
        return MockAsyncClient.response_factory(method, url, headers or {}, json or {})


async def test_auth_cookie_flow(client: AsyncClient):
    response = await register_user(client, "alice", "alice@example.com")
    assert response.cookies.get(settings.ACCESS_COOKIE_NAME)
    payload = response.json()
    assert payload["token_type"] == "cookie"
    assert "access_token" not in payload
    assert payload["user"]["username"] == "alice"

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "alice"

    logout = await client.post("/api/auth/logout", headers=await prime_csrf(client))
    assert logout.status_code == 204


async def test_csrf_blocks_missing_origin(client: AsyncClient):
    await client.get("/api/auth/csrf")
    response = await client.post(
        "/api/auth/register",
        json={
            "username": "blocked",
            "email": "blocked@example.com",
            "password": "password123",
        },
        headers={settings.CSRF_HEADER_NAME: client.cookies.get(settings.CSRF_COOKIE_NAME)},
    )
    assert response.status_code == 403
    assert error_message(response) == "Origin validation failed"


async def test_csrf_blocks_missing_header(client: AsyncClient):
    await client.get("/api/auth/csrf")
    response = await client.post(
        "/api/auth/register",
        json={
            "username": "blocked2",
            "email": "blocked2@example.com",
            "password": "password123",
        },
        headers={"Origin": TEST_ORIGIN},
    )
    assert response.status_code == 403
    assert error_message(response) == "CSRF validation failed"


async def test_csrf_blocks_invalid_header_on_authenticated_write(client: AsyncClient):
    await register_user(client, "writer", "writer@example.com")
    response = await client.patch(
        "/api/auth/me",
        json={"display_name": "Writer"},
        headers={
            "Origin": TEST_ORIGIN,
            settings.CSRF_HEADER_NAME: "invalid-token",
        },
    )
    assert response.status_code == 403
    assert error_message(response) == "CSRF validation failed"


async def test_csrf_allows_valid_authenticated_write(client: AsyncClient):
    await register_user(client, "writerok", "writerok@example.com")
    response = await client.patch(
        "/api/auth/me",
        json={"display_name": "Writer OK"},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 200
    assert response.json()["display_name"] == "Writer OK"


async def test_logout_revokes_access_token(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as alice:
        response = await register_user(alice, "revoke", "revoke@example.com")
        old_access_token = response.cookies.get(settings.ACCESS_COOKIE_NAME)
        assert old_access_token
        logout = await alice.post("/api/auth/logout", headers=await prime_csrf(alice))
        assert logout.status_code == 204

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as attacker:
        attacker.cookies.set(settings.ACCESS_COOKIE_NAME, old_access_token, domain="testserver", path="/")
        me = await attacker.get("/api/auth/me")
        assert me.status_code == 401


async def test_refresh_rotation_rejects_old_refresh_token(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as primary:
        response = await register_user(primary, "rotator", "rotator@example.com")
        old_refresh_token = response.cookies.get(settings.REFRESH_COOKIE_NAME)
        refresh = await primary.post("/api/auth/refresh", headers=await prime_csrf(primary))
        assert refresh.status_code == 200
        assert refresh.json()["user"]["username"] == "rotator"

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as secondary:
        await prime_csrf(secondary)
        secondary.cookies.set(settings.REFRESH_COOKIE_NAME, old_refresh_token, domain="testserver", path="/")
        replay = await secondary.post("/api/auth/refresh", headers=await prime_csrf(secondary))
        assert replay.status_code == 401


async def test_register_rate_limit(client: AsyncClient):
    for index in range(3):
        response = await client.post(
            "/api/auth/register",
            json={
                "username": f"limited{index}",
                "email": f"limited{index}@example.com",
                "password": "password123",
            },
            headers=await prime_csrf(client),
        )
        assert response.status_code == 201

    blocked = await client.post(
        "/api/auth/register",
        json={
            "username": "limited4",
            "email": "limited4@example.com",
            "password": "password123",
        },
        headers=await prime_csrf(client),
    )
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"]


async def test_login_rate_limit(client: AsyncClient):
    await register_user(client, "bruteforce", "bruteforce@example.com")
    for _ in range(5):
        response = await client.post(
            "/api/auth/login",
            json={"username": "bruteforce", "password": "wrong-password"},
            headers=await prime_csrf(client),
        )
        assert response.status_code == 401

    blocked = await client.post(
        "/api/auth/login",
        json={"username": "bruteforce", "password": "wrong-password"},
        headers=await prime_csrf(client),
    )
    assert blocked.status_code == 429


async def test_search_returns_users_and_posts(client: AsyncClient):
    await register_user(client, "saturn_nova", "nova@example.com")
    create_post = await client.post(
        "/api/posts/",
        json={"title": "Saturn Mission", "content": "Orbital writing tools"},
        headers=await prime_csrf(client),
    )
    assert create_post.status_code == 201

    response = await client.get("/api/search/", params={"q": "saturn"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["users"][0]["username"] == "saturn_nova"
    assert payload["posts"][0]["title"] == "Saturn Mission"


async def test_search_rejects_blank_query(client: AsyncClient):
    response = await client.get("/api/search/", params={"q": "   "})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_public_profile_and_search_do_not_expose_tokens(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as owner:
        await register_user(owner, "token_private", "token-private@example.com")

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as visitor:
        profile = await visitor.get("/api/auth/users/token_private")
        assert profile.status_code == 200
        assert "tokens" not in profile.json()

        search = await visitor.get("/api/search/", params={"q": "token_private"})
        assert search.status_code == 200
        assert "tokens" not in search.json()["users"][0]


async def test_user_posts_are_paginated(client: AsyncClient):
    await register_user(client, "pager", "pager@example.com")
    for index in range(3):
        response = await client.post(
            "/api/posts/",
            json={"title": f"Post {index}", "content": f"Content {index}"},
            headers=await prime_csrf(client),
        )
        assert response.status_code == 201

    response = await client.get("/api/auth/users/pager/posts", params={"limit": 1})
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["items"]) == 1
    assert payload["items"][0]["title"] == "Post 2"
    assert payload["next_cursor"]

    second = await client.get(
        "/api/auth/users/pager/posts",
        params={"limit": 1, "cursor": payload["next_cursor"]},
    )
    assert second.json()["items"][0]["title"] == "Post 1"


async def test_admin_post_moderation_requires_reason_and_notifies_author(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as author:
        await register_user(author, "postauthor", "postauthor@example.com")
        create_post = await author.post(
            "/api/posts/",
            json={"title": "Needs review", "content": "Bad content"},
            headers=await prime_csrf(author),
        )
        assert create_post.status_code == 201
        post_id = create_post.json()["id"]

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
            await register_user(admin, "adminuser", "admin@example.com")
            await promote_to_admin(test_app, "adminuser")

            missing_reason = await admin.post(
                f"/api/admin/posts/{post_id}/hide",
                json={"reason": "bad"},
                headers=await prime_csrf(admin),
            )
            assert missing_reason.status_code == 422

            deleted = await admin.post(
                f"/api/admin/posts/{post_id}/hide",
                json={"reason": "Нарушает правила сообщества"},
                headers=await prime_csrf(admin),
            )
            assert deleted.status_code == 204

        feed = await author.get("/api/posts/")
        assert feed.status_code == 200
        assert feed.json()["items"] == []
        detail = await author.get(f"/api/posts/{post_id}")
        assert detail.status_code == 404
        comments = await author.get(f"/api/posts/{post_id}/comments")
        assert comments.status_code == 404
        add_comment = await author.post(
            f"/api/posts/{post_id}/comments",
            json={"content": "Hidden posts should stay closed"},
            headers=await prime_csrf(author),
        )
        assert add_comment.status_code == 404
        like = await author.put(f"/api/posts/{post_id}/like", headers=await prime_csrf(author))
        assert like.status_code == 404
        update = await author.patch(
            f"/api/posts/{post_id}",
            json={"content": "Edited after moderation"},
            headers=await prime_csrf(author),
        )
        assert update.status_code == 404
        notifications = await author.get("/api/notifications/")
        assert notifications.status_code == 200
        assert notifications.json()["items"][0]["title"] == "Пост удалён модератором"
        assert "Нарушает правила" in notifications.json()["items"][0]["body"]


async def test_admin_comment_moderation_hides_comment_and_notifies_author(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as author:
        await register_user(author, "commentauthor", "commentauthor@example.com")
        create_post = await author.post(
            "/api/posts/",
            json={"title": "Discussion", "content": "Start"},
            headers=await prime_csrf(author),
        )
        post_id = create_post.json()["id"]
        add_comment = await author.post(
            f"/api/posts/{post_id}/comments",
            json={"content": "Offensive comment"},
            headers=await prime_csrf(author),
        )
        assert add_comment.status_code == 201
        comment_id = add_comment.json()["id"]

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
            await register_user(admin, "commentadmin", "commentadmin@example.com")
            await promote_to_admin(test_app, "commentadmin")
            deleted = await admin.post(
                f"/api/admin/comments/{comment_id}/hide",
                json={"reason": "Оскорбление участников"},
                headers=await prime_csrf(admin),
            )
            assert deleted.status_code == 204

        post = await author.get(f"/api/posts/{post_id}")
        assert post.status_code == 200
        comments = await author.get(f"/api/posts/{post_id}/comments")
        assert comments.json()["items"] == []
        notifications = await author.get("/api/notifications/")
        assert notifications.status_code == 200
        assert notifications.json()["items"][0]["title"] == "Комментарий удалён модератором"
        assert "Оскорбление" in notifications.json()["items"][0]["body"]


async def test_admin_profile_reset_requires_selected_target(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as target:
        target_response = await register_user(target, "profiletarget", "profiletarget@example.com")
        target_id = target_response.json()["user"]["id"]

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
        await register_user(admin, "profileadmin", "profileadmin@example.com")
        await promote_to_admin(test_app, "profileadmin")
        response = await admin.post(
            f"/api/admin/users/{target_id}/reset-profile",
            json={"reason": "Нарушение правил профиля"},
            headers=await prime_csrf(admin),
        )
        assert response.status_code == 422


async def test_admin_can_ban_user_and_banned_user_loses_access(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as target:
        target_response = await register_user(target, "ban_target", "ban-target@example.com")
        target_id = target_response.json()["user"]["id"]

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
            await register_user(admin, "banadmin", "banadmin@example.com")
            await promote_to_admin(test_app, "banadmin")
            response = await admin.post(
                f"/api/admin/users/{target_id}/ban",
                json={"reason": "Систематическое нарушение правил"},
                headers=await prime_csrf(admin),
            )
            assert response.status_code == 204

            actions = await admin.get("/api/admin/actions")
            assert actions.status_code == 200
            assert any(action["action"] == "ban_user" for action in actions.json()["items"])

        me = await target.get("/api/auth/me")
        assert me.status_code == 403


async def test_admin_ban_blocks_self_and_other_admins(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
        admin_response = await register_user(admin, "ban_guard_admin", "ban-guard-admin@example.com")
        await promote_to_admin(test_app, "ban_guard_admin")
        admin_id = admin_response.json()["user"]["id"]

        self_ban = await admin.post(
            f"/api/admin/users/{admin_id}/ban",
            json={"reason": "Нельзя банить самого себя"},
            headers=await prime_csrf(admin),
        )
        assert self_ban.status_code == 400

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as other_admin:
            other_response = await register_user(other_admin, "ban_guard_other", "ban-guard-other@example.com")
            await promote_to_admin(test_app, "ban_guard_other")
            other_admin_id = other_response.json()["user"]["id"]

        other_admin_ban = await admin.post(
            f"/api/admin/users/{other_admin_id}/ban",
            json={"reason": "Нельзя банить другого администратора"},
            headers=await prime_csrf(admin),
        )
        assert other_admin_ban.status_code == 400


async def test_admin_profile_reset_blocks_self_and_other_admins(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
        admin_response = await register_user(admin, "reset_guard_admin", "reset-guard-admin@example.com")
        await promote_to_admin(test_app, "reset_guard_admin")
        admin_id = admin_response.json()["user"]["id"]

        self_reset = await admin.post(
            f"/api/admin/users/{admin_id}/reset-profile",
            json={"reason": "Нельзя сбрасывать себя", "reset_username": True},
            headers=await prime_csrf(admin),
        )
        assert self_reset.status_code == 400

        async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as other_admin:
            other_response = await register_user(other_admin, "reset_guard_other", "reset-guard-other@example.com")
            await promote_to_admin(test_app, "reset_guard_other")
            other_admin_id = other_response.json()["user"]["id"]

        other_admin_reset = await admin.post(
            f"/api/admin/users/{other_admin_id}/reset-profile",
            json={"reason": "Нельзя сбрасывать администратора", "reset_avatar": True},
            headers=await prime_csrf(admin),
        )
        assert other_admin_reset.status_code == 400


async def test_admin_flag_is_only_returned_for_current_user(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as admin:
        await register_user(admin, "visibleadmin", "visibleadmin@example.com")
        await promote_to_admin(test_app, "visibleadmin")

        session = await admin.get("/api/auth/session")
        assert session.status_code == 200
        assert session.json()["user"]["is_admin"] is True

        search = await admin.get("/api/search/", params={"q": "visibleadmin"})
        assert search.status_code == 200
        assert "is_admin" not in search.json()["users"][0]


async def test_chat_room_validation(client: AsyncClient):
    await register_user(client, "roomhost", "roomhost@example.com")
    response = await client.post(
        "/api/chat/rooms",
        json={"member_usernames": ["missing_user"]},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 400


async def test_direct_chat_cannot_be_expanded(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as bob:
        await register_user(bob, "directbob", "directbob@example.com")
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as mallory:
        await register_user(mallory, "directmallory", "directmallory@example.com")

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as alice:
        await register_user(alice, "directalice", "directalice@example.com")
        room = await alice.post(
            "/api/chat/rooms",
            json={"member_usernames": ["directbob"]},
            headers=await prime_csrf(alice),
        )
        assert room.status_code == 201

        expanded = await alice.post(
            f"/api/chat/rooms/{room.json()['id']}/members",
            json={"usernames": ["directmallory"]},
            headers=await prime_csrf(alice),
        )
        assert expanded.status_code == 400


async def test_group_member_add_is_owner_only_and_history_starts_at_join(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as bob:
        await register_user(bob, "groupbob", "groupbob@example.com")
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as mallory:
        await register_user(mallory, "groupmallory", "groupmallory@example.com")

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as alice:
        alice_response = await register_user(alice, "groupalice", "groupalice@example.com")
        alice_id = alice_response.json()["user"]["id"]
        room = await alice.post(
            "/api/chat/rooms",
            json={"name": "Project", "member_usernames": ["groupbob"]},
            headers=await prime_csrf(alice),
        )
        assert room.status_code == 201
        room_id = room.json()["id"]

    async with test_app.state.session_local() as session:
        session.add(
            Message(
                room_id=room_id,
                sender_id=alice_id,
                content="old private context",
                created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )
        )
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as bob:
        await bob.post(
            "/api/auth/login",
            json={"username": "groupbob", "password": "password123"},
            headers=await prime_csrf(bob),
        )
        not_owner = await bob.post(
            f"/api/chat/rooms/{room_id}/members",
            json={"usernames": ["groupmallory"]},
            headers=await prime_csrf(bob),
        )
        assert not_owner.status_code == 403

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as alice:
        await alice.post(
            "/api/auth/login",
            json={"username": "groupalice", "password": "password123"},
            headers=await prime_csrf(alice),
        )
        added = await alice.post(
            f"/api/chat/rooms/{room_id}/members",
            json={"usernames": ["groupmallory"]},
            headers=await prime_csrf(alice),
        )
        assert added.status_code == 200

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as mallory:
        await mallory.post(
            "/api/auth/login",
            json={"username": "groupmallory", "password": "password123"},
            headers=await prime_csrf(mallory),
        )
        history = await mallory.get(f"/api/chat/rooms/{room_id}/messages")
        assert history.status_code == 200
        assert history.json()["items"] == []


async def test_room_summary_is_generated_and_persisted(client: AsyncClient, test_app, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    summary = (
        '{"decisions":["Выпустить текущую версию."],'
        '"completed":["Проверили редактор."],'
        '"open_tasks":["Добавить итог встречи."],'
        '"ownership":["@summaryowner отвечает за релиз."],'
        '"next_steps":["Сохранить задачи из переписки."]}'
    )

    # JSON encode the streamed content exactly as a provider would.
    def encoded_response(method, url, headers, payload):
        import json

        return MockStreamResponse(
            200,
            [f'data: {{"choices":[{{"delta":{{"content":{json.dumps(summary)}}},"finish_reason":"stop"}}]}}', "data: [DONE]"],
        )

    MockAsyncClient.response_factory = encoded_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())

    registration = await register_user(client, "summaryowner", "summaryowner@example.com")
    user_id = registration.json()["user"]["id"]
    room = await client.post(
        "/api/chat/rooms",
        json={"name": "Release", "member_usernames": []},
        headers=await prime_csrf(client),
    )
    room_id = room.json()["id"]
    async with test_app.state.session_local() as session:
        session.add(Message(room_id=room_id, sender_id=user_id, content="Решили выпускать. Я отвечаю за релиз."))
        await session.commit()

    response = await client.post(
        f"/api/chat/rooms/{room_id}/summary",
        headers=await prime_csrf(client),
    )
    assert response.status_code == 201, response.text
    assert response.json()["decisions"] == ["Выпустить текущую версию."]

    context = await client.get(f"/api/chat/rooms/{room_id}/context")
    assert context.status_code == 200
    assert context.json()["latest_summary"]["next_steps"] == ["Сохранить задачи из переписки."]


async def test_room_task_suggestions_are_saved_only_when_selected(client: AsyncClient, monkeypatch):
    import json

    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")
    suggestions = {
        "tasks": [
            {
                "title": "Проверить релиз",
                "description": "Пройти основной сценарий перед публикацией.",
                "priority": "high",
                "assignee_username": "taskowner",
            },
            {
                "title": "Обновить заметки",
                "description": "Зафиксировать следующий шаг.",
                "priority": "medium",
                "assignee_username": None,
            },
        ]
    }

    def make_response(method, url, headers, payload):
        content = json.dumps(suggestions, ensure_ascii=False)
        return MockStreamResponse(
            200,
            [f'data: {{"choices":[{{"delta":{{"content":{json.dumps(content)}}},"finish_reason":"stop"}}]}}', "data: [DONE]"],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())

    await register_user(client, "taskowner", "taskowner@example.com")
    room = await client.post(
        "/api/chat/rooms",
        json={"name": "Tasks", "member_usernames": []},
        headers=await prime_csrf(client),
    )
    room_id = room.json()["id"]
    suggested = await client.post(
        f"/api/chat/rooms/{room_id}/task-suggestions",
        headers=await prime_csrf(client),
    )
    assert suggested.status_code == 200, suggested.text
    assert len(suggested.json()["tasks"]) == 2

    before_save = await client.get(f"/api/chat/rooms/{room_id}/context")
    assert before_save.json()["tasks"] == []

    selected = suggested.json()["tasks"][:1]
    first_save = await client.post(
        f"/api/chat/rooms/{room_id}/tasks",
        json={"tasks": selected},
        headers=await prime_csrf(client),
    )
    assert first_save.status_code == 201, first_save.text
    task = first_save.json()[0]
    assert task["assignee_username"] == "taskowner"

    repeated = await client.post(
        f"/api/chat/rooms/{room_id}/tasks",
        json={"tasks": selected},
        headers=await prime_csrf(client),
    )
    assert repeated.status_code == 201
    assert repeated.json()[0]["id"] == task["id"]

    completed = await client.patch(
        f"/api/chat/rooms/{room_id}/tasks/{task['id']}",
        json={"status": "done"},
        headers=await prime_csrf(client),
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "done"


async def test_code_colleague_reply_is_kept_in_room_context(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    def make_response(method, url, headers, payload):
        return MockStreamResponse(
            200,
            ['data: {"choices":[{"delta":{"content":"Главный риск — незакрытый тест."},"finish_reason":"stop"}]}', "data: [DONE]"],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())
    await register_user(client, "codeowner", "codeowner@example.com")
    room = await client.post(
        "/api/chat/rooms",
        json={"name": "Code", "member_usernames": []},
        headers=await prime_csrf(client),
    )
    room_id = room.json()["id"]

    reply = await client.post(
        f"/api/chat/rooms/{room_id}/agent",
        json={"prompt": "Где главный риск?"},
        headers=await prime_csrf(client),
    )
    assert reply.status_code == 201, reply.text
    context = await client.get(f"/api/chat/rooms/{room_id}/context")
    assert context.json()["agent_history"][0]["prompt"] == "Где главный риск?"
    assert "незакрытый тест" in context.json()["agent_history"][0]["content"]

def test_websocket_query_token_is_rejected():
    websocket = type(
        "DummyWebSocket",
        (),
        {
            "cookies": {},
            "scope": {"query_string": b"token=fake-token"},
        },
    )()
    assert get_websocket_token(websocket) is None


async def test_collab_versions_and_rollback(client: AsyncClient):
    await register_user(client, "writer1", "writer1@example.com")
    session_response = await client.post(
        "/api/collab/sessions",
        json={"title": "Draft"},
        headers=await prime_csrf(client),
    )
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    update_one = await client.patch(
        f"/api/collab/sessions/{session_id}",
        json={"title": "Draft v1", "content": "First version", "base_revision": 0},
        headers=await prime_csrf(client),
    )
    assert update_one.status_code == 200

    update_two = await client.patch(
        f"/api/collab/sessions/{session_id}",
        json={"title": "Draft v2", "content": "Second version", "base_revision": 1},
        headers=await prime_csrf(client),
    )
    assert update_two.status_code == 200

    versions = await client.get(f"/api/collab/sessions/{session_id}/versions")
    assert versions.status_code == 200
    payload = versions.json()["items"]
    assert len(payload) >= 3

    target_version_id = payload[-1]["id"]
    rollback = await client.post(
        f"/api/collab/sessions/{session_id}/rollback/{target_version_id}",
        headers=await prime_csrf(client),
    )
    assert rollback.status_code == 200
    assert rollback.json()["content"] == payload[-1]["content"]


async def test_collab_ai_prompt_streams_and_persists(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")
    monkeypatch.setattr(settings, "AI_BASE_URL", "https://api.zveno.ai/v1/chat/completions")

    def make_response(method, url, headers, payload):
        return MockStreamResponse(
            200,
            [
                'data: {"choices":[{"delta":{"content":"Hello"}}]}',
                'data: {"choices":[{"delta":{"content":" world"},"finish_reason":"stop"}]}',
                "data: [DONE]",
            ],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())

    await register_user(client, "writer_ai", "writer_ai@example.com")
    session_response = await client.post(
        "/api/collab/sessions",
        json={"title": "Draft"},
        headers=await prime_csrf(client),
    )
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "base_revision": 0},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 200
    assert '"type": "delta", "delta": "Hello"' in response.text
    assert '"type": "delta", "delta": " world"' in response.text
    assert '"type": "done", "revision": 1, "total_chars": 11' in response.text
    assert MockAsyncClient.last_request["url"] == settings.AI_BASE_URL
    assert MockAsyncClient.last_request["headers"]["Authorization"] == "Bearer test-key"

    history = await client.get(f"/api/collab/sessions/{session_id}/history")
    assert history.status_code == 200
    roles = [item["role"] for item in history.json()["items"]]
    assert roles == ["user", "assistant"]

    session = await client.get(f"/api/collab/sessions/{session_id}")
    assert session.status_code == 200
    payload = session.json()
    assert payload["content"] == "Hello world"
    assert payload["ai_chars"] == 11


async def test_collab_discussion_does_not_replace_document(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    def make_response(method, url, headers, payload):
        return MockStreamResponse(
            200,
            ['data: {"choices":[{"delta":{"content":"Уточни аудиторию текста."},"finish_reason":"stop"}]}', "data: [DONE]"],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())
    await register_user(client, "idea_writer", "idea_writer@example.com")
    created = await client.post(
        "/api/collab/sessions",
        json={"title": "Idea"},
        headers=await prime_csrf(client),
    )
    session_id = created.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Помоги обсудить идею", "base_revision": 0, "mode": "discuss"},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 200
    assert '"applied": false' in response.text

    session = await client.get(f"/api/collab/sessions/{session_id}")
    assert session.json()["content"] == ""
    assert session.json()["revision"] == 0
    history = await client.get(f"/api/collab/sessions/{session_id}/history")
    assert [item["role"] for item in history.json()["items"]] == ["user", "assistant"]


async def test_collab_ai_prompt_masks_upstream_errors(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    def make_response(method, url, headers, payload):
        return MockStreamResponse(400, [], json_data={"error": {"message": "Invalid model"}}, text="Invalid model")

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())

    await register_user(client, "writer_no_model", "writer_no_model@example.com")
    session_response = await client.post(
        "/api/collab/sessions",
        json={"title": "Draft"},
        headers=await prime_csrf(client),
    )
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "base_revision": 0},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 200
    assert "AI service temporarily unavailable" in response.text
    assert "Invalid model" not in response.text


async def test_collab_prompt_rate_limit(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")
    monkeypatch.setattr(settings, "AI_DAILY_REQUEST_LIMIT_PER_USER", 2)

    def make_response(method, url, headers, payload):
        return MockStreamResponse(
            200,
            ['data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}', "data: [DONE]"],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai._client", MockAsyncClient())

    await register_user(client, "writer_rate", "writer_rate@example.com")
    session_response = await client.post(
        "/api/collab/sessions",
        json={"title": "Draft"},
        headers=await prime_csrf(client),
    )
    session_id = session_response.json()["id"]

    revision = 0
    for _ in range(2):
        response = await client.post(
            f"/api/collab/sessions/{session_id}/prompt",
            json={"prompt": "Finish it", "base_revision": revision},
            headers=await prime_csrf(client),
        )
        assert response.status_code == 200
        revision += 1

    blocked = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "base_revision": revision},
        headers=await prime_csrf(client),
    )
    assert blocked.status_code == 429


def test_settings_require_strong_secret():
    with pytest.raises(ValueError):
        Settings(_env_file=None, SECRET_KEY="short")


def test_settings_reject_placeholder_secret():
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            SECRET_KEY="replace-this-with-output-of-openssl-rand-hex-32",
        )


def test_production_cors_is_explicit_only():
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        SECRET_KEY="x" * 32,
        COOKIE_SECURE=True,
        FRONTEND_URL="https://saturn.example",
        FRONTEND_EXTRA_ORIGINS="https://admin.saturn.example",
        S3_ENDPOINT_URL="https://s3.saturn.example",
        S3_USE_SSL=True,
        S3_ACCESS_KEY="production-access",
        S3_SECRET_KEY="production-secret",
        POSTGRES_PASSWORD="production-database-secret",
    )
    assert prod_settings.cors_origins == [
        "https://saturn.example",
        "https://admin.saturn.example",
    ]
    assert "http://localhost" not in prod_settings.cors_origins


def test_trusted_hosts_supports_separate_api_host():
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        SECRET_KEY="x" * 32,
        COOKIE_SECURE=True,
        FRONTEND_URL="https://saturn.example",
        TRUSTED_HOSTS="api.saturn.example",
        S3_ENDPOINT_URL="https://s3.saturn.example",
        S3_USE_SSL=True,
        S3_ACCESS_KEY="production-access",
        S3_SECRET_KEY="production-secret",
        POSTGRES_PASSWORD="production-database-secret",
    )
    assert "api.saturn.example" in prod_settings.allowed_hosts
    assert "saturn.example" in prod_settings.allowed_hosts


def test_production_rejects_localhost_frontend_origin():
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            SECRET_KEY="x" * 32,
            COOKIE_SECURE=True,
            FRONTEND_URL="http://localhost",
        )


def test_production_requires_secure_cookies():
    with pytest.raises(ValueError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            SECRET_KEY="x" * 32,
            COOKIE_SECURE=False,
        )


def test_production_rejects_insecure_storage_and_default_database_credentials():
    with pytest.raises(ValueError, match="S3_USE_SSL"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            SECRET_KEY="x" * 32,
            COOKIE_SECURE=True,
            FRONTEND_URL="https://saturn.example",
            S3_ENDPOINT_URL="https://s3.saturn.example",
            S3_USE_SSL=False,
            S3_ACCESS_KEY="production-access",
            S3_SECRET_KEY="production-secret",
        )
    with pytest.raises(ValueError, match="database credentials"):
        Settings(
            _env_file=None,
            APP_ENV="production",
            SECRET_KEY="x" * 32,
            COOKIE_SECURE=True,
            FRONTEND_URL="https://saturn.example",
            S3_ENDPOINT_URL="https://s3.saturn.example",
            S3_USE_SSL=True,
            S3_ACCESS_KEY="production-access",
            S3_SECRET_KEY="production-secret",
            POSTGRES_PASSWORD="saturnpass_change_me",
        )


def test_nginx_security_headers_are_configured():
    repo_root = Path(__file__).resolve().parent.parent
    config = (repo_root / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "X-Frame-Options" in config
    assert "X-Content-Type-Options" in config
    assert "Content-Security-Policy" in config
    assert "Strict-Transport-Security" in config
    assert "client_max_body_size 12m" in config
    assert "listen 80 default_server" in config
    assert "connect-src 'self'" in config
    assert "unsafe-inline" not in config
    assert "fonts.googleapis.com" not in config


def test_websocket_origin_validation_rejects_untrusted_origin():
    websocket = type(
        "DummyWebSocket",
        (),
        {
            "headers": Headers(
                {
                    "origin": "https://evil.example",
                    "host": "testserver",
                }
            ),
            "url": type("DummyURL", (), {"scheme": "ws"})(),
        },
    )()
    with pytest.raises(HTTPException):
        require_valid_websocket_origin(websocket)


async def test_avatar_update_rejects_non_avatar_media_url(client: AsyncClient):
    await register_user(client, "avatar_guard", "avatar-guard@example.com")
    response = await client.patch(
        "/api/auth/me",
        json={"avatar_url": "/api/media/posts/999-owned-by-someone-else.jpg"},
        headers=await prime_csrf(client),
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_avatar_upload_only_deletes_owned_old_avatar(test_app, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "MEDIA_DIR", str(tmp_path / "media"))
    posts_dir = settings.media_path / "posts"
    posts_dir.mkdir(parents=True, exist_ok=True)
    unrelated_post_image = posts_dir / "999-unrelated.jpg"
    unrelated_post_image.write_bytes(b"\xff\xd8\xffnot-an-avatar")

    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as client:
        response = await register_user(client, "avatar_upload_guard", "avatar-upload-guard@example.com")
        user_id = response.json()["user"]["id"]
        upload = await client.post(
            "/api/auth/me/avatar",
            files={"file": ("avatar.png", valid_png(), "image/png")},
            headers=await prime_csrf(client),
        )
        assert upload.status_code == 200
        assert upload.json()["media_id"]
        assert upload.json()["url"].startswith("/api/media/")
        assert unrelated_post_image.exists()


async def test_notifications_limit_is_bounded(client: AsyncClient):
    await register_user(client, "notify_limit", "notify-limit@example.com")
    response = await client.get("/api/notifications/", params={"limit": 101})
    assert response.status_code == 422


async def test_notifications_read_all_marks_current_user_notifications(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url=TEST_ORIGIN) as client:
        response = await register_user(client, "notify_bulk", "notify-bulk@example.com")
        user_id = response.json()["user"]["id"]
        async with test_app.state.session_local() as session:
            session.add_all(
                [
                    Notification(
                        user_id=user_id,
                        type=NotificationType.system,
                        title="One",
                        body="Unread",
                    ),
                    Notification(
                        user_id=user_id,
                        type=NotificationType.system,
                        title="Two",
                        body="Unread",
                    ),
                ]
            )
            await session.commit()

        mark_all = await client.put("/api/notifications/read-all", headers=await prime_csrf(client))
        assert mark_all.status_code == 204

        notifications = await client.get("/api/notifications/")
        assert notifications.status_code == 200
        assert all(item["is_read"] for item in notifications.json()["items"])


def test_editor_stream_parser_buffers_split_sse_lines():
    repo_root = Path(__file__).resolve().parent.parent
    source = (repo_root / "frontend" / "static" / "js" / "pages" / "pages-editor.js").read_text(encoding="utf-8")
    assert 'let buffer = "";' in source
    assert 'const events = buffer.split("\\n\\n");' in source
    assert "JSON.parse(dataLine.slice(5).trim())" in source
    assert "await emitSse(rawEvent, onEvent)" in source


def test_frontend_sanitizes_notification_links_and_media_sources():
    repo_root = Path(__file__).resolve().parent.parent
    source = (repo_root / "frontend" / "static" / "js" / "api.js").read_text(encoding="utf-8")
    assert "function safeInternalPath" in source
    assert "function safeImageSrc" in source
    assert "data-link" not in source
    assert "safeLinks.get(button.dataset.id)" in source
