"""Window close drains an open SSE stream, and a second launch focuses the first."""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from http.client import HTTPConnection
from pathlib import Path
from types import ModuleType, SimpleNamespace
from urllib.parse import urlsplit

import pytest
from chirp_desktop.host import open_window, run_app
from chirp_desktop.instance import InstanceError, InstanceGuard
from chirp_desktop.lifecycle import (
    WINDOW_CLOSED,
    CloseRequest,
    CloseState,
    Desktop,
    ShutdownPath,
    closing_reason,
    install_shutdown_signals,
)
from chirp_desktop.session import _stop_window_server, serve_window

from chirp import App, AppConfig, EventStream

_REPO = Path(__file__).resolve().parents[1]


class _StuckServer:
    def stop(self, timeout: float) -> None:
        raise TimeoutError(f"still running after {timeout}")

    _failure = None


class _Closing:
    def __init__(self) -> None:
        self.handlers: list[Callable[[], bool]] = []

    def __iadd__(self, handler: Callable[[], bool]) -> _Closing:
        self.handlers.append(handler)
        return self


def _install_webview(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, SimpleNamespace]:
    window = SimpleNamespace(
        events=SimpleNamespace(
            loaded=SimpleNamespace(wait=lambda timeout: True), closing=_Closing()
        ),
        destroy=lambda: None,
        show=lambda: None,
        restore=lambda: None,
    )
    module = ModuleType("webview")
    module.settings = {}
    module.created = []

    def create_window(*args, **kwargs):  # type: ignore[no-untyped-def]
        module.created.append((args, kwargs))
        return window

    def start(callback=None, **kwargs):  # type: ignore[no-untyped-def]
        module.start_args = (callback, kwargs)
        if callback is not None:
            callback()

    module.create_window = create_window
    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    return module, window


def test_shutdown_deadline_logs_the_reason_and_stops_waiting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state = CloseState()
    state.reason = "sigterm"
    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match="did not stop"):
        _stop_window_server(_StuckServer(), state)  # type: ignore[arg-type]
    assert "7.0" in caplog.text
    assert "sigterm" in caplog.text


@pytest.mark.issue(1107)
def test_user_close_and_signals_use_one_shutdown_path() -> None:
    destroyed: list[object] = []

    class Window:
        def destroy(self) -> None:
            destroyed.append(self)

    window = Window()
    user = ShutdownPath(CloseState(), None, None, lambda: window)
    assert user.on_gui_close() is True
    assert user.accepted == WINDOW_CLOSED
    assert user.state.reason == WINDOW_CLOSED
    assert destroyed == []

    def veto(_request: CloseRequest) -> bool:
        return False

    forced = ShutdownPath(CloseState(), None, veto, lambda: window)
    assert forced.on_gui_close() is False
    assert forced.accepted is None
    forced.on_signal("sigterm")
    assert forced.accepted == "sigterm"
    assert forced.state.reason == "sigterm"
    assert destroyed == [window]
    # The close event fired by destroy() must not veto a signal that already won.
    assert forced.on_gui_close() is True

    desktop = Desktop()

    @desktop.on_close_requested
    def keep_open(request: CloseRequest) -> bool:
        assert request.reason == WINDOW_CLOSED
        return False

    vetoed = ShutdownPath(CloseState(), desktop, None, lambda: None)
    assert vetoed.on_gui_close() is False
    vetoed.on_signal("sigint")
    assert vetoed.accepted == "sigint"

    seen: list[str] = []
    restore = install_shutdown_signals(seen.append)
    try:
        term = signal.getsignal(signal.SIGTERM)
        interrupt = signal.getsignal(signal.SIGINT)
        assert callable(term)
        assert callable(interrupt)
        term(signal.SIGTERM, None)
        interrupt(signal.SIGINT, None)
    finally:
        restore()
    assert seen == ["sigterm", "sigint"]


def test_async_close_hook_is_rejected() -> None:
    desktop = Desktop()

    async def later(_request: CloseRequest) -> bool:
        return False

    desktop.on_close_requested(later)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="GUI thread"):
        desktop.allow(CloseRequest(WINDOW_CLOSED))


