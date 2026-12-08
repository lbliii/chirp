from __future__ import annotations

import sys
from contextlib import contextmanager
from types import ModuleType, SimpleNamespace

import pytest
from chirp_desktop import host


class FakeWindow:
    def __init__(self) -> None:
        self.events = SimpleNamespace(loaded=SimpleNamespace(wait=lambda timeout: True))
        self.destroyed = False

    def destroy(self) -> None:
        self.destroyed = True


def install_webview(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, FakeWindow]:
    window = FakeWindow()
    module = ModuleType("webview")
    module.settings = {}
    module.created = []

    def create_window(*args, **kwargs):
        module.created.append((args, kwargs))
        return window

    def start(callback=None, **kwargs):
        module.start_args = (callback, kwargs)
        if callback is not None:
            callback()

    module.create_window = create_window
    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    return module, window


def test_open_window_uses_authenticated_loopback_url_without_starting_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module, _ = install_webview(monkeypatch)
    monkeypatch.setattr(
        host,
        "serve_window",
        lambda *args, **kwargs: pytest.fail("open_window must not start a service"),
    )
    url = "http://127.0.0.1:42831/_desktop/opaque-launch-token"

    assert host.open_window(url, title="Existing service") is None

    assert module.created[0][0] == ("Existing service", url)
    assert module.start_args == (None, {"private_mode": True})
    assert module.settings == {"ALLOW_FILE_URLS": False}


def test_open_window_returns_ready_callback_result_and_closes_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, window = install_webview(monkeypatch)

    result = host.open_window("http://localhost:8123/app", title="Ready", on_ready=lambda w: w)

    assert result is window
    assert window.destroyed


def test_open_window_wraps_gui_startup_in_supplied_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module, _ = install_webview(monkeypatch)
    events = []

    @contextmanager
    def policy():
        events.append("enter")
        yield
        events.append("exit")

    original_start = module.start

    def record_start(*args, **kwargs):
        events.append("start")
        original_start(*args, **kwargs)

    module.start = record_start
    host.open_window("http://127.0.0.1:8000/", title="Policy", window_context=policy())

    assert events == ["enter", "start", "exit"]


def test_open_window_propagates_ready_callback_exception_after_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, window = install_webview(monkeypatch)
    failure = RuntimeError("page assertion failed")

    def fail(_window):
        raise failure

    with pytest.raises(RuntimeError, match="page assertion failed") as caught:
        host.open_window("https://[::1]:9443/app", title="Failure", on_ready=fail)

    assert caught.value is failure
    assert window.destroyed


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/app",
        "http://127.0.0.2.evil.example/app",
        "http://user@localhost/app",
        "http://localhost:/app",
        "http://localhost:70000/app",
        "file:///tmp/app.html",
    ],
)
def test_open_window_rejects_invalid_or_non_loopback_urls(url: str) -> None:
    with pytest.raises(ValueError, match="window URL"):
        host.open_window(url, title="Rejected")
