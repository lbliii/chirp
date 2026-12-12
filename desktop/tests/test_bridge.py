"""Desktop pages reach application code only through named, typed bridge operations."""

from __future__ import annotations

import contextlib
import json
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest
from chirp_desktop.bridge import Field, NativeBridge, agent_operations, attach
from chirp_desktop.session import WindowSession, serve_window
from httpx import ASGITransport, AsyncClient

from chirp import App, AppConfig


async def _app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"app"})


def _bridge(sent: list[tuple[str, str]]) -> NativeBridge:
    bridge = NativeBridge()

    async def deliver(agent: str, body: str):
        sent.append((agent, body))
        return {"agent": agent, "accepted": True}

    agent_operations(bridge, deliver, redirect="/desktop/chat")

    @bridge.operation(
        "player.seek", fields={"seconds": Field(int), "paused": Field(bool, required=False)}
    )
    def seek(values):
        return dict(values)

    @bridge.operation("broken")
    def broken(values):
        raise RuntimeError("secret detail")

    return bridge


async def _launched(gate: WindowSession):
    gate.authority = "127.0.0.1:32901"
    origin = f"http://{gate.authority}"
    client = AsyncClient(transport=ASGITransport(app=gate), base_url=origin)
    assert (await client.get(gate.launch_path)).status_code == 303
    return client, origin


@pytest.mark.asyncio
async def test_bridge_call_round_trips_inside_the_window() -> None:
    sent: list[tuple[str, str]] = []
    client, origin = await _launched(WindowSession(_app, _bridge(sent)))
    async with contextlib.aclosing(client):
        reply = await client.post(
            "/_perch/bridge/agent.send",
            headers={"origin": origin},
            json={"agent": "studio", "body": "hi"},
        )
        assert reply.status_code == 200
        assert reply.json() == {"ok": True, "result": {"agent": "studio", "accepted": True}}
        assert sent == [("studio", "hi")]
        form = await client.post(
            "/_perch/bridge/agent.send",
            headers={"origin": origin, "accept": "text/html"},
            data={"agent": "studio", "body": "from a form"},
        )
        assert form.status_code == 303
        assert form.headers["location"] == "/desktop/chat"
        typed = await client.post(
            "/_perch/bridge/player.seek",
            headers={"origin": origin},
            data={"seconds": "42", "paused": "on"},
        )
        assert typed.json()["result"] == {"seconds": 42, "paused": True}
        assert (await client.get("/")).text == "app"


@pytest.mark.asyncio
async def test_bridge_refuses_everything_it_was_not_told_about() -> None:
    sent: list[tuple[str, str]] = []
    client, origin = await _launched(WindowSession(_app, _bridge(sent)))
    async with contextlib.aclosing(client):

        def post(path, **kw):
            return client.post(path, headers={"origin": origin, **kw.pop("headers", {})}, **kw)

        assert (await post("/_perch/bridge/os.system", json={})).status_code == 404
        assert (
            await post("/_perch/bridge/agent.send", json={"agent": "a", "body": "x", "cmd": "rm"})
        ).status_code == 400
        assert (await post("/_perch/bridge/agent.send", json={"agent": "a"})).status_code == 400
        assert (
            await post("/_perch/bridge/player.seek", data={"seconds": "1; drop"})
        ).status_code == 400
        assert (
            await post("/_perch/bridge/agent.send", json={"agent": "a", "body": "x" * 4001})
        ).status_code == 400
        assert (
            await post(
                "/_perch/bridge/agent.send",
                content=b"agent=a",
                headers={"content-type": "text/plain"},
            )
        ).status_code == 415
        assert (
            await post(
                "/_perch/bridge/agent.send",
                content=b"x" * 20_000,
                headers={"content-type": "application/json"},
            )
        ).status_code == 413
        assert (await client.get("/_perch/bridge/agent.send")).status_code == 405
        failed = await post("/_perch/bridge/broken", json={})
        assert failed.status_code == 500
        assert "secret" not in failed.text
        # Same cookie, wrong Origin: the window gate stops it before the bridge.
        assert (
            await client.post(
                "/_perch/bridge/agent.send",
                headers={"origin": "http://evil.test"},
                json={"agent": "a", "body": "x"},
            )
        ).status_code == 403
        client.cookies.clear()
        assert (
            await post("/_perch/bridge/agent.send", json={"agent": "a", "body": "x"})
        ).status_code == 403
    assert sent == []


@pytest.mark.asyncio
async def test_window_without_a_bridge_has_no_bridge_paths() -> None:
    client, origin = await _launched(WindowSession(_app))
    async with contextlib.aclosing(client):
        assert (
            await client.post("/_perch/bridge/agent.send", headers={"origin": origin}, json={})
        ).status_code == 404


def test_registration_rejects_unsafe_shapes() -> None:
    bridge = NativeBridge()
    with pytest.raises(ValueError, match="lower_snake_case"):
        bridge.operation("Bad Name")
    with pytest.raises(ValueError, match="single /"):
        bridge.operation("ok", redirect="//evil.test")
    with pytest.raises(TypeError, match="str, int, or bool"):
        Field(dict)
    bridge.operation("ok")(lambda values: {})
    with pytest.raises(ValueError, match="already registered"):
        bridge.operation("ok")


def test_serve_window_serves_the_attached_bridge_over_loopback(tmp_path) -> None:
    app = App(AppConfig(template_dir=tmp_path, htmx=False))

    @app.route("/")
    def index():
        return "home"

    bridge = attach(app, NativeBridge())

    @bridge.operation("echo", fields={"text": Field(str, max_length=20)})
    def echo(values):
        return {"text": values["text"]}

    with serve_window(app, max_request_size=65_536) as url:
        parts = urlsplit(url)
        with contextlib.closing(HTTPConnection(parts.hostname, parts.port, timeout=2)) as conn:
            conn.request("GET", parts.path)
            launched = conn.getresponse()
            launched.read()
            cookie = launched.getheader("set-cookie").split(";", 1)[0]
            conn.request(
                "POST",
                "/_perch/bridge/echo",
                body=json.dumps({"text": "round trip"}),
                headers={
                    "cookie": cookie,
                    "origin": f"http://{parts.netloc}",
                    "content-type": "application/json",
                },
            )
            reply = conn.getresponse()
            assert reply.status == 200
            assert json.loads(reply.read()) == {"ok": True, "result": {"text": "round trip"}}
