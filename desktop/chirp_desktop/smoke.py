"""Windowless smoke for a frozen macOS desktop app.

The supported command's ``smoke`` subcommand builds the fixture, launches it
with ``--service``, and writes ``desktop-smoke.json``. Size and startup are
recorded. They are not compared to a budget.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from http.client import HTTPConnection
from pathlib import Path
from typing import IO, BinaryIO
from urllib.parse import SplitResult, urlsplit

from chirp.packaging import IDENTITY
from chirp_desktop.cli import Project

PAGE_MARKER = "desktop-smoke-ready"
SSE_MARKER = "desktop-smoke-event"
FORM_MARKER = "desktop-smoke-noted: ping"
_HTMX_SRC = re.compile(r'src="(/_chirp/assets/htmx\.org@4\.0\.2/[^"]+)"[^>]*data-chirp="htmx"')
_SCHEMA_KEYS = (
    "schema",
    "app_bytes",
    "zip_bytes",
    "cold_launch_s",
    "warm_launch_s",
    "idle_rss_bytes",
    "rendered_rss_bytes",
    "phases",
)


class SmokeError(RuntimeError):
    """One named smoke check did not pass. ``check`` is the field or assertion."""

    def __init__(self, check: str, detail: str) -> None:
        self.check = check
        super().__init__(f"{check} failed: {detail}")


@dataclass(frozen=True, slots=True)
class TcpSocket:
    """One TCP endpoint owned by the service process."""

    local_host: str
    remote_host: str | None
    state: str


@dataclass(frozen=True, slots=True)
class SmokeReport:
    """Measurements for one cold launch and one warm launch."""

    app_bytes: int
    zip_bytes: int
    cold_launch_s: float
    warm_launch_s: float
    idle_rss_bytes: int
    rendered_rss_bytes: int
    import_s: float
    listen_s: float
    first_byte_s: float
    frozen: bool
    gil_enabled: bool | None

    def as_json(self) -> dict[str, object]:
        """Return the ``chirp.desktop-smoke/1`` document, without check flags."""
        payload: dict[str, object] = {
            "schema": "chirp.desktop-smoke/1",
            "app_bytes": self.app_bytes,
            "zip_bytes": self.zip_bytes,
            "cold_launch_s": _seconds(self.cold_launch_s),
            "warm_launch_s": _seconds(self.warm_launch_s),
            "idle_rss_bytes": self.idle_rss_bytes,
            "rendered_rss_bytes": self.rendered_rss_bytes,
            "phases": {
                "import_s": _seconds(self.import_s),
                "listen_s": _seconds(self.listen_s),
                "first_byte_s": _seconds(self.first_byte_s),
            },
        }
        return payload

    def text(self) -> str:
        payload = self.as_json()
        phases = payload["phases"]
        if not isinstance(phases, dict):
            raise SmokeError("listen", "The smoke report lost its phase timings.")
        gil = "null" if self.gil_enabled is None else str(self.gil_enabled).lower()
        lines = [
            "schema: chirp.desktop-smoke/1",
            f"app_bytes: {payload['app_bytes']}",
            f"zip_bytes: {payload['zip_bytes']}",
            f"cold_launch_s: {payload['cold_launch_s']}",
            f"warm_launch_s: {payload['warm_launch_s']}",
            f"idle_rss_bytes: {payload['idle_rss_bytes']}",
            f"rendered_rss_bytes: {payload['rendered_rss_bytes']}",
            f"import_s: {phases['import_s']}",
            f"listen_s: {phases['listen_s']}",
            f"first_byte_s: {phases['first_byte_s']}",
            f"frozen: {str(self.frozen).lower()}",
            f"gil_enabled: {gil}",
            "budgets: recorded, not enforced",
            "",
        ]
        return "\n".join(lines)

    def summary(self) -> str:
        payload = self.as_json()
        phases = payload["phases"]
        if not isinstance(phases, dict):
            raise SmokeError("listen", "The smoke report lost its phase timings.")
        rows = (
            ("app_bytes", payload["app_bytes"]),
            ("zip_bytes", payload["zip_bytes"]),
            ("cold_launch_s", payload["cold_launch_s"]),
            ("warm_launch_s", payload["warm_launch_s"]),
            ("idle_rss_bytes", payload["idle_rss_bytes"]),
            ("rendered_rss_bytes", payload["rendered_rss_bytes"]),
            ("import_s", phases["import_s"]),
            ("listen_s", phases["listen_s"]),
            ("first_byte_s", phases["first_byte_s"]),
        )
        lines = [
            "### Desktop frozen smoke",
            "",
            "Windowless service on macOS arm64. Size and startup are recorded and not enforced.",
            "This job is separate from the signed desktop release workflow.",
            "",
            "| Field | Value |",
            "| --- | --- |",
            *(f"| {name} | {value} |" for name, value in rows),
            "",
            "Checks passed: frozen, GIL off, page, form, SSE, loopback only, clean shutdown.",
            "",
        ]
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class _Sample:
    launch_s: float
    first_byte_s: float
    import_s: float
    listen_s: float
    idle_rss: int
    rendered_rss: int
    frozen: bool
    gil_enabled: bool | None


def run_frozen_smoke(project: Project, output: Path) -> SmokeReport:
    """Build ``project`` on macOS arm64 and write the smoke report."""
    if project.kind != "app":
        raise ValueError(
            f"{IDENTITY.command} smoke serves an app project without a window. "
            "An entry project owns its process, so it is not launched with --service."
        )
    if sys.platform != "darwin":
        raise ValueError(
            "The frozen desktop smoke builds a macOS arm64 .app and requires Darwin. "
            f"This host is {sys.platform}. The service checks also run under pytest "
            "without PyInstaller."
        )
    machine = platform.machine().lower()
    if machine not in {"arm64", "aarch64"}:
        raise ValueError(
            "The frozen desktop smoke requires a macOS arm64 host. "
            f"This machine is {platform.machine()}."
        )
    if sysconfig.get_config_var("Py_GIL_DISABLED") != 1:
        raise ValueError(
            "The frozen desktop smoke requires the free-threaded build (3.14t) "
            "so it can record that the GIL is disabled."
        )
    from chirp_desktop.build import build_bundle

    bundle = build_bundle(project)
    binary = _app_executable(bundle, project.name)
    report = exercise_service(
        [str(binary), "--service"],
        app_dir=bundle,
        cwd=project.root,
        require_frozen=True,
        require_gil_off=True,
        ready_timeout=90,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report.as_json(), indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"report: {output}\n{report.text()}")
    _append_summary(report.summary())
    return report


def note_failure(exc: SmokeError) -> None:
    """Record a failed check on the GitHub job summary when that file exists."""
    _append_summary(
        "\n".join(
            [
                "### Desktop frozen smoke",
                "",
                f"`{exc.check}` failed. Size and startup budgets are not enforced.",
                "",
                str(exc),
                "",
            ]
        )
    )


def exercise_service(
    command: list[str],
    *,
    app_dir: Path,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    require_frozen: bool,
    require_gil_off: bool,
    ready_timeout: float = 45,
    page_marker: str = PAGE_MARKER,
) -> SmokeReport:
    """Launch ``command`` twice and return size plus cold and warm timings.

    The first launch is cold and the second is warm. Both must render the
    page. ``import_s`` and ``listen_s`` come from the cold process and are
    seconds since its first Python lines. ``first_byte_s``, ``cold_launch_s``,
    and ``warm_launch_s`` are seconds from process spawn.
    """
    app_bytes = directory_bytes(app_dir)
    zipped = zip_bytes(app_dir)
    cold = _launch(
        command,
        cwd=cwd,
        env=env,
        require_frozen=require_frozen,
        require_gil_off=require_gil_off,
        ready_timeout=ready_timeout,
        page_marker=page_marker,
        label="cold",
    )
    warm = _launch(
        command,
        cwd=cwd,
        env=env,
        require_frozen=require_frozen,
        require_gil_off=require_gil_off,
        ready_timeout=ready_timeout,
        page_marker=page_marker,
        label="warm",
    )
    return SmokeReport(
        app_bytes=app_bytes,
        zip_bytes=zipped,
        cold_launch_s=cold.launch_s,
        warm_launch_s=warm.launch_s,
        idle_rss_bytes=cold.idle_rss,
        rendered_rss_bytes=cold.rendered_rss,
        import_s=cold.import_s,
        listen_s=cold.listen_s,
        first_byte_s=cold.first_byte_s,
        frozen=cold.frozen,
        gil_enabled=cold.gil_enabled,
    )


def directory_bytes(root: Path) -> int:
    """Sum the sizes of regular files under ``root``. Symlinks are not followed."""
    if not root.is_dir():
        raise SmokeError("size", f"{root} is not an app directory.")
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            path = Path(dirpath) / name
            try:
                info = path.lstat()
            except OSError as exc:
                raise SmokeError("size", f"Could not read {path}.") from exc
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def zip_bytes(root: Path) -> int:
    """Return the size of a zip of ``root``. macOS uses ``ditto``."""
    if not root.is_dir():
        raise SmokeError("size", f"{root} is not an app directory.")
    with tempfile.TemporaryDirectory(prefix="chirp-desktop-zip-") as tmp:
        dest = Path(tmp) / "app.zip"
        if sys.platform == "darwin" and shutil.which("ditto"):
            try:
                subprocess.run(
                    ["ditto", "-c", "-k", "--keepParent", str(root), str(dest)],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            except subprocess.CalledProcessError as exc:
                detail = (exc.stderr or exc.stdout or "").strip()
                raise SmokeError("size", f"ditto could not zip the app. {detail}".strip()) from exc
        else:
            with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
                    for name in filenames:
                        path = Path(dirpath) / name
                        if path.is_file() and not path.is_symlink():
                            arcname = Path(root.name) / path.relative_to(root)
                            archive.write(path, arcname.as_posix())
        if not dest.is_file():
            raise SmokeError("size", "The app zip was not written.")
        return dest.stat().st_size


def require_page(body: str, marker: str = PAGE_MARKER) -> None:
    """Fail the ``page`` check when the rendered document is missing a marker."""
    missing: list[str] = []
    if marker not in body:
        missing.append(f"rendered marker {marker}")
    if 'hx-post="/note"' not in body:
        missing.append("htmx form")
    if 'sse-connect="/events"' not in body:
        missing.append("SSE hook")
    if 'data-chirp="htmx"' not in body:
        missing.append("managed htmx")
    if missing:
        detail = "The page is missing " + ", ".join(missing) + f". {_snippet(body)}"
        raise SmokeError("page", detail)


def assert_loopback_sockets(sockets: list[TcpSocket]) -> None:
    """Require a loopback listener and no connection to any other host."""
    if not sockets:
        raise SmokeError("loopback", "The service process has no TCP sockets.")
    listening = False
    for item in sockets:
        if not _is_loopback(item.local_host):
            raise SmokeError(
                "loopback",
                f"non-loopback socket {item.local_host} ({item.state}).",
            )
        if item.state == "LISTEN":
            listening = True
            continue
        remote = item.remote_host
        if remote and not _is_unspecified(remote) and not _is_loopback(remote):
            raise SmokeError(
                "loopback",
                f"non-loopback connection to {remote} ({item.state}).",
            )
    if not listening:
        raise SmokeError("loopback", "The service process is not listening on a TCP port.")


def sockets_from_lsof(text: str) -> list[TcpSocket]:
    """Parse ``lsof -F nT`` output into sockets. Extra ``T`` fields are ignored."""
    sockets: list[TcpSocket] = []
    pending = ""
    for line in text.splitlines():
        if line.startswith("n"):
            pending = line[1:]
            continue
        if line.startswith("TST=") and pending:
            sockets.append(_socket_from_endpoint(pending, line.removeprefix("TST=")))
            pending = ""
    return sockets


def sockets_from_proc_text(inodes: set[str], tcp: str, tcp6: str = "") -> list[TcpSocket]:
    """Parse ``/proc/net/tcp`` rows whose inode is in ``inodes``."""
    sockets: list[TcpSocket] = []
    sockets.extend(_sockets_from_proc_table(inodes, tcp, "v4"))
    sockets.extend(_sockets_from_proc_table(inodes, tcp6, "v6"))
    return sockets


def assert_port_closed(host: str, port: int) -> None:
    """Fail the ``shutdown`` check when ``host:port`` still accepts a connection."""
    sock = socket.socket()
    sock.settimeout(0.5)
    try:
        try:
            sock.connect((host, port))
        except OSError:
            return
        raise SmokeError(
            "shutdown",
            f"{host}:{port} is still accepting connections after shutdown.",
        )
    finally:
        sock.close()


def _launch(
    command: list[str],
    *,
    cwd: Path | None,
    env: Mapping[str, str] | None,
    require_frozen: bool,
    require_gil_off: bool,
    ready_timeout: float,
    page_marker: str,
    label: str,
) -> _Sample:
    try:
        return _launch_once(
            command,
            cwd=cwd,
            env=env,
            require_frozen=require_frozen,
            require_gil_off=require_gil_off,
            ready_timeout=ready_timeout,
            page_marker=page_marker,
        )
    except SmokeError as exc:
        if label == "cold":
            raise
        prefix = f"{exc.check} failed: "
        message = str(exc)
        detail = message[len(prefix) :] if message.startswith(prefix) else message
        raise SmokeError(exc.check, f"warm launch: {detail}") from exc


def _launch_once(
    command: list[str],
    *,
    cwd: Path | None,
    env: Mapping[str, str] | None,
    require_frozen: bool,
    require_gil_off: bool,
    ready_timeout: float,
    page_marker: str,
) -> _Sample:
    ready_dir = Path(tempfile.mkdtemp(prefix="chirp-desktop-smoke-"))
    os.chmod(ready_dir, 0o700)
    ready_path = ready_dir / "ready.json"
    proc: subprocess.Popen[bytes] | None = None
    threads: list[threading.Thread] = []
    stderr_lines: list[str] = []
    try:
        child_env = os.environ.copy()
        if env:
            child_env.update(env)
        child_env["PYTHONUNBUFFERED"] = "1"
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        child_env["CHIRP_DESKTOP_READY"] = str(ready_path)
        if sysconfig.get_config_var("Py_GIL_DISABLED") == 1:
            child_env["PYTHON_GIL"] = "0"
        started = time.perf_counter()
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
            cwd=cwd,
            start_new_session=True,
        )
        stdout = proc.stdout
        stderr = proc.stderr
        if stdout is None or stderr is None:
            raise SmokeError("listen", "The service process has no output pipes.")
        stdout_lines: list[str] = []
        threads = [
            threading.Thread(target=_drain, args=(stdout, stdout_lines), daemon=True),
            threading.Thread(target=_drain, args=(stderr, stderr_lines), daemon=True),
        ]
        for thread in threads:
            thread.start()
        payload = _wait_ready(ready_path, proc, ready_timeout, stderr_lines, threads)
        frozen, gil, pid, import_s, listen_s = _require_runtime(
            payload,
            require_frozen=require_frozen,
            require_gil_off=require_gil_off,
        )
        idle_rss = _rss_bytes(pid)
        parts = _require_launch_url(payload.get("url"))
        host, port = _endpoint(parts)
        cookie = _redeem(host, port, parts.path)
        first_byte_s, launch_s, body = _fetch_page(host, port, cookie, started)
        rendered_rss = _rss_bytes(pid)
        require_page(body, page_marker)
        _require_asset(host, port, body, cookie)
        _require_sse(host, port, cookie)
        _require_form(host, port, cookie)
        assert_loopback_sockets(_process_sockets(pid))
        _shutdown(proc, host, port)
        proc = None
        return _Sample(
            launch_s=launch_s,
            first_byte_s=first_byte_s,
            import_s=import_s,
            listen_s=listen_s,
            idle_rss=idle_rss,
            rendered_rss=rendered_rss,
            frozen=frozen,
            gil_enabled=gil,
        )
    finally:
        if proc is not None:
            _kill(proc)
        for thread in threads:
            thread.join(timeout=2)
        # The ready file holds the one-time ticket. Drop the scratch directory
        # even when the smoke check above already failed.
        shutil.rmtree(ready_dir, ignore_errors=True)


def _require_runtime(
    payload: Mapping[str, object],
    *,
    require_frozen: bool,
    require_gil_off: bool,
) -> tuple[bool, bool | None, int, float, float]:
    frozen = payload.get("frozen")
    gil = payload.get("gil_enabled")
    pid = payload.get("pid")
    import_s = payload.get("import_s")
    listen_s = payload.get("listen_s")
    if not isinstance(frozen, bool):
        raise SmokeError("frozen", f"sys.frozen is {frozen!r}.")
    if require_frozen and frozen is not True:
        raise SmokeError(
            "frozen",
            f"sys.frozen is {frozen!r}. The smoke must launch the frozen executable.",
        )
    if gil is not None and not isinstance(gil, bool):
        raise SmokeError("gil", f"sys._is_gil_enabled() is {gil!r}.")
    if require_gil_off and gil is not False:
        raise SmokeError(
            "gil",
            f"sys._is_gil_enabled() is {gil!r}. "
            "The free-threaded build must run with the GIL disabled.",
        )
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise SmokeError("listen", "The service ready message did not include a pid.")
    if not _is_number(import_s) or not _is_number(listen_s):
        raise SmokeError(
            "listen",
            "The service ready message did not include import and listen times.",
        )
    return frozen, gil if isinstance(gil, bool) else None, pid, float(import_s), float(listen_s)


def _require_launch_url(url: object) -> SplitResult:
    if not isinstance(url, str) or not url:
        raise SmokeError("listen", "The service ready message did not include a launch URL.")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme != "http"
        or parts.port is None
        or parts.username is not None
        or parts.password is not None
        or not _is_loopback(host)
    ):
        raise SmokeError(
            "loopback",
            "The service advertised a launch URL that is not an HTTP loopback address.",
        )
    return parts


def _redeem(host: str, port: int, path: str) -> str:
    status, _text, _raw, header = _request(
        host,
        port,
        "GET",
        path,
        headers={},
        check="page",
        header="Set-Cookie",
    )
    if status != 303 or header is None:
        raise SmokeError("page", f"The launch ticket returned {status}.")
    pair = header.split(";", 1)[0].strip()
    name, separator, value = pair.partition("=")
    if separator != "=" or name != "chirp_window" or not value:
        raise SmokeError("page", "The launch response did not set the chirp_window cookie.")
    return f"{name}={value}"


def _fetch_page(host: str, port: int, cookie: str, started: float) -> tuple[float, float, str]:
    try:
        connection = HTTPConnection(host, port, timeout=10)
        try:
            connection.request("GET", "/", headers={"Cookie": cookie})
            response = connection.getresponse()
            first_byte_s = time.perf_counter() - started
            raw = response.read()
            launch_s = time.perf_counter() - started
            status = response.status
        finally:
            connection.close()
    except (TimeoutError, OSError) as exc:
        raise SmokeError("page", f"GET / failed: {exc}.") from exc
    text = raw.decode("utf-8", errors="replace")
    if status != 200:
        raise SmokeError("page", f"GET / returned {status}: {_snippet(text)}")
    return first_byte_s, launch_s, text


def _require_asset(host: str, port: int, body: str, cookie: str) -> None:
    match = _HTMX_SRC.search(body)
    if match is None:
        raise SmokeError("page", "The page did not reference the bundled htmx script.")
    path = match.group(1)
    status, _text, raw, _header = _request(
        host,
        port,
        "GET",
        path,
        headers={"Cookie": cookie},
        check="page",
    )
    if status != 200 or b"htmx" not in raw:
        raise SmokeError("page", f"The bundled htmx script {path} returned {status}.")


def _require_sse(host: str, port: int, cookie: str) -> None:
    status, text, _raw, _header = _request(
        host,
        port,
        "GET",
        "/events",
        headers={"Cookie": cookie, "Accept": "text/event-stream"},
        check="sse",
    )
    if status != 200 or SSE_MARKER not in text:
        raise SmokeError(
            "sse",
            f"The event stream returned {status} without {SSE_MARKER}. {_snippet(text)}",
        )


def _require_form(host: str, port: int, cookie: str) -> None:
    status, text, _raw, _header = _request(
        host,
        port,
        "POST",
        "/note",
        headers={
            "Cookie": cookie,
            "Origin": f"http://{host}:{port}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        body=b"note=ping",
        check="form",
    )
    if status != 200 or FORM_MARKER not in text:
        raise SmokeError("form", f"The form post returned {status}: {_snippet(text)}")


def _request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str],
    check: str,
    body: bytes | None = None,
    header: str | None = None,
) -> tuple[int, str, bytes, str | None]:
    try:
        connection = HTTPConnection(host, port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            selected = response.getheader(header) if header else None
            raw = response.read()
        finally:
            connection.close()
    except (TimeoutError, OSError) as exc:
        raise SmokeError(check, f"{method} {path} failed: {exc}.") from exc
    return status, raw.decode("utf-8", errors="replace"), raw, selected


def _wait_ready(
    path: Path,
    proc: subprocess.Popen[bytes],
    timeout: float,
    stderr_lines: list[str],
    threads: list[threading.Thread],
) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = _read_ready(path)
        if payload is not None:
            return payload
        if proc.poll() is not None:
            _join(threads)
            raise SmokeError(
                "listen",
                "The service exited with status "
                f"{proc.returncode} before it was ready. {_tail(stderr_lines)}",
            )
        time.sleep(0.05)
    _join(threads)
    raise SmokeError("listen", f"The service did not become ready. {_tail(stderr_lines)}")


def _read_ready(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("event") != "ready":
        return None
    return {str(key): value for key, value in payload.items()}


def _shutdown(proc: subprocess.Popen[bytes], host: str, port: int) -> None:
    children = _child_pids(proc.pid)
    _signal(proc, signal.SIGTERM)
    try:
        code = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        _signal(proc, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        raise SmokeError("shutdown", "The service did not exit after SIGTERM.") from None
    if code != 0:
        raise SmokeError("shutdown", f"The service exited with status {code}.")
    alive = [pid for pid in children if _pid_alive(pid)]
    if alive:
        for pid in alive:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
        raise SmokeError("shutdown", f"Child processes were still running: {alive}.")
    assert_port_closed(host, port)


def _kill(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    _signal(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _signal(proc, signal.SIGKILL)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return


def _signal(proc: subprocess.Popen[bytes], sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return
    except PermissionError:
        try:
            proc.send_signal(sig)
        except ProcessLookupError:
            return


def _process_sockets(pid: int) -> list[TcpSocket]:
    proc_fd = Path(f"/proc/{pid}/fd")
    if proc_fd.is_dir():
        return _proc_sockets(pid)
    return _lsof_sockets(pid)


def _lsof_sockets(pid: int) -> list[TcpSocket]:
    executable = shutil.which("lsof")
    if executable is None:
        raise SmokeError(
            "loopback",
            "lsof is required to inspect the service process on this host.",
        )
    try:
        result = subprocess.run(
            [executable, "-nP", "-a", "-p", str(pid), "-iTCP", "-F", "nT"],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise SmokeError("loopback", f"lsof could not inspect pid {pid}: {exc}.") from exc
    if result.returncode not in {0, 1}:
        detail = result.stderr.strip() or "lsof failed."
        raise SmokeError("loopback", f"lsof exited {result.returncode}: {detail}")
    sockets = sockets_from_lsof(result.stdout)
    if result.returncode == 0 and not sockets:
        preview = result.stdout.strip()[:500] or "empty"
        raise SmokeError("loopback", f"lsof output was not understood: {preview}")
    return sockets


def _proc_sockets(pid: int) -> list[TcpSocket]:
    fd_dir = Path(f"/proc/{pid}/fd")
    inodes: set[str] = set()
    try:
        entries = list(fd_dir.iterdir())
    except OSError as exc:
        raise SmokeError("loopback", f"Could not read /proc/{pid}/fd: {exc}.") from exc
    for entry in entries:
        try:
            target = os.readlink(entry)
        except OSError:
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            inodes.add(target.removeprefix("socket:[").removesuffix("]"))
    tcp = _read_proc_table("/proc/net/tcp")
    tcp6 = _read_proc_table("/proc/net/tcp6")
    return sockets_from_proc_text(inodes, tcp, tcp6)


def _read_proc_table(path: str) -> str:
    file = Path(path)
    if not file.is_file():
        return ""
    try:
        return file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SmokeError("loopback", f"Could not read {path}: {exc}.") from exc


def _sockets_from_proc_table(inodes: set[str], text: str, kind: str) -> list[TcpSocket]:
    sockets: list[TcpSocket] = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 10 or fields[9] not in inodes:
            continue
        local = _decode_proc_addr(fields[1], kind)
        remote = _decode_proc_addr(fields[2], kind)
        state = _PROC_STATES.get(fields[3], fields[3])
        sockets.append(TcpSocket(local, remote, state))
    return sockets


def _socket_from_endpoint(name: str, state: str) -> TcpSocket:
    local, separator, remote = name.partition("->")
    return TcpSocket(
        _host_of(local),
        _host_of(remote) if separator else None,
        state,
    )


def _host_of(endpoint: str) -> str:
    text = endpoint.strip()
    if text.startswith("["):
        host, _separator, _rest = text[1:].partition("]")
        return host
    host, separator, _port = text.rpartition(":")
    return host if separator else text


def _decode_proc_addr(value: str, kind: str) -> str:
    address, _separator, _port = value.partition(":")
    if kind == "v4":
        raw = bytes.fromhex(address)
        return ".".join(str(byte) for byte in reversed(raw))
    pieces = [bytes.fromhex(address)[index : index + 4][::-1] for index in range(0, 16, 4)]
    return str(ipaddress.IPv6Address(b"".join(pieces)))


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_unspecified(host: str) -> bool:
    if host in {"0.0.0.0", "::", "*"}:  # noqa: S104  # Detect a wildcard bind. This does not listen.
        return True
    try:
        return ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


def _rss_bytes(pid: int) -> int:
    try:
        result = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise SmokeError("rss", f"ps could not read RSS for pid {pid}: {exc}.") from exc
    text = result.stdout.strip().splitlines()
    if result.returncode != 0 or not text:
        raise SmokeError("rss", f"ps could not read RSS for pid {pid}.")
    try:
        kilobytes = int(text[0].strip())
    except ValueError as exc:
        raise SmokeError("rss", f"ps returned {text[0]!r} for pid {pid}.") from exc
    if kilobytes < 0:
        raise SmokeError("rss", f"ps returned {kilobytes} for pid {pid}.")
    return kilobytes * 1024


def _child_pids(pid: int) -> list[int]:
    try:
        result = subprocess.run(
            ["ps", "-ax", "-o", "pid=,ppid="],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise SmokeError("shutdown", f"ps could not list child processes: {exc}.") from exc
    if result.returncode != 0:
        raise SmokeError("shutdown", "ps could not list child processes.")
    children: list[int] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        if parent == pid:
            children.append(child)
    return children


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _app_executable(bundle: Path, name: str) -> Path:
    direct = bundle / "Contents" / "MacOS" / name
    if direct.is_file() and os.access(direct, os.X_OK):
        return direct
    plist = bundle / "Contents" / "Info.plist"
    plutil = shutil.which("plutil")
    if plist.is_file() and plutil:
        result = subprocess.run(
            [plutil, "-extract", "CFBundleExecutable", "raw", str(plist)],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            candidate = bundle / "Contents" / "MacOS" / result.stdout.strip()
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return candidate
    raise ValueError(
        f"PyInstaller did not write the app executable at {direct}. "
        "The frozen smoke launches that Mach-O, not the bundle via LaunchServices."
    )


def _endpoint(parts: SplitResult) -> tuple[str, int]:
    host = parts.hostname
    port = parts.port
    if host is None or port is None:
        raise SmokeError("loopback", "The launch URL did not include a host and port.")
    return host, port


def _drain(pipe: IO[bytes] | BinaryIO, lines: list[str]) -> None:
    try:
        lines.extend(raw.decode("utf-8", errors="replace") for raw in iter(pipe.readline, b""))
    finally:
        pipe.close()


def _join(threads: list[threading.Thread]) -> None:
    for thread in threads:
        thread.join(timeout=2)


def _tail(lines: list[str]) -> str:
    text = "".join(lines).strip()
    if not text:
        return "stderr was empty."
    if len(text) > 2000:
        return text[-2000:]
    return text


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) > 240:
        return flat[:240] + "..."
    return flat


def _seconds(value: float) -> float:
    return round(float(value), 6)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _append_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(text)
        if not text.endswith("\n"):
            handle.write("\n")


_PROC_STATES = {
    "01": "ESTABLISHED",
    "02": "SYN_SENT",
    "03": "SYN_RECV",
    "04": "FIN_WAIT1",
    "05": "FIN_WAIT2",
    "06": "TIME_WAIT",
    "07": "CLOSE",
    "08": "CLOSE_WAIT",
    "09": "LAST_ACK",
    "0A": "LISTEN",
    "0B": "CLOSING",
}


def schema_keys() -> tuple[str, ...]:
    """Field order of ``chirp.desktop-smoke/1``."""
    return _SCHEMA_KEYS
