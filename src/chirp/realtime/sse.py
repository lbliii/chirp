"""Server-Sent Events protocol implementation over ASGI.

Handles the full SSE lifecycle: sends ``text/event-stream`` headers,
produces events from an async generator, monitors for client disconnect,
and sends periodic heartbeat comments to keep the connection alive.
"""

import asyncio
import contextlib
import json as json_module
import logging
import re
from collections.abc import Callable
from contextvars import Token
from html import escape
from typing import TYPE_CHECKING, Any, Literal

from kida import Environment

from chirp._internal.asgi import Receive, Send
from chirp.realtime.events import (
    DirectEventStream,
    EventStream,
    FragmentDelta,
    SSEEvent,
    _SignalUpdate,
)
from chirp.templating.returns import Fragment

if TYPE_CHECKING:
    from chirp.server.streaming_context import _CapturedRequestContext

logger = logging.getLogger("chirp.server")

_SSEDialect = Literal["legacy", "htmx4"]
_HTMX4_PARTIAL_TARGET = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")


def _validate_htmx4_sse_target(target: str) -> str:
    """Return a selector-safe DOM id or fail with migration guidance."""
    if _HTMX4_PARTIAL_TARGET.fullmatch(target) is None:
        msg = (
            f"SSE target {target!r} is not a safe htmx 4 DOM id; use letters, "
            "digits, underscores, or hyphens and start with a letter or underscore."
        )
        raise ValueError(msg)
    return target


