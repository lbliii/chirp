"""One desktop process per app, with a private socket the next launch can focus.

The guard is an advisory ``flock`` plus an owner-only Unix socket. On macOS the
directory is ``~/Library/Application Support/<bundle-id>/``. Elsewhere it is
``$XDG_DATA_HOME/<bundle-id>/`` (or ``~/.local/share/<bundle-id>/``). A crashed
owner's lock is released by the kernel; the next launch replaces the leftover
socket. A second live launch sends ``focus`` and exits.

``service.connect`` is a different API. It still does not focus a window.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
import socket
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger(__name__)

_BUNDLE_ID = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_LOCK_NAME = "instance.lock"
_SOCKET_NAME = "instance.sock"
_FOCUS = b"focus\n"
_OK = b"ok\n"
_UNIX_PATH_MAX = 104 if sys.platform == "darwin" else 108


class InstanceError(OSError):
    """The single-instance guard could not start or reach the current owner."""


def application_support_dir(bundle_id: str) -> Path:
    """Return the per-user directory for ``bundle_id`` without creating it."""
    _require_bundle_id(bundle_id)
    if sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        configured = os.environ.get("XDG_DATA_HOME")
        root = Path(configured) if configured else Path.home() / ".local" / "share"
    return root / bundle_id


class InstanceGuard:
    """Own the instance, or ask the current owner to focus its window.

    ``acquire`` returns True for the owner. It returns False when another live
    process accepted ``focus``. ``release`` removes the socket and the lock file.
    """

    def __init__(self, directory: Path | str, on_focus: Callable[[], None]) -> None:
        self.directory = Path(directory)
        self._on_focus = on_focus
        self._lock_fd = -1
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._released = False

    def acquire(self) -> bool:
        """Become the owner, or focus the existing owner and return False."""
        _prepare_directory(self.directory)
        _require_socket_path(self._socket_path)
        fd = _open_private(self.directory / _LOCK_NAME)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            _request_focus(self._socket_path)
            return False
        except Exception:
            os.close(fd)
            raise
        self._lock_fd = fd
        try:
            self._listen()
        except Exception:
            self.release()
            raise
        return True

    def release(self) -> None:
        """Stop the focus socket and delete the lock file. Safe to call twice."""
        if self._released:
            return
        self._released = True
        self._stop.set()
        server = self._server
        self._server = None
        if server is not None:
            server.close()
        thread = self._thread
        if thread is not None:
            thread.join(1.0)
            if thread.is_alive():
                logger.error("Desktop instance socket did not stop during release.")
        _unlink(self._socket_path)
        self._unlock_and_unlink()

    def _listen(self) -> None:
        _replace_stale_socket(self._socket_path)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(os.fspath(self._socket_path))
            # fchmod on a Unix socket fd is EINVAL on macOS. chmod the path.
            os.chmod(self._socket_path, 0o600)
            server.listen(4)
            server.settimeout(0.2)
        except Exception:
            server.close()
            _unlink(self._socket_path)
            raise
        mode = stat.S_IMODE(self._socket_path.stat().st_mode)
        if mode & 0o077:
            server.close()
            self._server = None
            _unlink(self._socket_path)
            raise InstanceError("Desktop instance socket was not owner-only.")
        self._server = server
        self._thread = threading.Thread(
            target=self._accept,
            name="chirp-desktop-instance",
            daemon=True,
        )
        self._thread.start()

    def _accept(self) -> None:
        server = self._server
        if server is None:
            return
        while not self._stop.is_set():
            try:
                connection, _addr = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with connection:
                _answer_focus(connection, self._on_focus)

    def _unlock_and_unlink(self) -> None:
        fd = self._lock_fd
        self._lock_fd = -1
        lock_path = self.directory / _LOCK_NAME
        if fd < 0:
            return
        try:
            _unlink(lock_path)
        finally:
            os.close(fd)

    @property
    def _socket_path(self) -> Path:
        return self.directory / _SOCKET_NAME


def _hold_until_stdin(directory: str) -> None:
    """Own ``directory`` until stdin closes. Prints ``ready`` and ``focused``."""

    def on_focus() -> None:
        sys.stdout.write("focused\n")
        sys.stdout.flush()

    guard = InstanceGuard(Path(directory), on_focus=on_focus)
    if not guard.acquire():
        raise SystemExit(2)
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    sys.stdin.readline()
    guard.release()


def _require_bundle_id(bundle_id: str) -> None:
    if not isinstance(bundle_id, str) or _BUNDLE_ID.fullmatch(bundle_id) is None:
        raise ValueError(
            "bundle_id must be a reverse-domain identifier, for example com.example.notes."
        )


def _prepare_directory(directory: Path) -> None:
    if directory.is_symlink():
        raise InstanceError("The desktop instance directory must not be a symlink.")
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise InstanceError(
            f"Could not create the desktop instance directory {directory}."
        ) from exc
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o700)
        info = os.fstat(fd)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise InstanceError(f"Desktop instance needs an owner-only directory at {directory}.")
    finally:
        os.close(fd)


def _require_socket_path(path: Path) -> None:
    encoded = os.fsencode(path)
    if len(encoded) >= _UNIX_PATH_MAX:
        raise InstanceError(
            f"Desktop instance socket path is too long ({len(encoded)} bytes): {path}."
        )


def _open_private(path: Path) -> int:
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise InstanceError(f"Desktop instance could not open {path.name}.") from exc
    try:
        os.fchmod(fd, 0o600)
        info = os.fstat(fd)
    except Exception:
        os.close(fd)
        raise
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        os.close(fd)
        raise InstanceError(f"Desktop instance needs a private file at {path.name}.")
    return fd


def _replace_stale_socket(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if _socket_accepts(path):
        raise InstanceError("Desktop instance socket is already serving.")
    _unlink(path)


def _socket_accepts(path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.2)
            client.connect(os.fspath(path))
    except OSError:
        return False
    return True


def _request_focus(path: Path) -> None:
    deadline = time.monotonic() + 1.0
    last_error: OSError | None = None
    while time.monotonic() < deadline:
        try:
            if _send_focus(path):
                return
        except OSError as exc:
            last_error = exc
        time.sleep(0.05)
    raise InstanceError(
        "Another desktop instance is locked but did not accept focus."
    ) from last_error


def _send_focus(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1.0)
        client.connect(os.fspath(path))
        client.sendall(_FOCUS)
        reply = _read_limited(client)
    return reply.startswith(_OK)


def _answer_focus(connection: socket.socket, on_focus: Callable[[], None]) -> None:
    connection.settimeout(1.0)
    try:
        request = _read_limited(connection)
        if request != _FOCUS:
            connection.sendall(b"no\n")
            return
        try:
            on_focus()
        except Exception:
            logger.exception("Desktop focus request failed.")
        connection.sendall(_OK)
    except OSError:
        return


def _read_limited(connection: socket.socket) -> bytes:
    chunks = bytearray()
    while len(chunks) < 16 and b"\n" not in chunks:
        piece = connection.recv(16 - len(chunks))
        if not piece:
            break
        chunks.extend(piece)
    return bytes(chunks)


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
