import json

import httpx
from httpx import ASGITransport, AsyncClient

from app.core.config import settings


async def register_user(client: AsyncClient, username: str, email: str, password: str = "password123"):
    response = await client.post(
        "/api/auth/register",
        json={
            "username": username,
            "email": email,
            "password": password,
            "display_name": username.title(),
        },
    )
    assert response.status_code == 201, response.text
    return response


async def test_auth_cookie_flow(client: AsyncClient):
    response = await register_user(client, "alice", "alice@example.com")
    assert response.cookies.get("saturn_access")

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "alice"

    logout = await client.post("/api/auth/logout")
    assert logout.status_code == 204


async def test_like_creates_notification(test_app):
    async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as alice:
        async with AsyncClient(transport=ASGITransport(app=test_app), base_url="http://testserver") as bob:
            await register_user(alice, "alice", "alice@example.com")
            await register_user(bob, "bob", "bob@example.com")

            post_response = await alice.post("/api/posts/", json={"title": "Hello", "content": "World"})
            post_id = post_response.json()["id"]

            like_response = await bob.post(f"/api/posts/{post_id}/like")
            assert like_response.status_code == 200
            assert like_response.json()["action"] == "liked"

            notifications = await alice.get("/api/notifications/?unread_only=true")
            assert notifications.status_code == 200
            payload = notifications.json()
            assert len(payload) == 1
            assert payload[0]["type"] == "like"


async def test_search_returns_users_and_posts(client: AsyncClient):
    await register_user(client, "saturn_nova", "nova@example.com")
    await client.post("/api/posts/", json={"title": "Saturn Mission", "content": "Orbital writing tools"})

    response = await client.get("/api/search/", params={"q": "saturn"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["users"][0]["username"] == "saturn_nova"
    assert payload["posts"][0]["title"] == "Saturn Mission"


async def test_chat_room_validation(client: AsyncClient):
    await register_user(client, "roomhost", "roomhost@example.com")
    response = await client.post("/api/chat/rooms", json={"member_ids": [999]})
    assert response.status_code == 400


async def test_collab_versions_and_rollback(client: AsyncClient):
    await register_user(client, "writer", "writer@example.com")
    session_response = await client.post("/api/collab/sessions", json={"title": "Draft"})
    assert session_response.status_code == 201
    session_id = session_response.json()["id"]

    update_one = await client.patch(
        f"/api/collab/sessions/{session_id}",
        json={"title": "Draft v1", "content": "First version"},
    )
    assert update_one.status_code == 200

    update_two = await client.patch(
        f"/api/collab/sessions/{session_id}",
        json={"title": "Draft v2", "content": "Second version"},
    )
    assert update_two.status_code == 200

    versions = await client.get(f"/api/collab/sessions/{session_id}/versions")
    assert versions.status_code == 200
    payload = versions.json()
    assert len(payload) >= 3

    target_version_id = payload[-1]["id"]
    rollback = await client.post(f"/api/collab/sessions/{session_id}/rollback/{target_version_id}")
    assert rollback.status_code == 200
    assert rollback.json()["content"] == payload[-1]["content"]


class MockStreamResponse:
    def __init__(self, status_code: int, lines: list[str], json_data=None, text: str = ""):
        self.status_code = status_code
        self._lines = lines
        self._json_data = json_data
        self.text = text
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

    def json(self):
        if self._json_data is None:
            raise ValueError("No JSON payload")
        return self._json_data

    async def aiter_lines(self):
        for line in self._lines:
            yield line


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
                'data: {"choices":[{"delta":{"content":" world"}}]}',
                "data: [DONE]",
            ],
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai.httpx.AsyncClient", MockAsyncClient)

    await register_user(client, "writer_ai", "writer_ai@example.com")
    session_response = await client.post("/api/collab/sessions", json={"title": "Draft"})
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "current_content": "Seed"},
    )
    assert response.status_code == 200
    assert 'data: {"delta": "Hello"}' in response.text
    assert 'data: {"delta": " world"}' in response.text
    assert 'data: {"done": true, "total_chars": 11}' in response.text

    assert MockAsyncClient.last_request["url"] == settings.AI_BASE_URL
    assert MockAsyncClient.last_request["headers"]["Authorization"] == "Bearer test-key"
    assert MockAsyncClient.last_request["json"]["model"] == "openai/gpt-4.1-mini"

    history = await client.get(f"/api/collab/sessions/{session_id}/history")
    assert history.status_code == 200
    roles = [item["role"] for item in history.json()]
    assert roles == ["user", "assistant"]

    session = await client.get(f"/api/collab/sessions/{session_id}")
    assert session.status_code == 200
    payload = session.json()
    assert payload["content"] == "Hello world"
    assert payload["ai_chars"] == 11

    versions = await client.get(f"/api/collab/sessions/{session_id}/versions")
    assert versions.status_code == 200
    assert any(version["content"] == "Hello world" and version["source"] == "ai" for version in versions.json())

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["tokens"] == 105
    assert me.json()["reputation"] == 1


async def test_collab_ai_prompt_requires_api_key(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", None)
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    await register_user(client, "writer_no_key", "writer_no_key@example.com")
    session_response = await client.post("/api/collab/sessions", json={"title": "Draft"})
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "current_content": "Seed"},
    )
    assert response.status_code == 200
    assert "ZvenoAI API key is not configured" in response.text


async def test_collab_ai_prompt_requires_model(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "   ")

    await register_user(client, "writer_no_model", "writer_no_model@example.com")
    session_response = await client.post("/api/collab/sessions", json={"title": "Draft"})
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "current_content": "Seed"},
    )
    assert response.status_code == 200
    assert "ZvenoAI model is not configured" in response.text


async def test_collab_ai_prompt_surfaces_upstream_error(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "zveno")
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_MODEL", "openai/gpt-4.1-mini")

    def make_response(method, url, headers, payload):
        return MockStreamResponse(
            400,
            [],
            json_data={"error": {"message": "Invalid model"}},
            text=json.dumps({"error": {"message": "Invalid model"}}),
        )

    MockAsyncClient.response_factory = make_response
    monkeypatch.setattr("app.services.ai.httpx.AsyncClient", MockAsyncClient)

    await register_user(client, "writer_bad_model", "writer_bad_model@example.com")
    session_response = await client.post("/api/collab/sessions", json={"title": "Draft"})
    session_id = session_response.json()["id"]

    response = await client.post(
        f"/api/collab/sessions/{session_id}/prompt",
        json={"prompt": "Finish it", "current_content": "Seed"},
    )
    assert response.status_code == 200
    assert "Invalid model" in response.text
