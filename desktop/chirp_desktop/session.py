"""Serve one Chirp app on a private loopback port for a single window.

The window opens a one-time launch URL. That response sets an HttpOnly cookie
and redirects to ``/``. Later requests must come from the same Host and, for
writes, the same Origin. Anything else gets 403. The cookie never leaves the
process: the GUI loads the launch URL directly and does not print it.
"""

from __future__ import annotations

import contextlib
import logging
import secrets
from collections.abc import Iterator
from http.cookies import CookieError, SimpleCookie

from pounce import ASGIApp, Receive, Scope, Send
from pounce.embedded import EmbeddedServer, embedded

from .bridge import PREFIX as BRIDGE_PREFIX
from .bridge import NativeBridge, bridge_for
from .lifecycle import (
    JOIN_GRACE,
    SHUTDOWN_DEADLINE,
    WINDOW_CLOSED,
    CloseState,
    DrainBridge,
)


class WindowSession:
    """Exchange one launch URL for a private, in-memory browser session."""

    def __init__(self, app: ASGIApp, bridge: NativeBridge | None = None) -> None:
        self.app = app
        self.bridge = bridge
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
            if scope["path"].startswith(BRIDGE_PREFIX):
                # Named desktop operations. Only reachable past the checks above.
                if self.bridge is None:
                    await self._reply(send, 404, [])
                else:
                    await self.bridge.handle(scope, receive, send)
                return
            await self.app(scope, receive, send)
        else:
            await self._reply(send, 403, [])

    @staticmethod
    async def _reply(send: Send, status: int, headers: list[tuple[bytes, bytes]]) -> None:
        headers.extend([(b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer")])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


logger = logging.getLogger(__name__)


@contextlib.contextmanager
def serve_window(
    app: ASGIApp,
    *,
    max_request_size: int,
    close_state: CloseState | None = None,
) -> Iterator[str]:
    """Start one Pounce worker, yield its launch URL, and drain it on the way out.

    HTTP/1.1 only: the window is the client. The async worker keeps SSE streaming
    while the GUI thread runs. Leaving the context emits ``pounce.worker.draining``
    with reason ``window-closed``, ends open streams, runs ``on_shutdown``, and
    joins the server thread. ``close_state.reason`` is what ``closing_reason``
    reports to ``on_shutdown`` (``window-closed``, ``sigterm``, or ``sigint``).
    """
    state = close_state if close_state is not None else CloseState()
    session = WindowSession(app, bridge_for(app))
    server = embedded(
        DrainBridge(session, state),
        host="127.0.0.1",
        port=0,
        workers=1,
        worker_mode="async",
        worker_startup_failure="shutdown",
        shutdown_timeout=SHUTDOWN_DEADLINE,
        shutdown_reason=WINDOW_CLOSED,
        max_request_size=max_request_size,
        access_log=False,
        log_level="warning",
        http2_enabled=False,
    )
    _start_window_server(server)
    session.authority = f"127.0.0.1:{server.port}"
    try:
        yield f"http://{session.authority}{session.launch_path}"
    finally:
        _stop_window_server(server, state)


def _start_window_server(server: EmbeddedServer) -> None:
    try:
        server.start()
    except TimeoutError as exc:
        raise TimeoutError(
            "Pounce did not accept connections before the startup deadline."
        ) from exc
    except Exception as exc:
        raise RuntimeError("Pounce stopped before opening the window.") from exc


def _stop_window_server(server: EmbeddedServer, state: CloseState) -> None:
    join_timeout = SHUTDOWN_DEADLINE + JOIN_GRACE
    try:
        server.stop(timeout=join_timeout)
    except TimeoutError as exc:
        logger.exception(
            "Desktop shutdown deadline exceeded after %.1fs (%s). "
            "The server thread was still running, so the window process is stopping.",
            join_timeout,
            state.reason,
        )
        raise RuntimeError("Pounce did not stop after closing the window.") from exc
    failure = server._failure
    if failure is not None:
        raise RuntimeError("Pounce exited with an error.") from failure
