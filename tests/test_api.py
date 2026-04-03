from httpx import ASGITransport, AsyncClient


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
