"""HTTP response with chainable .with_*() transformation API.

Each transformation returns a new Response. Immutable by convention,
built incrementally by design.
"""

import contextvars
import json as json_module
import mimetypes
from collections.abc import AsyncIterator, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from chirp.http.cookies import SetCookie

if TYPE_CHECKING:
    from chirp.http.handoff import FocusHandoff
    from chirp.http.request import Request

type RenderIntent = Literal["unknown", "full_page", "fragment"]

STOP_POLLING: int = 286
"""HTTP status code that tells htmx to stop polling (htmx extension)."""

_HEADERS_TYPE_ERROR = (
    "headers must be a mapping of names to values or a sequence of (name, value) pairs"
)


def _normalize_headers(headers: object) -> tuple[tuple[str, str], ...]:
    """Coerce response headers to the canonical tuple-of-pairs form.

    ``Response(..., headers={"X-Custom": "val"})`` is a common construction
    pattern. Iterating a mapping yields keys, so the sender later fails with
    ``too many values to unpack``. Normalize mappings here; reject values that
    cannot be read as header pairs with a clear ``TypeError``.
    """
    if isinstance(headers, Mapping):
        pairs: Iterable[object] = headers.items()
    elif isinstance(headers, (str, bytes, bytearray)) or not isinstance(headers, Iterable):
        raise TypeError(_HEADERS_TYPE_ERROR)
    else:
        pairs = headers
    normalized: list[tuple[str, str]] = []
    for item in pairs:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            raise TypeError(_HEADERS_TYPE_ERROR)
        name, value = item
        if not isinstance(name, str) or not isinstance(value, str):
            raise TypeError(_HEADERS_TYPE_ERROR)
        normalized.append((name, value))
    return tuple(normalized)