def test_open_window_registers_a_closing_veto(monkeypatch: pytest.MonkeyPatch) -> None:
    module, window = _install_webview(monkeypatch)

    def start(callback: object = None, **_kwargs: object) -> None:
        module.results = [handler() for handler in window.events.closing.handlers]

    module.start = start
    open_window("http://127.0.0.1:9/", title="Veto", on_closing=lambda: False)
    assert module.results == [False]


@pytest.mark.issue(1107)
def test_second_launch_focuses_without_starting_a_server(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_webview(monkeypatch)
    directory = _instance_dir()
    process = _hold(directory)
    try:
        _expect_line(process, b"ready\n")

        def fail_serve(*_args: object, **_kwargs: object) -> Iterator[str]:
            raise AssertionError("a second launch must not start a server")

        monkeypatch.setattr("chirp_desktop.host.serve_window", fail_serve)
        app = App(AppConfig(template_dir=directory, htmx=False))
        assert (
            run_app(
                app,
                title="Notes",
                bundle_id="com.example.notes",
                data_dir=directory,
            )
            is None
        )
        assert "already open" in capsys.readouterr().err
        assert _expect_line(process, b"focused\n") == b"focused\n"
    finally:
        _stop_holder(process)
        _remove(directory)


def test_single_instance_can_be_turned_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_webview(monkeypatch)
    started: list[str] = []

    def fake_serve(*_args: object, **_kwargs: object) -> Iterator[str]:
        from contextlib import contextmanager

        @contextmanager
        def _serve() -> Iterator[str]:
            started.append("serve")
            yield "http://127.0.0.1:9/_desktop/token"

        return _serve()

    def fail_guard(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("single_instance false must not take the lock")

    monkeypatch.setattr("chirp_desktop.host.serve_window", fake_serve)
    monkeypatch.setattr("chirp_desktop.host.InstanceGuard", fail_guard)
    app = App(AppConfig(template_dir=tmp_path, htmx=False))
    assert (
        run_app(
            app,
            title="Notes",
            bundle_id="com.example.notes",
            data_dir=tmp_path,
            single_instance=False,
        )
        is None
    )
    assert started == ["serve"]


def test_owner_socket_is_private_and_removed_on_exit() -> None:
    directory = _instance_dir()
    try:
        guard = InstanceGuard(directory, on_focus=lambda: None)
        assert guard.acquire()
        sock = directory / "instance.sock"
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(sock.stat().st_mode) & 0o077 == 0
        guard.release()
        assert not sock.exists()
        assert not (directory / "instance.lock").exists()
    finally:
        _remove(directory)


def test_stale_socket_file_is_replaced() -> None:
    directory = _instance_dir()
    try:
        (directory / "instance.sock").write_bytes(b"stale")
        guard = InstanceGuard(directory, on_focus=lambda: None)
        assert guard.acquire()
        assert stat.S_ISSOCK((directory / "instance.sock").stat().st_mode)
        guard.release()
    finally:
        _remove(directory)


@pytest.mark.issue(1107)
def test_killed_owner_is_replaced() -> None:
    directory = _instance_dir()
    process = _hold(directory)
    try:
        _expect_line(process, b"ready\n")
        process.kill()
        process.wait(timeout=5)
        guard = InstanceGuard(directory, on_focus=lambda: None)
        assert guard.acquire()
        guard.release()
        assert not (directory / "instance.sock").exists()
        assert not (directory / "instance.lock").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        _remove(directory)


def test_locked_instance_without_a_socket_reports_the_failure() -> None:
    directory = _instance_dir()
    lock = directory / "instance.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        guard = InstanceGuard(directory, on_focus=lambda: None)
        with pytest.raises(InstanceError, match="did not accept focus"):
            guard.acquire()
    finally:
        os.close(fd)
        _remove(directory)


@pytest.mark.issue(1107)
def test_open_sse_stream_releases_the_port_and_joins_the_thread(tmp_path: Path) -> None:
    app = App(AppConfig(template_dir=tmp_path, htmx=False))
    drained: list[object] = []
    shutdowns: list[str | None] = []
    finished = threading.Event()

    @app.on_shutdown
    def remember_shutdown() -> None:
        shutdowns.append(closing_reason())

    @app.route("/events")
    def events():
        async def generate():
            try:
                yield "open"
                while True:
                    await asyncio.sleep(3600)
                    yield "still-open"
            finally:
                finished.set()

        return EventStream(generate())

    async def observe(scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] == "pounce.worker.draining":
            drained.append(scope.get("reason"))
        await app(scope, receive, send)

    started = threading.Event()
    opened = threading.Event()
    errors: list[BaseException] = []
    port = 0
    reader: threading.Thread | None = None

    body = bytearray()

    def read_stream(host: str, stream_port: int, cookie: str) -> None:
        try:
            connection = HTTPConnection(host, stream_port, timeout=5)
            connection.request("GET", "/events", headers={"Cookie": cookie})
            response = connection.getresponse()
            started.set()
            try:
                # read(n) waits until n bytes or EOF. One SSE event is shorter
                # than a large n, so read a byte at a time and keep the stream open.
                while True:
                    piece = response.read(1)
                    if not piece:
                        break
                    body.extend(piece)
                    if not opened.is_set() and b"data: open" in body:
                        opened.set()
            except ConnectionError:
                return
            connection.close()
        except Exception as exc:
            errors.append(exc)
            started.set()

    try:
        with serve_window(observe, max_request_size=65_536) as url:
            parts = urlsplit(url)
            assert parts.hostname is not None
            assert parts.port is not None
            port = parts.port
            ticket = HTTPConnection(parts.hostname, parts.port, timeout=2)
            try:
                ticket.request("GET", parts.path)
                launched = ticket.getresponse()
                launched.read()
                cookie = launched.getheader("set-cookie")
            finally:
                ticket.close()
            assert launched.status == 303
            assert cookie is not None
            token = cookie.split(";", 1)[0]
            reader = threading.Thread(
                target=read_stream,
                args=(parts.hostname, parts.port, token),
                daemon=True,
            )
            reader.start()
            assert started.wait(5)
            assert opened.wait(2)
            assert errors == []
    finally:
        if reader is not None:
            reader.join(8)

    assert errors == []
    assert b"data: open" in bytes(body)
    assert drained == [WINDOW_CLOSED]
    assert shutdowns == [WINDOW_CLOSED]
    assert finished.wait(2)
    assert not reader.is_alive()
    _assert_port_closed(port)
    assert not any(
        thread.name == "pounce-embedded" and thread.is_alive() for thread in threading.enumerate()
    )


def _assert_port_closed(port: int) -> None:
    probe = socket.socket()
    probe.settimeout(0.2)
    try:
        try:
            probe.connect(("127.0.0.1", port))
        except ConnectionRefusedError:
            return
        raise AssertionError(f"127.0.0.1:{port} is still accepting connections")
    finally:
        probe.close()


def _instance_dir() -> Path:
    directory = Path(tempfile.mkdtemp(prefix="c1107-"))
    if len(os.fsencode(directory / "instance.sock")) >= 104:
        _remove(directory)
        raise RuntimeError(f"temporary socket path is too long: {directory}")
    return directory


def _env() -> dict[str, str]:
    env = os.environ.copy()
    roots = [str(_REPO / "src"), str(_REPO / "desktop")]
    existing = env.get("PYTHONPATH")
    if existing:
        roots.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(roots)
    return env


def _hold(directory: Path) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys\n"
            "from chirp_desktop.instance import _hold_until_stdin\n"
            "_hold_until_stdin(sys.argv[1])\n",
            str(directory),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_env(),
    )


def _expect_line(process: subprocess.Popen[bytes], expected: bytes) -> bytes:
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], 5)
    assert ready, _stderr(process)
    line = process.stdout.readline()
    assert line == expected, _stderr(process)
    return line


def _stderr(process: subprocess.Popen[bytes]) -> str:
    if process.stderr is None:
        return ""
    os.set_blocking(process.stderr.fileno(), False)
    data = process.stderr.read() or b""
    return data.decode("utf-8", errors="replace")


def _stop_holder(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    if process.stdin is not None:
        process.stdin.write(b"\n")
        process.stdin.close()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _remove(directory: Path) -> None:
    for child in directory.iterdir() if directory.exists() else []:
        child.unlink(missing_ok=True)
    directory.rmdir() if directory.exists() else None
