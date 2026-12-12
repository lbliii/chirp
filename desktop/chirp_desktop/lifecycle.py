"""Desktop close path shared by the window, Cmd-Q, and process signals.

Pounce emits ``pounce.worker.draining`` and then runs ASGI lifespan shutdown.
Chirp already maps that lifespan to ``on_startup`` and ``on_shutdown``. This
module does not add a second lifecycle on ``App``. It records why the window
host is stopping, lets the app veto a user close, and turns the draining event
into ``http.disconnect`` so an open SSE stream can finish.
"""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from pounce import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

WINDOW_CLOSED = "window-closed"
SIGTERM_REASON = "sigterm"
SIGINT_REASON = "sigint"
# Streams get this long to finish after the draining event. The server thread
# may take a little longer to abort a peer that ignored the disconnect.
SHUTDOWN_DEADLINE = 5.0
JOIN_GRACE = 2.0

_closing_reason: ContextVar[str | None] = ContextVar("chirp_desktop_closing_reason", default=None)

CloseHook = Callable[["CloseRequest"], bool | None]


def closing_reason() -> str | None:
    """Return why this desktop host is stopping, or None while it is serving.

    ``on_shutdown`` hooks can call this. The value is ``window-closed`` for the
    close button and Cmd-Q, ``sigterm`` for SIGTERM, and ``sigint`` for SIGINT.
    """
    return _closing_reason.get()


@dataclass(frozen=True, slots=True)
class CloseRequest:
    """One request to close the desktop window."""

    reason: str


@dataclass(slots=True)
class CloseState:
    """Trigger recorded before Pounce drains. Readable from any thread."""

    reason: str = WINDOW_CLOSED


class Desktop:
    """Close hooks for one desktop host.

    Register with :meth:`on_close_requested`. ``run_app`` and the CSV inspector
    call :meth:`allow` on the GUI thread before the window closes. Return
    ``False`` from a hook to keep the window open. Hooks are synchronous.
    """

    def __init__(self) -> None:
        self._hooks: list[CloseHook] = []

    def on_close_requested(self, func: CloseHook) -> CloseHook:
        """Register ``func``. It receives a :class:`CloseRequest` and may veto."""
        self._hooks.append(func)
        return func

    def allow(self, request: CloseRequest) -> bool:
        """Return False when a hook vetoes ``request``."""
        for hook in self._hooks:
            result = hook(request)
            if asyncio.iscoroutine(result):
                result.close()
            if asyncio.iscoroutine(result) or asyncio.isfuture(result):
                raise TypeError(
                    "on_close_requested hooks run on the GUI thread and must return immediately."
                )
            if result is False:
                return False
        return True


class ShutdownPath:
    """One function for the close button, Cmd-Q, SIGTERM, and SIGINT.

    Cmd-Q reaches this through pywebview's ``closing`` event, the same event
    as the close button. Signals skip the veto and close the window.
    """

    def __init__(
        self,
        state: CloseState,
        desktop: Desktop | None,
        on_close_requested: CloseHook | None,
        window: Callable[[], Any],
    ) -> None:
        self.state = state
        self._desktop = desktop
        self._hook = on_close_requested
        self._window = window
        self.accepted: str | None = None
        self.forced = False

    def request_close(self, reason: str, *, vetoable: bool) -> bool:
        """Return True when the window should close.

        The first accepted reason is kept. A later ``closing`` event caused by
        ``destroy()`` does not replace it and does not ask the veto hooks again.
        """
        if self.accepted is not None:
            return True
        if vetoable and not self._allowed(CloseRequest(reason)):
            return False
        self.accepted = reason
        self.state.reason = reason
        self.forced = not vetoable
        if not vetoable:
            self._destroy_window()
        return True

    def on_gui_close(self) -> bool:
        """pywebview ``closing`` handler. Return False to keep the window."""
        return self.request_close(WINDOW_CLOSED, vetoable=not self.forced)

    def on_signal(self, reason: str) -> None:
        """Accept SIGTERM or SIGINT and close the window."""
        self.request_close(reason, vetoable=False)

    def _allowed(self, request: CloseRequest) -> bool:
        if self._desktop is not None and not self._desktop.allow(request):
            return False
        if self._hook is None:
            return True
        result = self._hook(request)
        if asyncio.iscoroutine(result):
            result.close()
        if asyncio.iscoroutine(result) or asyncio.isfuture(result):
            raise TypeError(
                "on_close_requested hooks run on the GUI thread and must return immediately."
            )
        return result is not False

    def _destroy_window(self) -> None:
        window = self._window()
        destroy = getattr(window, "destroy", None)
        if not callable(destroy):
            return
        try:
            destroy()
        except Exception:
            logger.exception("Desktop window did not accept the shutdown request.")


def install_shutdown_signals(close: Callable[[str], None]) -> Callable[[], None]:
    """Point SIGTERM and SIGINT at ``close(reason)``. Return a restorer.

    Call this on the main thread. The window host uses it because Pounce's
    embedded server does not install signal handlers.
    """

    previous: dict[int, signal.Handlers] = {}

    def handler(signum: int, _frame: object) -> None:
        reason = SIGTERM_REASON if signum == signal.SIGTERM else SIGINT_REASON
        close(reason)

    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, handler)

    def restore() -> None:
        for sig, old in previous.items():
            signal.signal(sig, old)

    return restore


def bind_closing(window: Any, handler: Callable[[], bool]) -> None:
    """Register ``handler`` on pywebview's ``closing`` event when the window has one."""
    closing = getattr(getattr(window, "events", None), "closing", None)
    if closing is None or not hasattr(closing, "__iadd__"):
        return
    closing += handler


class DrainBridge:
    """End in-flight HTTP streams when Pounce reports ``pounce.worker.draining``.

    Chirp's SSE loop stops when ``receive()`` returns ``http.disconnect``.
    The bridge waits on that ``receive`` and on the draining event together.
    ``on_shutdown`` then sees :func:`closing_reason`.
    """

    def __init__(self, app: ASGIApp, state: CloseState) -> None:
        self._app = app
        self.state = state
        self._draining: asyncio.Event | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind == "pounce.worker.draining":
            self._mark_draining()
            await self._app(scope, receive, send)
            return
        if kind == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if kind != "http":
            await self._app(scope, receive, send)
            return
        await self._app(scope, self._receive_until_drain(receive), send)

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        token: Token[str | None] | None = None

        async def lifespan_receive() -> dict[str, Any]:
            nonlocal token
            message = await receive()
            if message.get("type") == "lifespan.shutdown":
                token = _closing_reason.set(self.state.reason)
            return message

        try:
            await self._app(scope, lifespan_receive, send)
        finally:
            if token is not None:
                _closing_reason.reset(token)

    def _mark_draining(self) -> None:
        self._event().set()

    def _event(self) -> asyncio.Event:
        event = self._draining
        if event is None:
            event = asyncio.Event()
            self._draining = event
        return event

    def _receive_until_drain(self, receive: Receive) -> Receive:
        event = self._event()

        async def wrapped() -> dict[str, Any]:
            if event.is_set():
                return {"type": "http.disconnect"}
            incoming = asyncio.ensure_future(receive())
            waiting = asyncio.ensure_future(event.wait())
            try:
                done, pending = await asyncio.wait(
                    {incoming, waiting},
                    return_when=asyncio.FIRST_COMPLETED,
                )
            except asyncio.CancelledError:
                incoming.cancel()
                waiting.cancel()
                raise
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if incoming in done:
                return incoming.result()
            return {"type": "http.disconnect"}

        return wrapped