@dataclass(frozen=True, slots=True)
class Response:
    """An HTTP response built through immutable transformations.

    Construct with a body, then chain ``.with_*()`` calls to set
    status, headers, and cookies. Each call returns a new ``Response``.

    ``headers`` may be the canonical tuple of ``(name, value)`` pairs or a
    mapping such as ``{"X-Custom": "val"}``. Mappings are normalized to the
    tuple form at construction. Repeated header names need the tuple form.
    """

    body: str | bytes = ""
    status: int = 200
    content_type: str = "text/html; charset=utf-8"
    headers: tuple[tuple[str, str], ...] = ()
    cookies: tuple[SetCookie, ...] = ()
    render_intent: RenderIntent = "unknown"  # unknown | full_page | fragment
    _focus_handoff: FocusHandoff | None = field(default=None, repr=False, kw_only=True)
    _focus_handoff_rendered: bool = field(default=False, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", _normalize_headers(self.headers))

    # -- Chainable transformations --

    def with_status(self, status: int) -> Response:
        """Return a new Response with a different status code."""
        return replace(self, status=status)

    def with_header(self, name: str, value: str) -> Response:
        """Return a new Response with an additional header."""
        return replace(self, headers=(*self.headers, (name, value)))

    def with_vary(self, *fields: str) -> Response:
        """Append field(s) to the ``Vary`` header without duplicating values.

        Merges with any existing ``Vary`` header so that CORS
        (``Vary: Origin``) and content negotiation (``Vary: HX-Request``)
        compose correctly.
        """
        existing = self.header("Vary")
        current: set[str] = set()
        if existing:
            current = {v.strip() for v in existing.split(",")}
        new_fields = [f for f in fields if f not in current]
        if not new_fields and existing:
            return self
        merged = ", ".join(sorted(current | set(fields)))
        # Replace existing Vary header if present
        if existing is not None:
            filtered = tuple((n, v) for n, v in self.headers if n.lower() != "vary")
            return replace(self, headers=(*filtered, ("Vary", merged)))
        return self.with_header("Vary", merged)

    def with_headers(self, headers: Mapping[str, str]) -> Response:
        """Return a new Response with additional headers."""
        new = tuple(headers.items())
        return replace(self, headers=(*self.headers, *new))

    def with_content_type(self, content_type: str) -> Response:
        """Return a new Response with a different content type."""
        return replace(self, content_type=content_type)

    def with_render_intent(self, render_intent: RenderIntent) -> Response:
        """Return a new Response with response render intent metadata."""
        return replace(self, render_intent=render_intent)

    def with_cookie(
        self,
        name: str,
        value: str,
        *,
        max_age: int | None = None,
        path: str = "/",
        domain: str | None = None,
        secure: bool = False,
        httponly: bool = True,
        samesite: str = "lax",
    ) -> Response:
        """Return a new Response with an additional Set-Cookie."""
        cookie = SetCookie(
            name=name,
            value=value,
            max_age=max_age,
            path=path,
            domain=domain,
            secure=secure,
            httponly=httponly,
            samesite=samesite,
        )
        return replace(self, cookies=(*self.cookies, cookie))

    def without_cookie(self, name: str, path: str = "/") -> Response:
        """Return a new Response that deletes a cookie (Max-Age=0)."""
        cookie = SetCookie(name=name, value="", max_age=0, path=path)
        return replace(self, cookies=(*self.cookies, cookie))

    # -- htmx response headers --

    def with_hx_redirect(self, url: str) -> Response:
        """Tell htmx to do a full-page redirect (like entering a URL).

        Sets the ``HX-Redirect`` response header.
        """
        return self.with_header("HX-Redirect", url)

    def with_hx_location(
        self,
        url: str,
        *,
        target: str | None = None,
        swap: str | None = None,
        source: str | None = None,
        event: str | None = None,
        select: str | None = None,
        values: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Tell htmx to navigate via AJAX (like clicking a boosted link).

        When only *url* is provided, sets ``HX-Location`` to the plain
        URL string.  When any extra option is given, sets the header to
        a JSON object per the htmx ``HX-Location`` spec.
        """
        opts: dict[str, str | dict[str, Any] | None] = {
            "target": target,
            "swap": swap,
            "source": source,
            "event": event,
            "select": select,
        }
        has_opts = (
            any(v is not None for v in opts.values()) or values is not None or headers is not None
        )
        if not has_opts:
            return self.with_header("HX-Location", url)
        obj: dict[str, Any] = {
            "path": url,
            **{key: val for key, val in opts.items() if val is not None},
        }
        if values is not None:
            obj["values"] = values
        if headers is not None:
            obj["headers"] = headers
        return self.with_header("HX-Location", json_module.dumps(obj))

    def with_hx_retarget(self, selector: str) -> Response:
        """Override the target element for this response.

        Sets the ``HX-Retarget`` response header to a CSS selector.
        """
        return self.with_header("HX-Retarget", selector)

    def with_hx_reswap(self, strategy: str) -> Response:
        """Override the swap strategy for this response.

        Sets the ``HX-Reswap`` response header.  Accepts any valid
        ``hx-swap`` value (e.g. ``"innerHTML"``, ``"outerHTML"``,
        ``"beforeend"``).
        """
        return self.with_header("HX-Reswap", strategy)

    def with_hx_reselect(self, selector: str) -> Response:
        """Override the hx-select for this response.

        Sets the ``HX-Reselect`` response header to a CSS selector that
        chooses which part of the response is used for swapping, overriding
        any ``hx-select`` on the triggering element.
        """
        return self.with_header("HX-Reselect", selector)

    def _merge_hx_trigger(self, header_name: str, event: str | dict[str, Any]) -> Response:
        """Merge an event into an ``HX-Trigger*`` header.

        Multiple calls are merged into a single JSON object so that all
        events travel in one header value. A plain string event ``"foo"``
        becomes ``{"foo": true}`` during merge; a dict is merged directly.
        """
        # Build the new events dict from the incoming event
        if isinstance(event, str):
            new_events: dict[str, Any] = {event: True}
        else:
            new_events = dict(event)

        # Check for an existing header value to merge with
        existing = self.header(header_name)
        if existing is not None:
            # Parse existing: could be plain string "evt" or JSON {"evt": {...}}
            try:
                parsed = json_module.loads(existing)
                if isinstance(parsed, dict):
                    merged = {**parsed, **new_events}
                else:
                    # Non-dict JSON (shouldn't happen, but be safe)
                    merged = {existing: True, **new_events}
            except json_module.JSONDecodeError, ValueError:
                # Plain string event name
                merged = {existing: True, **new_events}
            # Remove the old header, add the merged one
            filtered = tuple((n, v) for n, v in self.headers if n.lower() != header_name.lower())
            return replace(self, headers=(*filtered, (header_name, json_module.dumps(merged))))

        # No existing header — single event can stay as plain string
        if isinstance(event, str):
            return self.with_header(header_name, event)
        return self.with_header(header_name, json_module.dumps(event))

    def with_hx_trigger(self, event: str | dict[str, Any]) -> Response:
        """Trigger a client-side event after the response is received.

        Sets the ``HX-Trigger`` response header.  Accepts a plain
        event name string or a dict for events with payloads::

            .with_hx_trigger("closeModal")
            .with_hx_trigger({"showToast": {"message": "Saved!"}})

        Multiple calls are merged into a single JSON header::

            .with_hx_trigger("a").with_hx_trigger("b")
            # -> HX-Trigger: {"a": true, "b": true}
        """
        return self._merge_hx_trigger("HX-Trigger", event)

    def with_hx_trigger_after_settle(self, event: str | dict[str, Any]) -> Response:
        """Build the htmx 2/generic after-settle wire header.

        Sets the ``HX-Trigger-After-Settle`` response header.
        Multiple calls are merged into a single JSON header. Htmx 4 removed
        this header; provisioned preview htmx requests fail before send and
        migrate to rendered data plus an ``htmx:after:settle`` listener.
        """
        return self._merge_hx_trigger("HX-Trigger-After-Settle", event)

    def with_hx_trigger_after_swap(self, event: str | dict[str, Any]) -> Response:
        """Build the htmx 2/generic after-swap wire header.

        Sets the ``HX-Trigger-After-Swap`` response header.
        Multiple calls are merged into a single JSON header. Htmx 4 removed
        this header; provisioned preview htmx requests fail before send and
        migrate to rendered data plus an ``htmx:before:settle`` listener.
        """
        return self._merge_hx_trigger("HX-Trigger-After-Swap", event)

    def with_hx_triggers(self, **events: Any) -> Response:
        """Set multiple ``HX-Trigger`` events in a single call.

        Each keyword argument becomes an event name. Values are payloads
        (use ``True`` for events with no data)::

            .with_hx_triggers(closeModal=True, showToast={"message": "Saved!"})
            # -> HX-Trigger: {"closeModal": true, "showToast": {"message": "Saved!"}}
        """
        return self._merge_hx_trigger("HX-Trigger", events)

    def with_hx_push_url(self, url: str | bool) -> Response:
        """Push a URL into the browser history stack.

        Sets the ``HX-Push-Url`` response header.  Pass a URL string
        or ``False`` to prevent htmx from pushing.
        """
        value = url if isinstance(url, str) else ("true" if url else "false")
        return self.with_header("HX-Push-Url", value)

    def with_hx_replace_url(self, url: str | bool) -> Response:
        """Replace the current URL in the browser location bar.

        Sets the ``HX-Replace-Url`` response header.  Pass a URL
        string or ``False`` to prevent htmx from replacing.
        """
        value = url if isinstance(url, str) else ("true" if url else "false")
        return self.with_header("HX-Replace-Url", value)

    def with_hx_refresh(self) -> Response:
        """Tell htmx to do a full page refresh.

        Sets ``HX-Refresh: true``.
        """
        return self.with_header("HX-Refresh", "true")

    def with_hx_stop_polling(self) -> Response:
        """Tell htmx to stop polling this endpoint.

        Sets the response status to 286 (``STOP_POLLING``).
        """
        return self.with_status(STOP_POLLING)

    # -- Header lookup --

    def header(self, name: str, default: str | None = None) -> str | None:
        """Return the first header value matching *name* (case-insensitive)."""
        target = name.lower()
        for hname, hvalue in self.headers:
            if hname.lower() == target:
                return hvalue
        return default

    # -- Body helpers --

    @property
    def body_bytes(self) -> bytes:
        """Body as bytes."""
        if isinstance(self.body, str):
            return self.body.encode("utf-8")
        return self.body

    @property
    def text(self) -> str:
        """Body as string."""
        if isinstance(self.body, bytes):
            return self.body.decode("utf-8")
        return self.body

    @property
    def json(self) -> Any:
        """Body parsed as JSON.

        Raises ``ValueError`` if the body is not valid JSON.
        """
        return json_module.loads(self.text)


@dataclass(frozen=True, slots=True)
class JSONResponse(Response):
    """A compact JSON response serialized directly to bytes.

    Use this for narrow progressive-enhancement endpoints such as typeahead
    data islands. Chirp's primary response model remains HTML return types;
    ``JSONResponse`` is not a parallel REST serialization layer.
    """

    body: bytes = b""
    content_type: str = "application/json; charset=utf-8"

    @classmethod
    def from_value(
        cls,
        value: Any,
        *,
        status: int = 200,
        headers: Mapping[str, str] | None = None,
    ) -> JSONResponse:
        """Serialize *value* once and return a JSONResponse."""
        response = cls(
            body=json_module.dumps(value, default=str, separators=(",", ":")).encode("utf-8"),
            status=status,
        )
        if headers:
            return replace(response, headers=tuple(headers.items()))
        return response


@dataclass(frozen=True, slots=True)
class Redirect:
    """A redirect response."""

    url: str
    status: int = 302
    headers: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", _normalize_headers(self.headers))


def hx_redirect(
    url: str,
    *,
    status: int = 303,
    body: str | bytes = "",
    headers: Mapping[str, str] | None = None,
) -> Response:
    """Build a redirect response for htmx and non-htmx clients.

    Sets both ``Location`` and ``HX-Redirect``. The negotiation layer strips
    the conflicting header per client: htmx requests receive ``200`` with
    ``HX-Redirect`` only (no ``Location``, which XHR would follow first);
    non-htmx requests receive the HTTP redirect via ``Location`` only.

    For form POST success paths, prefer :class:`~chirp.templating.returns.FormAction`
    or :class:`~chirp.templating.returns.MutationResult`, which apply the same
    negotiation automatically.
    """
    response = (
        Response(body=body).with_status(status).with_header("Location", url).with_hx_redirect(url)
    )
    if headers:
        response = response.with_headers(headers)
    return response


@dataclass(frozen=True, slots=True)
class FileResponse:
    """A file response served from disk with conditional-GET and Range support.

    The body is streamed from disk by a dedicated ASGI sender
    (:func:`chirp.server.sender.send_file_response`) rather than read fully into
    memory, so large files do not grow worker RSS unboundedly. The sender emits
    ``ETag``, ``Last-Modified`` and ``Accept-Ranges: bytes`` and honours
    conditional requests (``If-None-Match`` / ``If-Modified-Since`` -> 304) and a
    single byte ``Range`` (-> 206, ``416`` when unsatisfiable).

    ``content_type`` is auto-detected from the path via :mod:`mimetypes` when
    left as ``None`` (defaulting to ``application/octet-stream``).

    The file is ``stat``-ed at *send* time, not at construction, so the dataclass
    stays cheap and immutable. ``ETag`` is derived from size + mtime (not a content
    hash) — it is stable for a given file on disk but changes across rebuilds that
    rewrite mtimes; this is intentional given Chirp ships no asset pipeline.

    Like :class:`Response`, exposes the chainable ``.with_*()`` / ``.header()``
    API so middleware can modify headers/status without special-casing the type.

    ``conditional`` controls whether the sender evaluates 304/206 (disabled for
    error bodies such as a custom 404 page, where caching a 304 would be wrong).

    **Injected static HTML.** When an HTML-injection middleware (``HTMLInject`` /
    ``StreamingHTMLInject`` / ``AlpineInject``) is active, a ``text/html``
    FileResponse is materialized into a buffered :class:`Response` so the snippet
    can be inserted; that path does *not* reach ``send_file_response``. The
    middleware rebuilds conditional-GET over the post-injection body
    (``Last-Modified`` from mtime, a content-hash ``ETag`` only when the snippet
    is nonce-free, 304 on match) but **drops Range / Accept-Ranges** — byte
    offsets shift once a snippet is inserted, so partial fetches against the file
    would return wrong bytes. Non-HTML files and HTML served without an inject
    middleware keep full Range here.
    """

    path: Path
    status: int = 200
    content_type: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    chunk_size: int = 64 * 1024
    stream_threshold: int = 1024 * 1024
    conditional: bool = True
    cookies: tuple[SetCookie, ...] = ()
    render_intent: RenderIntent = "unknown"

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", _normalize_headers(self.headers))

    @property
    def resolved_content_type(self) -> str:
        """Content type, auto-detected from the path when not set explicitly."""
        if self.content_type is not None:
            return self.content_type
        guessed, _ = mimetypes.guess_type(str(self.path))
        return guessed or "application/octet-stream"

    # -- Chainable transformations (mirror Response so middleware composes) --

    def with_status(self, status: int) -> FileResponse:
        """Return a new FileResponse with a different status code."""
        return replace(self, status=status)

    def with_header(self, name: str, value: str) -> FileResponse:
        """Return a new FileResponse with an additional header."""
        return replace(self, headers=(*self.headers, (name, value)))

    def with_headers(self, headers: Mapping[str, str]) -> FileResponse:
        """Return a new FileResponse with additional headers."""
        new = tuple(headers.items())
        return replace(self, headers=(*self.headers, *new))

    def with_content_type(self, content_type: str) -> FileResponse:
        """Return a new FileResponse with an explicit content type."""
        return replace(self, content_type=content_type)

    def with_render_intent(self, render_intent: RenderIntent) -> FileResponse:
        """Return a new FileResponse with response render intent metadata."""
        return replace(self, render_intent=render_intent)

    def with_cookie(
        self,
        name: str,
        value: str,
        *,
        max_age: int | None = None,
        path: str = "/",
        domain: str | None = None,
        secure: bool = False,
        httponly: bool = True,
        samesite: str = "lax",
    ) -> FileResponse:
        """Return a new FileResponse with an additional Set-Cookie."""
        cookie = SetCookie(
            name=name,
            value=value,
            max_age=max_age,
            path=path,
            domain=domain,
            secure=secure,
            httponly=httponly,
            samesite=samesite,
        )
        return replace(self, cookies=(*self.cookies, cookie))

    def header(self, name: str, default: str | None = None) -> str | None:
        """Return the first header value matching *name* (case-insensitive)."""
        target = name.lower()
        for hname, hvalue in self.headers:
            if hname.lower() == target:
                return hvalue
        return default


@dataclass(frozen=True, slots=True)
class StreamingResponse:
    """A streaming HTTP response that sends chunks progressively.

    Used for chunked transfer encoding: headers are sent immediately,
    then each chunk is sent as an ASGI body message with ``more_body=True``.

    Supports the same ``.with_*()`` chainable API as ``Response``
    so middleware can modify headers/status without knowing the
    response is streamed.

    ``render_intent`` mirrors :class:`Response` so HTML middleware (e.g.
    :class:`~chirp.middleware.inject.AlpineInject`) can skip fragments.
    """

    chunks: Iterator[str] | AsyncIterator[str]
    status: int = 200
    content_type: str = "text/html; charset=utf-8"
    headers: tuple[tuple[str, str], ...] = ()
    render_intent: RenderIntent = "unknown"
    request_context: Request | None = None
    #: Live CSP nonce captured at construction (inside the middleware/handler
    #: scope) so the sender can re-establish the nonce ContextVar while the
    #: chunk generator drains. ``None`` when CSP nonces are not enabled.
    csp_nonce: str | None = None
    #: Auth user captured at construction for deferred stream rendering.
    auth_user: Any | None = None
    #: CSRF token + field name captured at construction for deferred rendering.
    csrf_token: str | None = None
    csrf_field_name: str | None = None
    #: Shallow copy of ``g``'s store captured at construction, re-installed by
    #: the sender while the chunk generator drains. ``None`` when ``g`` was
    #: never touched in the handler.
    g_snapshot: dict[str, Any] | None = None

    # Context of the handler and middleware that produced the chunks.
    _runtime_context: contextvars.Context | None = field(default=None, repr=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "headers", _normalize_headers(self.headers))

    def with_status(self, status: int) -> StreamingResponse:
        """Return a new StreamingResponse with a different status code."""
        return replace(self, status=status)

    def with_header(self, name: str, value: str) -> StreamingResponse:
        """Return a new StreamingResponse with an additional header."""
        return replace(self, headers=(*self.headers, (name, value)))

    def with_headers(self, headers: Mapping[str, str]) -> StreamingResponse:
        """Return a new StreamingResponse with additional headers."""
        new = tuple(headers.items())
        return replace(self, headers=(*self.headers, *new))

    def with_content_type(self, content_type: str) -> StreamingResponse:
        """Return a new StreamingResponse with a different content type."""
        return replace(self, content_type=content_type)

    def header(self, name: str, default: str | None = None) -> str | None:
        """Return the first header value matching *name* (case-insensitive)."""
        target = name.lower()
        for hname, hvalue in self.headers:
            if hname.lower() == target:
                return hvalue
        return default

    def with_cookie(
        self,
        name: str,
        value: str,
        *,
        max_age: int | None = None,
        path: str = "/",
        domain: str | None = None,
        secure: bool = False,
        httponly: bool = True,
        samesite: str = "lax",
    ) -> StreamingResponse:
        """Return a new StreamingResponse with a Set-Cookie header."""
        cookie = SetCookie(
            name=name,
            value=value,
            max_age=max_age,
            path=path,
            domain=domain,
            secure=secure,
            httponly=httponly,
            samesite=samesite,
        )
        return self.with_header("Set-Cookie", cookie.to_header_value())

    def with_render_intent(self, render_intent: RenderIntent) -> StreamingResponse:
        """Return a new StreamingResponse with fragment vs full-page intent."""
        return replace(self, render_intent=render_intent)


@dataclass(frozen=True, slots=True)
class SSEResponse:
    """Sentinel response for Server-Sent Events.

    Wraps an EventStream and requires direct ASGI send/receive access
    (the handler bypasses the normal _send_response path).

    Provides no-op ``.with_*()`` methods so middleware chains don't crash.
    SSE headers (text/event-stream, no-cache) are always sent by the SSE
    handler itself; any middleware header modifications are ignored.

    A warning is logged the first time a no-op method is called, so
    middleware authors know their modifications are being silently dropped.
    """

    event_stream: Any  # EventStream (avoided import cycle)
    kida_env: Any = None  # kida Environment | None
    #: Live CSP nonce captured at negotiation time (inside the middleware/handler
    #: scope) so the SSE drain can re-establish the nonce ContextVar while events
    #: are produced. ``CSPNonceMiddleware`` resets the var the instant the handler
    #: returns — before ``handle_sse`` runs — so framework inline scripts emitted
    #: inside a yielded ``Fragment`` would otherwise render with a dead nonce.
    #: ``None`` when CSP nonces are not enabled.
    csp_nonce: str | None = None
    #: Request-scoped state captured at negotiation time (while middleware
    #: ContextVars are live) so the SSE drain (``produce_events``) can
    #: re-establish identical context for the life of the connection. The
    #: handler ``finally`` resets these the instant it returns — before
    #: ``handle_sse`` runs — so ``get_request()`` / ``get_user()`` /
    #: ``get_csrf_token()`` / ``g`` inside the EventStream generator would
    #: otherwise raise ``LookupError`` or return ``AnonymousUser``.
    #:
    #: SSE identity is **pinned at connect time**: these snapshots are fixed for
    #: the connection's lifetime. A user logged out or permission-revoked
    #: mid-stream keeps the connect-time identity until they reconnect.
    request_context: Request | None = None
    auth_user: Any | None = None
    csrf_token: str | None = None
    csrf_field_name: str | None = None
    g_snapshot: dict[str, Any] | None = None
    #: :func:`contextvars.copy_context` snapshot from negotiation time so the SSE
    #: producer task inherits OTel span context after the handler ``finally``
    #: resets request-scoped ContextVars.
    runtime_context: contextvars.Context | None = None
    _noop_warned: bool = False

    def _warn_noop(self, method: str) -> None:
        if not self._noop_warned:
            # Bypass frozen restriction for this internal flag.
            object.__setattr__(self, "_noop_warned", True)
            import logging

            logging.getLogger("chirp.server").warning(
                "SSEResponse.%s() is a no-op — SSE headers are fixed by the "
                "protocol handler. Middleware modifications are silently "
                "ignored for SSE streams.",
                method,
            )

    def with_status(self, status: int) -> SSEResponse:
        """No-op: SSE always sends 200."""
        self._warn_noop("with_status")
        return self

    def with_header(self, name: str, value: str) -> SSEResponse:
        """No-op: SSE headers are fixed by the protocol handler."""
        self._warn_noop("with_header")
        return self

    def with_headers(self, headers: Mapping[str, str]) -> SSEResponse:
        """No-op: SSE headers are fixed by the protocol handler."""
        self._warn_noop("with_headers")
        return self

    def with_content_type(self, content_type: str) -> SSEResponse:
        """No-op: SSE content type is always text/event-stream."""
        return self

    def with_render_intent(self, render_intent: RenderIntent) -> SSEResponse:
        """No-op: SSE streams bypass normal response metadata."""
        return self

    def with_cookie(
        self,
        name: str = "",
        value: str = "",
        **kwargs: Any,
    ) -> SSEResponse:
        """No-op: SSE responses don't carry Set-Cookie headers."""
        return self

    def without_cookie(self, name: str = "", path: str = "/") -> SSEResponse:
        """No-op: SSE responses don't carry Set-Cookie headers."""
        return self

    # -- htmx no-ops (SSE streams bypass normal response headers) --

    def with_hx_redirect(self, url: str) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Redirect."""
        return self

    def with_hx_location(
        self,
        url: str = "",
        *,
        target: str | None = None,
        swap: str | None = None,
        source: str | None = None,
        event: str | None = None,
        select: str | None = None,
        values: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Location."""
        return self

    def with_hx_retarget(self, selector: str) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Retarget."""
        return self

    def with_hx_reswap(self, strategy: str) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Reswap."""
        return self

    def with_hx_reselect(self, selector: str = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Reselect."""
        return self

    def with_hx_trigger(self, event: str | dict[str, Any] = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Trigger."""
        return self

    def with_hx_trigger_after_settle(self, event: str | dict[str, Any] = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Trigger-After-Settle."""
        return self

    def with_hx_trigger_after_swap(self, event: str | dict[str, Any] = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Trigger-After-Swap."""
        return self

    def with_hx_push_url(self, url: str | bool = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Push-Url."""
        return self

    def with_hx_replace_url(self, url: str | bool = "") -> SSEResponse:
        """No-op: SSE streams cannot set HX-Replace-Url."""
        return self

    def with_hx_refresh(self) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Refresh."""
        return self

    def with_hx_stop_polling(self) -> SSEResponse:
        """No-op: SSE streams cannot stop polling."""
        return self

    def with_hx_triggers(self, **events: Any) -> SSEResponse:
        """No-op: SSE streams cannot set HX-Trigger."""
        return self

    def with_vary(self, *fields: str) -> SSEResponse:
        """No-op: SSE headers are fixed by the protocol handler."""
        return self