async def handle_sse(
    event_stream: EventStream,
    send: Send,
    receive: Receive,
    *,
    dialect: _SSEDialect = "legacy",
    kida_env: Environment | None = None,
    debug: bool = False,
    retry_ms: int | None = None,
    close_event: str | None = None,
    drain: asyncio.Future[str] | None = None,
    allow_origin: str | None = None,
    vary_client_dialect: bool = False,
    trace_sink: Callable[[str, dict[str, Any]], None] | None = None,
    extra_headers: tuple[tuple[bytes, bytes], ...] = (),
    captured_context: _CapturedRequestContext | None = None,
) -> None:
    """Stream Server-Sent Events over an ASGI connection.

    1. Sends ``http.response.start`` with ``text/event-stream`` headers.
    2. Runs concurrent connection tasks:
       - **Event producer**: consumes the async generator, converts each
         yielded value to SSE wire format, and sends as ASGI body chunks.
       - **Disconnect monitor**: awaits ``http.disconnect`` from the client
         and cancels the producer.
    3. Sends periodic heartbeat comments (``:``) on idle. Direct streams
       use a separate idle task so their producer can await the iterator inline.

    *captured_context* carries the request-scoped state (request, auth user,
    CSRF token, ``g``, CSP nonce) snapshotted at negotiation time, while the
    middleware ContextVars were still live. The handler ``finally`` resets
    those vars the instant it returns — before any event is produced here — so
    they are re-established inside ``produce_events`` (in its own task) for the
    lifetime of the stream. This keeps ``get_request()``, ``get_user()`` /
    ``current_user()``, ``get_csrf_token()``, ``g``, and the live CSP nonce
    working identically inside the EventStream generator (mirrors the
    ``StreamingResponse`` drain in :func:`chirp.server.sender`).

    SSE identity is **pinned at connect time**: the captured snapshot is fixed
    for the connection's lifetime. A user logged out or permission-revoked
    mid-stream keeps the connect-time identity until they reconnect.
    """
    # Send SSE headers.
    #
    # SSE responses default to SAME-ORIGIN: no Access-Control-Allow-Origin
    # header is emitted unless the EventStream explicitly opts into a specific
    # cross-origin policy via allow_origin. handle_sse builds these headers
    # directly (app-level CORSMiddleware does not apply to the SSE byte stream),
    # so EventStream.allow_origin is the single, explicit knob. Previously this
    # always emitted a hardcoded `*` — an unconditional, insecure cross-origin
    # default with no way to scope it (see #146).
    sse_headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"text/event-stream"),
        (b"cache-control", b"no-cache"),
        (b"connection", b"keep-alive"),
        (b"x-accel-buffering", b"no"),
    ]
    vary_fields: list[str] = []
    if allow_origin is not None:
        sse_headers.append((b"access-control-allow-origin", allow_origin.encode("latin-1")))
        vary_fields.append("Origin")
    if vary_client_dialect:
        vary_fields.extend(("Accept", "HX-Request-Type"))
    if vary_fields:
        sse_headers.append((b"vary", ", ".join(vary_fields).encode("ascii")))
    sse_headers.extend(extra_headers)
    # The server captures the binding at response start. Keep it out of
    # authorization, rendering, and the tasks spawned for each reader.
    binding = (
        event_stream.transport
        if dialect == "htmx4" and isinstance(event_stream, DirectEventStream)
        else None
    )
    with binding() if binding is not None else contextlib.nullcontext():
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": sse_headers,
            }
        )
    if trace_sink is not None:
        trace_sink(
            "start",
            {
                "dialect": dialect,
                "heartbeat_interval": event_stream.heartbeat_interval,
            },
        )

    if retry_ms is not None:
        retry_event = SSEEvent(data="sse-retry", event="chirp:sse:meta", retry=retry_ms)
        await send(
            {
                "type": "http.response.body",
                "body": retry_event.encode().encode("utf-8"),
                "more_body": True,
            }
        )
        if trace_sink is not None:
            trace_sink("retry", {"retry_ms": retry_ms})

    # Track disconnect
    disconnected = asyncio.Event()

    async def monitor_disconnect() -> None:
        """Wait for client disconnect."""
        while not disconnected.is_set():
            message = await receive()
            if message.get("type") == "http.disconnect":
                disconnected.set()
                return

    # Burrow can await the next value in this connection's producer.
    # One long-lived idle timer replaces the per-event task and wait set.
    direct = dialect == "htmx4" and isinstance(event_stream, DirectEventStream)
    send_lock = asyncio.Lock() if direct else None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + event_stream.heartbeat_interval

    async def send_body(body: bytes) -> None:
        nonlocal deadline
        if send_lock is None:
            await send({"type": "http.response.body", "body": body, "more_body": True})
        else:
            async with send_lock:
                await send({"type": "http.response.body", "body": body, "more_body": True})
                deadline = loop.time() + event_stream.heartbeat_interval

    async def idle_heartbeats(lock: asyncio.Lock) -> None:
        nonlocal deadline
        while not disconnected.is_set():
            await asyncio.sleep(max(0, deadline - loop.time()))
            async with lock:
                if disconnected.is_set() or loop.time() < deadline:
                    continue
                try:
                    await send(
                        {
                            "type": "http.response.body",
                            "body": b": heartbeat\n\n",
                            "more_body": True,
                        }
                    )
                except RuntimeError:
                    if trace_sink is not None:
                        trace_sink("send_failed", {"during": "heartbeat"})
                    return
                deadline = loop.time() + event_stream.heartbeat_interval
                if trace_sink is not None:
                    trace_sink("heartbeat", {})

    async def produce_events() -> None:
        """Consume generator and send SSE events.

        Ordinary streams use ``asyncio.wait`` with a timeout to send heartbeat comments
        when the generator is idle.  The pending ``__anext__()`` task
        survives across heartbeat intervals because ``asyncio.wait``
        does not cancel tasks on timeout (unlike ``wait_for``).

        Previous implementation used ``wait_for(shield(pending_next))``
        which caused ``StopAsyncIteration exception in shielded future``
        noise: when the shield wrapper was cancelled on disconnect,
        ``asyncio.shield``'s ``_log_on_exception`` callback fired before
        the ``finally`` block could suppress the exception.
        """
        pending_next: asyncio.Task[Any] | None = None
        # Re-establish the captured request-scoped context for the whole stream
        # lifetime. The handler finally already reset these vars (it runs before
        # the SSE drain), so each is a self-contained set/reset with its own
        # token. produce_events runs in its own task, so setting here guarantees
        # the vars are live for every _format_event (render_fragment) call and
        # stable across the connection's lifetime.
        request_token: Token | None = None
        request_id_token: Token | None = None
        csp_nonce_token: Token | None = None
        auth_user_token: Token | None = None
        csrf_token_token: Token | None = None
        csrf_field_token: Token | None = None
        g_token: Token | None = None
        ctx = captured_context
        if ctx is not None:
            if ctx.request_context is not None:
                from chirp.context import request_var
                from chirp.logging import request_id_var

                request_token = request_var.set(ctx.request_context)
                request_id_token = request_id_var.set(ctx.request_context.request_id)
            if ctx.csp_nonce is not None:
                from chirp.middleware.csp_nonce import _set_csp_nonce

                csp_nonce_token = _set_csp_nonce(ctx.csp_nonce)
            if ctx.auth_user is not None:
                from chirp.middleware.auth import _set_stream_user

                auth_user_token = _set_stream_user(ctx.auth_user)
            if ctx.csrf_token is not None:
                from chirp.middleware.csrf import _set_stream_csrf

                csrf_token_token, csrf_field_token = _set_stream_csrf(
                    ctx.csrf_token,
                    ctx.csrf_field_name,
                )
            # Gate on `is not None` (not truthiness): an empty-dict snapshot must
            # still install a writable g store for the generator.
            if ctx.g_snapshot is not None:
                from chirp.context import g

                g_token = g._restore(ctx.g_snapshot)
        try:
            heartbeat_interval = event_stream.heartbeat_interval
            gen_iter = event_stream.generator.__aiter__()
            needs_snapshot = False

            while not disconnected.is_set():
                if direct:
                    try:
                        value = await anext(gen_iter)
                    except StopAsyncIteration:
                        break
                else:
                    # Get or create the task for the next value
                    if pending_next is None:

                        async def _next() -> Any:
                            return await gen_iter.__anext__()

                        pending_next = asyncio.create_task(_next())

                    # Wait with timeout — asyncio.wait does NOT cancel the
                    # task on timeout, so __anext__() survives across
                    # heartbeat intervals without needing asyncio.shield.
                    done, _ = await asyncio.wait(
                        {pending_next},
                        timeout=heartbeat_interval,
                    )

                    if not done:
                        # Timeout: generator is idle — send heartbeat
                        if disconnected.is_set():
                            break
                        try:
                            await send(
                                {
                                    "type": "http.response.body",
                                    "body": b": heartbeat\n\n",
                                    "more_body": True,
                                }
                            )
                            if trace_sink is not None:
                                trace_sink("heartbeat", {})
                        except RuntimeError:
                            if trace_sink is not None:
                                trace_sink("send_failed", {"during": "heartbeat"})
                            break  # Response already closed (client disconnected)
                        continue

                    # Task completed — retrieve result
                    pending_next = None
                    try:
                        value = done.pop().result()
                    except StopAsyncIteration:
                        break

                # Error boundary: per-event isolation.  A rendering failure
                # in one block should not kill the entire stream.
                try:
                    frame = None
                    if isinstance(value, FragmentDelta):
                        if dialect == "htmx4" and not needs_snapshot:
                            frame = value.frame
                        else:
                            value = value.full
                    if frame is not None and frame.body is not None:
                        body = frame.body
                    else:
                        payload = value
                        if isinstance(value, FragmentDelta):
                            payload = _render_delta(value, kida_env)
                            if isinstance(payload, Fragment):
                                # A private full-list fallback must never enter a shared slot.
                                frame = None
                                value = payload
                        body = _format_event(
                            payload,
                            default_event=event_stream.event_type,
                            kida_env=kida_env,
                            dialect=dialect,
                        ).encode("utf-8")
                        if frame is not None:
                            frame.body = body
                    if isinstance(value, Fragment):
                        needs_snapshot = False
                    if trace_sink is not None:
                        trace_sink(
                            "event",
                            _trace_event_payload(value, body.decode("utf-8"), dialect=dialect),
                        )
                except Exception as render_exc:
                    needs_snapshot = True
                    from chirp.server.terminal_errors import log_error

                    log_error(render_exc)
                    if trace_sink is not None:
                        trace_sink(
                            "render_error",
                            {
                                "value_type": type(value).__name__,
                                "error_type": type(render_exc).__name__,
                                "message": str(render_exc),
                            },
                        )
                    # Always send an error event so clients know an event
                    # was lost.  In debug mode, include targeted block info;
                    # in production, send a generic error event.
                    if debug:
                        sse_text = _format_error_event(value, render_exc, dialect=dialect)
                    else:
                        sse_text = SSEEvent(
                            data="Event rendering failed",
                            event="error",
                        ).encode()

                    body = sse_text.encode("utf-8")

                if body:
                    try:
                        await send_body(body)
                    except RuntimeError:
                        if trace_sink is not None:
                            trace_sink("send_failed", {"during": "event"})
                        break  # Response already closed (client disconnected)
        except asyncio.CancelledError:
            if trace_sink is not None and (drain is None or not drain.done()):
                trace_sink("cancelled", {})
        except Exception as exc:
            # Log with structured formatting for kida errors
            from chirp.server.terminal_errors import (
                _is_kida_error,
                _plain_error_message,
                is_client_disconnect,
                log_error,
            )

            if is_client_disconnect(exc):
                # The peer vanished mid-stream (TCP reset / broken pipe). Benign:
                # the socket is gone, so there is nothing to send and nothing to
                # alert on. Log at DEBUG and fall through to cleanup — do NOT emit
                # a 500-class "Server error" for a client that simply left.
                logger.debug("SSE client disconnected mid-stream: %r", exc)
                if trace_sink is not None:
                    trace_sink("client_disconnect", {"error_type": type(exc).__name__})
            else:
                log_error(exc)
                if trace_sink is not None:
                    trace_sink(
                        "generator_error",
                        {
                            "error_type": type(exc).__name__,
                            "message": str(exc),
                        },
                    )

                # Send an error event so the client can react
                if debug:
                    if _is_kida_error(exc):
                        detail = _plain_error_message(exc)
                    else:
                        import traceback

                        detail = traceback.format_exc()
                else:
                    detail = "Internal server error"
                error_event = SSEEvent(data=detail, event="error")
                with contextlib.suppress(Exception):
                    await send_body(error_event.encode().encode("utf-8"))
        finally:
            # Always clean up pending __anext__ task — whether we exited
            # normally, via CancelledError (disconnect), or via exception.
            if pending_next is not None:
                if not pending_next.done():
                    pending_next.cancel()
                with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                    await pending_next
            # Close the generator so user try/finally blocks run
            # (e.g. database connection cleanup, file handle release).
            # AsyncIterator doesn't guarantee aclose(); AsyncGenerator does.
            _aclose = getattr(gen_iter, "aclose", None)
            if _aclose is not None:
                with contextlib.suppress(Exception):
                    await _aclose()
            # Reset the request-scoped vars last so they stay live through
            # generator aclose() (user try/finally blocks may render a final
            # Fragment that reads the request/user/CSRF/g). Each resets the same
            # var it set, so a later unrelated request never sees this stream's
            # identity or g — critical under free-threading (3.14t).
            if g_token is not None:
                from chirp.context import g

                g._restore_reset(g_token)
            if csrf_token_token is not None:
                from chirp.middleware.csrf import _reset_stream_csrf

                _reset_stream_csrf(csrf_token_token, csrf_field_token)
            if auth_user_token is not None:
                from chirp.middleware.auth import _reset_stream_user

                _reset_stream_user(auth_user_token)
            if csp_nonce_token is not None:
                from chirp.middleware.csp_nonce import _reset_csp_nonce

                _reset_csp_nonce(csp_nonce_token)
            if request_id_token is not None:
                from chirp.logging import request_id_var

                request_id_var.reset(request_id_token)
            if request_token is not None:
                from chirp.context import request_var

                request_var.reset(request_token)

    # Run producer and disconnect monitor concurrently
    runtime_context = captured_context.runtime_context if captured_context else None

    def _start_producer_task() -> asyncio.Task[None]:
        return asyncio.create_task(produce_events())

    if runtime_context is not None:
        producer_task = runtime_context.run(_start_producer_task)
    else:
        producer_task = asyncio.create_task(produce_events())
    monitor_task = asyncio.create_task(monitor_disconnect())

    tasks = {producer_task, monitor_task}
    if send_lock is not None:
        tasks.add(asyncio.create_task(idle_heartbeats(send_lock)))
    try:
        try:
            # The worker owns the shared signal. Never cancel it on a client disconnect.
            waiting: set[asyncio.Future[Any]] = set(tasks)
            if drain is not None:
                waiting.add(drain)
            _, pending = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
            if drain is not None and drain.done():
                # A deployment is not application completion. Let EventSource reconnect.
                close_event = None
                if trace_sink is not None:
                    trace_sink("drain", {"during": drain.result()})
            elif trace_sink is not None and monitor_task.done() and not producer_task.done():
                trace_sink("disconnect", {})
        finally:
            # An ASGI server can cancel the request before the disconnect monitor wins.
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for task in pending & tasks:
            if not task.cancelled():
                task.result()
    finally:
        if close_event:
            with contextlib.suppress(Exception):
                close_payload = SSEEvent(data="complete", event=close_event).encode()
                await send(
                    {
                        "type": "http.response.body",
                        "body": close_payload.encode("utf-8"),
                        "more_body": True,
                    }
                )
                if trace_sink is not None:
                    trace_sink("close_event", {"event": close_event})
        # Close the stream
        await send(
            {
                "type": "http.response.body",
                "body": b"",
                "more_body": False,
            }
        )
        if trace_sink is not None:
            trace_sink("closed", {})


