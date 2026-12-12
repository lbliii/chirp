"""Native operations: dialogs are the consent, only named calls exist, and closing flushes drafts."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading

import pytest
from chirp_desktop import native as native_module
from chirp_desktop.bridge import BridgeError, Field, NativeBridge
from chirp_desktop.lifecycle import CloseRequest
from chirp_desktop.native import Export, NativeAccess
from chirp_desktop.plume_app import DesktopWiringError, PlumeDesktop, _with_script
from chirp_desktop.session import WindowSession
from httpx import ASGITransport, AsyncClient

from chirp import Response


async def _nothing(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def _client(access: NativeAccess):
    gate = WindowSession(_nothing, access.bridge)
    gate.authority = "127.0.0.1:32901"
    origin = f"http://{gate.authority}"
    client = AsyncClient(
        transport=ASGITransport(app=gate), base_url=origin, headers={"origin": origin}
    )
    assert (await client.get(gate.launch_path)).status_code == 303
    return client


class Dialogs:
    def __init__(self, folder=None, save=None, gate: threading.Event | None = None) -> None:
        self.folder, self.save, self.gate = folder, save, gate

    def pick_folder(self):
        if self.gate is not None:
            self.gate.wait(5)
        return self.folder

    def save_file(self, suggested_name):
        return self.save


class Window:
    def __init__(self, hang: bool = False) -> None:
        self.hang = hang
        self.scripts: list[str] = []
        self.destroyed = threading.Event()

    def evaluate_js(self, script):
        self.scripts.append(script)
        if self.hang:
            threading.Event().wait(5)

    def destroy(self):
        self.destroyed.set()


def _access() -> NativeAccess:
    access = NativeAccess()
    access.folder("project.open")(lambda path, values: {"name": path.name})
    access.export("chat.export", fields={"chat": Field(str, max_length=40)})(
        lambda values: Export(f"chat {values['chat']}", "../../etc/chat.md")
    )
    return access


@pytest.mark.asyncio
async def test_without_a_window_native_dialogs_are_unavailable() -> None:
    client = await _client(_access())
    async with contextlib.aclosing(client):
        reply = await client.post("/_perch/bridge/project.open", json={})
        assert reply.status_code == 503
        assert reply.json() == {
            "ok": False,
            "error": "native dialogs are not available without a window",
        }


@pytest.mark.asyncio
async def test_cancelled_dialog_reports_cancelled_and_writes_nothing(tmp_path) -> None:
    access = _access()
    access.bind_window(Window(), Dialogs(folder=None, save=None))
    client = await _client(access)
    async with contextlib.aclosing(client):
        assert (await client.post("/_perch/bridge/project.open", json={})).json()["result"] == {
            "cancelled": True
        }
        reply = await client.post("/_perch/bridge/chat.export", json={"chat": "a"})
        assert reply.json()["result"] == {"cancelled": True}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.asyncio
async def test_export_saves_only_where_the_user_picked(tmp_path) -> None:
    access = _access()
    target = tmp_path / "picked.md"
    seen: list[str] = []

    class Recording(Dialogs):
        def save_file(self, suggested_name):
            seen.append(suggested_name)
            return target

    access.bind_window(Window(), Recording())
    client = await _client(access)
    async with contextlib.aclosing(client):
        reply = await client.post("/_perch/bridge/chat.export", json={"chat": "b"})
        assert reply.json() == {"ok": True, "result": {"saved": True, "name": "picked.md"}}
        # The page cannot add a path field.
        bad = await client.post("/_perch/bridge/chat.export", json={"chat": "b", "path": "/etc/x"})
        assert bad.status_code == 400
    assert target.read_text() == "chat b"
    assert seen == ["chat.md"]  # the suggested name is stripped to a bare file name


@pytest.mark.asyncio
async def test_a_second_dialog_while_one_is_open_is_refused(tmp_path) -> None:
    gate = threading.Event()
    access = _access()
    access.bind_window(Window(), Dialogs(folder=tmp_path, gate=gate))
    client = await _client(access)
    async with contextlib.aclosing(client):
        first = asyncio.create_task(client.post("/_perch/bridge/project.open", json={}))
        await asyncio.sleep(0.2)
        second = await client.post("/_perch/bridge/project.open", json={})
        gate.set()
        assert second.status_code == 409
        assert (await first).status_code == 200


@pytest.mark.asyncio
async def test_bridge_error_sets_status_without_a_traceback() -> None:
    bridge = NativeBridge()

    @bridge.operation("app.denied")
    def denied(values):
        raise BridgeError(403, "not allowed here")

    access = NativeAccess(bridge)
    client = await _client(access)
    async with contextlib.aclosing(client):
        reply = await client.post("/_perch/bridge/app.denied", json={})
    assert reply.status_code == 403
    assert reply.json() == {"ok": False, "error": "not allowed here"}
    with pytest.raises(ValueError, match="4xx or 5xx"):
        BridgeError(200, "no")


def test_close_waits_for_the_page_flush_then_closes() -> None:
    access = NativeAccess()
    access.flush("composer.draft", fields={"text": Field(str, required=False)})(lambda values: None)
    window = Window()
    access.bind_window(window)
    request = CloseRequest("window-closed")
    assert access.on_close_requested(request) is False
    assert access.on_close_requested(request) is False or window.destroyed.is_set()
    assert window.destroyed.wait(3)
    assert window.scripts == ["window.Perch ? window.Perch.flushAll() : null"]
    assert access.on_close_requested(request) is True  # the close destroy() causes passes through


def test_a_page_that_never_answers_still_closes(monkeypatch) -> None:
    monkeypatch.setattr(native_module, "FLUSH_DEADLINE", 0.2)
    access = NativeAccess()
    access.flush("composer.draft")(lambda values: None)
    window = Window(hang=True)
    access.bind_window(window)
    assert access.on_close_requested(CloseRequest("window-closed")) is False
    assert window.destroyed.wait(2)


def test_close_is_not_held_without_flush_operations() -> None:
    access = _access()
    access.bind_window(Window())
    assert access.on_close_requested(CloseRequest("window-closed")) is True


def test_script_goes_into_full_pages_only_and_keeps_the_csp_nonce() -> None:
    page = Response('<html><head><script nonce="abcdefgh12">x</script></head><body></body></html>')
    added = _with_script(page).body
    assert '<script src="/_perch/perch.js" defer nonce="abcdefgh12"></script>\n</head>' in added
    assert _with_script(Response(added)).body.count("/_perch/perch.js") == 1
    fragment = Response("<li>one</li>")
    assert _with_script(fragment) is fragment
    data = Response(json.dumps({"a": 1})).with_content_type("application/json")
    assert _with_script(data) is data


def test_a_plume_without_a_feature_is_named_before_any_window(tmp_path) -> None:
    def old_route_app(directory, *, prefix="/", **config):
        raise AssertionError("must not be built")

    with pytest.raises(DesktopWiringError, match=r"actions= needs form submissions"):
        PlumeDesktop(tmp_path, actions=object(), route_app=old_route_app)


def test_features_are_forwarded_to_plume(tmp_path) -> None:
    from chirp import App

    got: dict = {}

    def route_app(directory, *, prefix="/", actions=None, loaders=None, services=None, **config):
        got.update(actions=actions, loaders=loaders, services=services, config=config)
        return App()

    loaders, services = object(), object()
    PlumeDesktop(
        tmp_path, loaders=loaders, services=services, route_app=route_app, own_posts=["/x"]
    )
    assert got["loaders"] is loaders
    assert got["services"] is services
    assert got["actions"] is None


def test_run_app_binds_native_access_and_holds_close_for_the_flush(monkeypatch) -> None:
    from contextlib import contextmanager

    from chirp_desktop import host
    from chirp_desktop.native import attach_native

    from chirp import App

    app = App()
    access = NativeAccess()
    access.flush("composer.draft")(lambda values: None)
    attach_native(app, access)
    vetoes: list[str] = []

    @contextmanager
    def fake_serve(app, **kwargs):
        yield "http://127.0.0.1:9/_desktop/ticket"

    captured: dict = {}

    def fake_open(url, **kwargs):
        captured.update(kwargs)
        return "opened"

    monkeypatch.setattr(host, "serve_window", fake_serve)
    monkeypatch.setattr(host, "open_window", fake_open)
    monkeypatch.setitem(
        __import__("sys").modules, "webview", __import__("types").ModuleType("webview")
    )
    from chirp_desktop.lifecycle import Desktop

    mine = Desktop()

    @mine.on_close_requested
    def keep_open_once(request):
        vetoes.append(request.reason)
        return len(vetoes) > 1

    assert host.run_app(app, title="T", desktop=mine, single_instance=False) == "opened"
    window = Window()
    captured["on_window"](window)
    assert captured["on_closing"]() is False  # the app's own hook vetoes first
    assert not window.scripts
    assert captured["on_closing"]() is False  # now the flush holds the close
    assert window.destroyed.wait(3)
    assert window.scripts == ["window.Perch ? window.Perch.flushAll() : null"]
    assert captured["on_closing"]() is True
