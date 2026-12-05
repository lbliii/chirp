"""Tests for the chat example — SSE + POST bidirectional communication."""

import asyncio

from chirp.testing import TestClient

_FORM_CT = {"Content-Type": "application/x-www-form-urlencoded"}


def _extract_cookie(response, name: str = "chirp_session") -> str | None:
    """Extract a Set-Cookie value from response headers."""
    for hname, hvalue in response.headers:
        if hname == "set-cookie" and hvalue.startswith(f"{name}="):
            return hvalue.split(";")[0].partition("=")[2]
    return None


async def _login(client, username: str = "alice") -> dict[str, str]:
    """Log in and return headers with session cookie."""
    response = await client.post(
        "/login",
        body=f"username={username}".encode(),
        headers=_FORM_CT,
    )
    cookie = _extract_cookie(response)
    headers: dict[str, str] = {}
    if cookie:
        headers["Cookie"] = f"chirp_session={cookie}"
    return headers


class TestLoginFlow:
    """Login page and session management."""

    async def test_index_redirects_to_login(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 302
            assert "/login" in response.header("location", "")

    async def test_login_page_renders(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/login")
            assert response.status == 200
            assert "Join Chat" in response.text

    async def test_login_sets_session(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/login",
                body=b"username=alice",
                headers=_FORM_CT,
            )
            assert response.status == 302
            assert "/chat" in response.header("location", "")
            assert _extract_cookie(response) is not None

    async def test_empty_username_shows_error(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/login",
                body=b"username=",
                headers=_FORM_CT,
            )
            assert response.status == 200
            assert "required" in response.text.lower()

    async def test_chat_redirects_without_login(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/chat")
            assert response.status == 302
            assert "/login" in response.header("location", "")

    async def test_index_redirects_to_chat_when_logged_in(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.get("/", headers=auth)
            assert response.status == 302
            assert "/chat" in response.header("location", "")


class TestChatPage:
    """Chat page rendering."""

    async def test_chat_page_renders(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.get("/chat", headers=auth)
            assert response.status == 200
            assert "Chat Room" in response.text
            assert "alice" in response.text

    async def test_chat_page_has_sse_connection(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.get("/chat", headers=auth)
            assert 'hx-sse:connect="/chat/events"' in response.text
            assert "htmx.org@4.0.2" in response.text
            assert "htmx-ext-sse" not in response.text


class TestSendMessage:
    """POST /chat/send — message submission."""

    async def test_send_returns_204(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.post(
                "/chat/send",
                body=b"message=hello+world",
                headers={**_FORM_CT, **auth},
            )
            assert response.status == 204

    async def test_empty_message_returns_204(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.post(
                "/chat/send",
                body=b"message=",
                headers={**_FORM_CT, **auth},
            )
            assert response.status == 204

    async def test_send_without_login_returns_401(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/chat/send",
                body=b"message=hello",
                headers=_FORM_CT,
            )
            assert response.status == 401


class TestLogout:
    """POST /logout — session clearing."""

    async def test_logout_clears_session(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.post("/logout", headers=auth)
            assert response.status == 302
            assert "/login" in response.header("location", "")

    async def test_logout_button_in_chat_page(self, example_app) -> None:
        async with TestClient(example_app) as client:
            auth = await _login(client)
            response = await client.get("/chat", headers=auth)
            assert 'action="/logout"' in response.text
            assert "Logout" in response.text


class TestSSEStream:
    """GET /chat/events — SSE message stream."""

    async def test_sse_connects(self, example_app) -> None:
        """SSE endpoint returns event-stream content type."""
        async with TestClient(example_app) as client:
            result = await client.sse("/chat/events", max_events=0, timeout=0.5)
            assert result.status == 200
            assert result.headers.get("content-type") == "text/event-stream"

    async def test_sse_delivers_messages(self, example_app) -> None:
        """Messages sent via POST appear in the SSE stream."""
        async with TestClient(example_app) as client:
            auth = await _login(client)

            sse_task = asyncio.create_task(
                client.sse("/chat/events", max_events=1, request_type="partial")
            )
            await asyncio.sleep(0.2)

            await client.post(
                "/chat/send",
                body=b"message=hello+world",
                headers={**_FORM_CT, **auth},
            )

            result = await asyncio.wait_for(sse_task, timeout=3.0)
            assert len(result.events) == 1
            assert result.events[0].event is None
            assert result.events[0].data.startswith(
                '<hx-partial hx-target="#messages" hx-swap="beforeend">'
            )
            assert "hello world" in result.events[0].data