def _render_delta(value: FragmentDelta, env: Environment | None) -> SSEEvent | Fragment:
    """Render all edits before sending. A failed batch degrades to a single complete list."""
    if not value.edits:
        return value.full
    try:
        return SSEEvent(data="".join(_row_partial(edit, env, value.render) for edit in value.edits))
    except Exception:
        logger.exception("Row block failed, rendering the complete list")
        return value.full


def _row_partial(
    edit: Fragment, env: Environment | None, render: Callable[[Fragment], str] | None
) -> str:
    from chirp.templating.integration import render_fragment

    if env is None or edit.target is None:
        raise RuntimeError("Row updates require a Kida environment and a DOM target")
    target = _validate_htmx4_sse_target(edit.target)
    html = render(edit) if render is not None else render_fragment(env, edit)
    if not html.strip():
        raise RuntimeError(f"Empty row block {edit.block_name!r}")
    return f'<hx-partial hx-target="#{target}" hx-swap="innerHTML">{html}</hx-partial>'


def _format_event(
    value: Any,
    *,
    default_event: str | None = None,
    kida_env: Environment | None = None,
    dialect: _SSEDialect = "legacy",
) -> str:
    """Convert a yielded value to SSE wire format.

    Dispatch:
        - ``SSEEvent`` -> encode as-is
        - ``Fragment`` -> render via kida, then use the selected client envelope
        - ``str`` -> wrap as data
        - ``dict`` -> JSON-serialize as data
    """
    if isinstance(value, SSEEvent):
        return value.encode()

    if isinstance(value, _SignalUpdate):
        if dialect == "htmx4":
            selector = f'[data-chirp-signal="{escape(value.name, quote=True)}"]'
            partial = f"<hx-partial hx-target='{selector}'>{value.data}</hx-partial>"
            return SSEEvent(data=partial).encode()
        return SSEEvent(data=value.data, event=value.name).encode()

    if isinstance(value, Fragment):
        if kida_env is None:
            raise RuntimeError("Fragment events require kida integration.")
        from chirp.templating.integration import render_fragment

        html = render_fragment(kida_env, value).strip()
        if not html:
            msg = (
                f"SSE Fragment {value.template_name!r}:{value.block_name!r} "
                "rendered empty HTML; refusing to send a visible empty swap."
            )
            raise RuntimeError(msg)
        if dialect == "htmx4" and value.target is not None:
            target = escape(_validate_htmx4_sse_target(value.target), quote=True)
            swap_attr = f' hx-swap="{escape(value.swap, quote=True)}"' if value.swap else ""
            html = f'<hx-partial hx-target="#{target}"{swap_attr}>{html}</hx-partial>'
            return SSEEvent(data=html).encode()
        if dialect == "htmx4":
            return SSEEvent(data=html).encode()

        # Legacy htmx uses the Fragment target as a named SSE channel. No OOB
        # wrapper is added because replacing the listener would break later
        # events on the same connection.
        event_name = value.target or default_event
        event = SSEEvent(data=html, event=event_name)
        return event.encode()

    if isinstance(value, str):
        event = SSEEvent(data=value, event=default_event)
        return event.encode()

    if isinstance(value, dict):
        event = SSEEvent(data=json_module.dumps(value, default=str), event=default_event)
        return event.encode()

    # Unknown type: convert to string
    event = SSEEvent(data=str(value), event=default_event)
    return event.encode()


