"""A Plume route tree opens as a working desktop app: posts, live updates and native calls.

These tests serve the app on a real loopback port through serve_window, the same
server the window uses, and never open a window. They need a Plume with form
submissions (Actions) and live data (LiveHub); without one they skip.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import threading
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import pytest
from chirp_desktop.bridge import Field
from chirp_desktop.native import PERCH_SCRIPT_PATH, Export, NativeAccess
from chirp_desktop.plume_app import DesktopWiringError, PlumeDesktop
from chirp_desktop.session import serve_window

plume_plugin = pytest.importorskip("plume.chirp_plugin")
_ROUTE_APP = set(inspect.signature(plume_plugin.route_app).parameters)
needs_forms_and_live = pytest.mark.skipif(
    not {"actions", "live"} <= _ROUTE_APP, reason="needs a Plume with Actions and LiveHub"
)
if {"actions", "live"} <= _ROUTE_APP:
    from plume.actions import Actions, Render
    from plume.live import LiveHub


SAMPLE = Path(__file__).parent / "plume_desk"


class FakeDialogs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.saved_as: list[str] = []

    def pick_folder(self) -> Path | None:
        return self.root

    def save_file(self, suggested_name: str) -> Path | None:
        self.saved_as.append(suggested_name)
        return self.root / suggested_name


class FakeWindow:
    def evaluate_js(self, script: str) -> None:
        return None

    def destroy(self) -> None:
        return None


def _desk(tmp_path: Path) -> tuple[PlumeDesktop, dict[str, list]]:
    seen: dict[str, list] = {"posts": [], "drafts": [], "folders": []}
    actions = Actions()

    @actions.post("/send")
    def send(form, ctx):
        seen["posts"].append(form.get("text", ""))
        return Render(messages=seen["posts"])

    native = NativeAccess()

    @native.folder("project.open")
    def opened(path, values):
        seen["folders"].append(path)
        return {"name": path.name}

    @native.export("chat.export")
    def export(values):
        return Export("# Chat\n" + "\n".join(seen["posts"]), "chat.md")

    @native.flush("composer.draft", fields={"text": Field(str, max_length=4000, required=False)})
    def draft(values):
        seen["drafts"].append(values.get("text", ""))

    desk = PlumeDesktop(SAMPLE, actions=actions, live=LiveHub(), native=native)
    native.bind_window(FakeWindow(), FakeDialogs(tmp_path))
    return desk, seen


class Window:
    """A tiny HTTP client that holds the window cookie, like the webview does."""

    def __init__(self, url: str) -> None:
        parts = urlsplit(url)
        self.host, self.port, self.origin = parts.hostname, parts.port, f"http://{parts.netloc}"
        status, headers, _ = self.request("GET", parts.path, cookie=False)
        assert status == 303
        self.cookie = headers["set-cookie"].split(";", 1)[0]

    def request(self, method, path, body=None, headers=None, *, cookie=True):
        sent = dict(headers or {})
        if cookie:
            sent["cookie"] = self.cookie
        with contextlib.closing(HTTPConnection(self.host, self.port, timeout=5)) as conn:
            conn.request(method, path, body=body, headers=sent)
            reply = conn.getresponse()
            return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()

    def post_form(self, path, fields, **headers):
        headers = {"content-type": "application/x-www-form-urlencoded", **headers}
        return self.request("POST", path, urlencode(fields), headers)

    def bridge(self, name, values=None, *, origin=True):
        headers = {"content-type": "application/json", "accept": "application/json"}
        if origin:
            headers["origin"] = self.origin
        status, _, body = self.request(
            "POST", f"/_perch/bridge/{name}", json.dumps(values or {}), headers
        )
        return status, json.loads(body or b"{}")


@needs_forms_and_live
def test_plume_app_runs_handler_stream_and_native_calls_in_the_window(tmp_path) -> None:
    desk, seen = _desk(tmp_path)
    with serve_window(desk.app, max_request_size=65_536) as url:
        window = Window(url)

        status, _, page = window.request("GET", "/")
        html = page.decode()
        assert status == 200
        assert f'<script src="{PERCH_SCRIPT_PATH}" defer></script>' in html
        assert "data-plume-live" in html
        assert "/_plume/plume.js" in html
        status, headers, script = window.request("GET", PERCH_SCRIPT_PATH)
        assert status == 200
        assert headers["content-type"].startswith("text/javascript")
        assert b"window.Perch" in script

        # The Python handler runs and its block comes back, no full page.
        status, headers, body = window.post_form(
            "/send",
            {"text": "hello"},
            origin=window.origin,
            **{"x-plume": "1", "x-plume-page": "/"},
        )
        assert status == 200, body
        assert b"<li>hello</li>" in body
        assert b"<html" not in body
        assert seen["posts"] == ["hello"]
        # Same post from another origin, or without the window cookie, never reaches it.
        assert window.post_form("/send", {"text": "x"}, origin="http://evil.test")[0] == 403
        assert (
            window.request("POST", "/send", "text=x", {"origin": window.origin}, cookie=False)[0]
            == 403
        )
        assert seen["posts"] == ["hello"]

        # The live stream on the page URL carries a publish from another thread.
        frames: list[dict] = []
        hello = threading.Event()
        done = threading.Event()

        def listen() -> None:
            conn = HTTPConnection(window.host, window.port, timeout=5)
            try:
                conn.request(
                    "GET",
                    "/?plume-live=1",
                    headers={"cookie": window.cookie, "accept": "text/event-stream"},
                )
                reply = conn.getresponse()
                assert reply.status == 200
                while not done.is_set():
                    line = reply.fp.readline()
                    if not line:
                        break
                    if line.startswith(b"data:"):
                        frame = json.loads(line[5:])
                        frames.append(frame)
                        if frame.get("m") == "hello":
                            hello.set()
                        elif frame.get("s") == "status_feed":
                            done.set()
            finally:
                conn.close()

        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        assert hello.wait(5)
        assert desk.publish("desk/status", "running") is True
        assert done.wait(5)
        listener.join(5)
        update = next(f for f in frames if f.get("s") == "status_feed")
        assert "running" in update["html"]

        # Native operations: folder pick, export through the save dialog, draft flush.
        assert window.bridge("project.open") == (
            200,
            {"ok": True, "result": {"name": tmp_path.name}},
        )
        status, reply = window.bridge("chat.export")
        assert status == 200
        assert reply["result"] == {"saved": True, "name": "chat.md"}
        assert (tmp_path / "chat.md").read_text() == "# Chat\nhello"
        assert window.bridge("composer.draft", {"text": "half a thought"})[0] == 200
        assert seen["drafts"] == ["half a thought"]
        assert window.bridge("files.delete")[0] == 404
        assert window.bridge("project.open", origin=False)[0] == 403

    # After the window closes the hub is shut and publishing is a no-op.
    assert desk.live.connection_count == 0
    assert desk.publish("desk/status", "late") is False


@pytest.mark.skipif("loaders" not in _ROUTE_APP, reason="needs a Plume with Python data loaders")
def test_loader_reads_python_data_in_the_window(tmp_path) -> None:
    from plume.loaders import Loaders

    (tmp_path / "page.plume").write_text(
        '@plume 1\ntitle = "Loaded"\n\n@data\n[greeting]\ntype = "str"\nload = "greeting"\n\n'
        "@layout\n<p id=greeting>{{ greeting }}</p>\n",
        encoding="utf-8",
    )
    loaders = Loaders()
    calls: list[str] = []

    @loaders.get("greeting")
    def greeting(ctx):
        calls.append("greeting")
        return f"hello from {ctx.services['name']}"

    desk = PlumeDesktop(tmp_path, loaders=loaders, services={"name": "python"})
    with serve_window(desk.app, max_request_size=65_536) as url:
        status, _, body = Window(url).request("GET", "/")
    assert status == 200
    assert b"hello from python" in body
    assert calls == ["greeting"]


@needs_forms_and_live
def test_post_without_a_handler_fails_before_any_window() -> None:
    with pytest.raises(DesktopWiringError, match="/send"):
        PlumeDesktop(SAMPLE, live=LiveHub())


@needs_forms_and_live
def test_a_handwritten_post_route_can_be_declared() -> None:
    desk = PlumeDesktop(SAMPLE, live=LiveHub(), own_posts=["/send"])
    assert desk.app is not None


@needs_forms_and_live
def test_live_tree_without_a_hub_fails_before_any_window() -> None:
    with pytest.raises(DesktopWiringError, match="@live"):
        PlumeDesktop(SAMPLE, actions=_send_actions())


def _send_actions() -> Any:
    actions = Actions()
    actions.post("/send")(lambda form, ctx: Render())
    return actions


@needs_forms_and_live
def test_publish_before_serving_is_refused_quietly() -> None:
    desk = PlumeDesktop(SAMPLE, actions=_send_actions(), live=LiveHub())
    assert desk.publish("desk/status", "early") is False
