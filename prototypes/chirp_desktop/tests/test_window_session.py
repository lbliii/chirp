"""The launch URL belongs to one window, and the loopback server enforces it."""

from __future__ import annotations

import contextlib
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

import pytest
from chirp_desktop.session import WindowSession, serve_window
from httpx import ASGITransport, AsyncClient

from chirp import App, AppConfig, Template


@pytest.mark.asyncio
async def test_private_window() -> None:
    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"private"})

    gate = WindowSession(app)
    gate.authority = "127.0.0.1:32901"
    origin = f"http://{gate.authority}"

    async with AsyncClient(transport=ASGITransport(app=gate), base_url=origin) as client:
        assert (await client.get("/")).status_code == 403
        assert (
            await client.get(gate.launch_path, headers={"host": "wrong.test"})
        ).status_code == 403
        first = await client.get(gate.launch_path)
        assert first.status_code == 303
        cookie = SimpleCookie(first.headers["set-cookie"])["chirp_window"]
        assert cookie["httponly"]
        assert cookie["samesite"] == "Strict"
        assert (await client.get("/")).text == "private"
        assert (await client.post("/", headers={"origin": origin})).status_code == 200
        assert (
            await client.post("/", headers={"origin": "http://127.0.0.1:32902"})
        ).status_code == 403
        assert (await client.post("/")).status_code == 403
        client.cookies.clear()
        assert (await client.get(gate.launch_path)).status_code == 403


def test_serve_window_grants_one_loopback_session(tmp_path) -> None:
    (tmp_path / "index.html").write_text("<html><body><p>Hi</p></body></html>", encoding="utf-8")
    app = App(AppConfig(template_dir=tmp_path, htmx=False))

    @app.route("/")
    def index():
        return Template("index.html")

    with serve_window(app, max_request_size=65_536) as url:
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1"
        assert parts.path.startswith("/_desktop/")

        with contextlib.closing(HTTPConnection(parts.hostname, parts.port, timeout=2)) as blocked:
            blocked.request("GET", "/")
            denied = blocked.getresponse()
            denied.read()
            assert denied.status == 403

        with contextlib.closing(HTTPConnection(parts.hostname, parts.port, timeout=2)) as ticket:
            ticket.request("GET", parts.path)
            launched = ticket.getresponse()
            launched.read()
            assert launched.status == 303
            cookie = launched.getheader("set-cookie")
            assert cookie is not None
            token = cookie.split(";", 1)[0]

        with contextlib.closing(HTTPConnection(parts.hostname, parts.port, timeout=2)) as page:
            page.request("GET", "/", headers={"Cookie": token})
            body = page.getresponse()
            assert body.status == 200
            assert b"<p>Hi</p>" in body.read()

        with contextlib.closing(HTTPConnection(parts.hostname, parts.port, timeout=2)) as replay:
            replay.request("GET", parts.path)
            reused = replay.getresponse()
            reused.read()
            assert reused.status == 403