def _trace_event_payload(
    value: Any,
    sse_text: str,
    *,
    dialect: _SSEDialect = "legacy",
) -> dict[str, Any]:
    """Return bounded metadata about a formatted SSE event."""
    event_name = None
    event_id = None
    retry = None
    data_lines = 0
    for line in sse_text.splitlines():
        if line.startswith("event: "):
            event_name = line[7:]
        elif line.startswith("id: "):
            event_id = line[4:]
        elif line.startswith("retry: "):
            retry = line[7:]
        elif line.startswith("data: "):
            data_lines += 1
    message_class = "named-dom-event" if event_name is not None else "unnamed-data"
    target = None
    swap = None
    if isinstance(value, Fragment):
        if dialect == "htmx4" and value.target:
            message_class = "targeted-partial"
            target = f"#{value.target}"
            swap = value.swap or "innerHTML"
        elif dialect == "htmx4":
            message_class = "html-swap"
        else:
            message_class = "named-fragment" if value.target else "html-swap"
            target = value.target
    elif isinstance(value, FragmentDelta):
        message_class = "row-partials"
        swap = "innerHTML"
    elif isinstance(value, _SignalUpdate):
        message_class = "signal-partial" if dialect == "htmx4" else "named-signal"
        target = f'[data-chirp-signal="{value.name}"]' if dialect == "htmx4" else value.name
        swap = "innerHTML"
    elif event_name is None and "hx-swap-oob" in sse_text:
        message_class = "oob-html"
    return {
        "dialect": dialect,
        "value_type": type(value).__name__,
        "message_class": message_class,
        "target": target,
        "swap": swap,
        "event": event_name,
        "id": event_id,
        "retry": retry,
        "data_lines": data_lines,
    }


