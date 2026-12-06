"""Serve one Chirp app on a private loopback port for a single window.

The window opens a one-time launch URL. That response sets an HttpOnly cookie
and redirects to ``/``. Later requests must come from the same Host and, for
writes, the same Origin. Anything else gets 403. The cookie never leaves the
process: the GUI loads the launch URL directly and does not print it.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
import time
from collections.abc import Iterator
from http.client import HTTPConnection
from http.cookies import CookieError, SimpleCookie

from pounce import ASGIApp, Receive, Scope, Send, ServerConfig
from pounce.server import Server


class WindowSession:
    """Exchange one launch URL for a private, in-memory browser session."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.launch_path = f"/_desktop/{secrets.token_urlsafe(32)}"
        self.authority = ""
        self._ticket_used = False
        self._cookie = secrets.token_urlsafe(32)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        local = bool(self.authority) and headers.get(b"host") == self.authority.encode("ascii")
        method = scope["method"]
        if (
            local
            and not self._ticket_used
            and method == "GET"
            and scope["path"] == self.launch_path
        ):
            self._ticket_used = True
            value = f"chirp_window={self._cookie}; HttpOnly; Path=/; SameSite=Strict"
            await self._reply(send, 303, [(b"location", b"/"), (b"set-cookie", value.encode())])
            return

        cookie = SimpleCookie()
        try:
            cookie.load(headers.get(b"cookie", b"").decode("latin-1"))
        except CookieError:
            await self._reply(send, 403, [])
            return
        credential = cookie.get("chirp_window")
        if (
            local
            and credential is not None
            and secrets.compare_digest(credential.value.encode(), self._cookie.encode())
            and (
                method in {"GET", "HEAD"}
                or headers.get(b"origin") == f"http://{self.authority}".encode()
            )
        ):
            await self.app(scope, receive, send)
        else:
            await self._reply(send, 403, [])

    @staticmethod
    async def _reply(send: Send, status: int, headers: list[tuple[bytes, bytes]]) -> None:
        headers.extend([(b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer")])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


@contextlib.contextmanager
def serve_window(app: ASGIApp, *, max_request_size: int) -> Iterator[str]:
    """Start one Pounce worker, yield its launch URL, and stop it on the way out.

    HTTP/1.1 only: the window and this probe are the only clients, and the probe
    speaks ``http.client``. The async worker is explicit so SSE still streams
    when the GUI thread is also in the process.
    """
    session = WindowSession(app)
    config = ServerConfig(
        host="127.0.0.1",
        port=0,
        workers=1,
        worker_mode="async",
        worker_startup_failure="shutdown",
        max_request_size=max_request_size,
        access_log=False,
        log_level="warning",
        http2_enabled=False,
    )
    server = Server(config, session)
    stopped = threading.Event()
    failures: list[Exception] = []

    def run() -> None:
        try:
            server.run()
        except Exception as exc:  # the worker thread reports every startup failure to the caller
            failures.append(exc)
        finally:
            stopped.set()

    worker = threading.Thread(target=run, name="Pounce desktop", daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + config.startup_timeout
        while time.monotonic() < deadline:
            if stopped.wait(0.025):
                cause = failures[0] if failures else None
                raise RuntimeError("Pounce stopped before opening the window.") from cause
            addr = server.bound_addr
            if addr is None:
                continue
            session.authority = f"{addr[0]}:{addr[1]}"
            ready = False
            with contextlib.closing(HTTPConnection(*addr, timeout=0.25)) as probe:
                try:
                    probe.request("GET", "/")
                    ready = probe.getresponse().status == 403
                except ConnectionError, TimeoutError:
                    ready = False
            if ready:
                break
        else:
            raise TimeoutError("Pounce did not accept connections before the startup deadline.")
        yield f"http://{session.authority}{session.launch_path}"
    finally:
        server.shutdown()
        worker.join(config.shutdown_timeout + 1)
        if worker.is_alive():
            raise RuntimeError("Pounce did not stop after closing the window.")
    if failures:
        raise RuntimeError("Pounce exited with an error.") from failures[0]