def _format_error_event(
    value: Any,
    exc: Exception,
    *,
    dialect: _SSEDialect = "legacy",
) -> str:
    """Format an error as an SSE event for a failed render.

    For targeted ``Fragment`` values, htmx 2 uses the named event and htmx 4
    uses an unnamed partial so the error replaces the specific block in the
    DOM. This keeps the broken block visible without changing render surfaces.

    For other value types, sends a generic ``error`` event.
    """
    from chirp.server.terminal_errors import _is_kida_error, _plain_error_message

    detail = _plain_error_message(exc) if _is_kida_error(exc) else f"{type(exc).__name__}: {exc}"

    if isinstance(value, Fragment) and value.target:
        plain_msg = _plain_error_message(exc)
        html = (
            f'<div class="chirp-block-error" data-block="{escape(value.block_name)}">'
            f"<strong>{escape(type(exc).__name__)}</strong>: {escape(plain_msg)}"
            f"</div>"
        )
        if dialect == "htmx4":
            if _HTMX4_PARTIAL_TARGET.fullmatch(value.target):
                target = escape(value.target, quote=True)
                partial = f'<hx-partial hx-target="#{target}">{html}</hx-partial>'
                return SSEEvent(data=partial).encode()
            return SSEEvent(data=detail, event="error").encode()
        return SSEEvent(data=html, event=value.target).encode()

    if isinstance(value, _SignalUpdate):
        if dialect == "htmx4":
            selector = f'[data-chirp-signal="{escape(value.name, quote=True)}"]'
            partial = (
                f"<hx-partial hx-target='{selector}'>"
                f'<span class="chirp-signal-error">{escape(detail)}</span>'
                "</hx-partial>"
            )
            return SSEEvent(data=partial).encode()
        return SSEEvent(data=detail, event=value.name).encode()

    return SSEEvent(data=detail, event="error").encode()
