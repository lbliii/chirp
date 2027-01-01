"""Error handling pipeline for chirp requests.

Maps HTTPError exceptions and unexpected failures to appropriate
Response objects, using registered error handlers or sensible defaults.
"""

import inspect
import logging
from collections.abc import Callable
from typing import Any

from kida import Environment

from chirp.errors import HTTPError
from chirp.http.request import Request
from chirp.http.response import FileResponse, Response, SSEResponse, StreamingResponse
from chirp.server.negotiation import negotiate
from chirp.templating.fragment_target_registry import FragmentTargetRegistry
from chirp.templating.oob_registry import OOBRegistry

logger = logging.getLogger("chirp.server")


def _error_headers(exc: HTTPError, request: Request) -> tuple[tuple[str, str], ...]:
    """Return exception headers plus route-scoped QUERY discovery metadata."""
    headers = list(exc.headers)
    if not any(name.lower() == "accept-query" for name, _ in headers):
        from chirp.server.query_protocol import QUERY_ACCEPT_HEADER_CACHE_KEY

        accept_query = request._cache.get(QUERY_ACCEPT_HEADER_CACHE_KEY)
        if isinstance(accept_query, str):
            headers.append(("Accept-Query", accept_query))
    return tuple(headers)


def default_fragment_error(status: int, detail: str) -> str:
    """Minimal HTML snippet for fragment error responses."""
    return f'<div class="chirp-error" data-status="{status}">{detail}</div>'


def _with_htmx_error_headers(response: Response, request: Request) -> Response:
    """Add htmx error-handling headers when the request is an htmx request.

    Headers added:
    - ``HX-Retarget: #chirp-error`` — redirect error content to a dedicated container
    - ``HX-Reswap: innerHTML`` — replace (not append) the error content
    - ``HX-Trigger: chirpError`` — fire a client-side event for custom handling
    """
    if not request.is_htmx:
        return response
    return (
        response.with_header("HX-Retarget", "#chirp-error")
        .with_header("HX-Reswap", "innerHTML")
        .with_header("HX-Trigger", "chirpError")
    )


async def call_error_handler(
    handler: Callable[..., Any],
    request: Request,
    exc: Exception,
    kida_env: Environment | None,
    oob_registry: OOBRegistry | None = None,
    fragment_target_registry: FragmentTargetRegistry | None = None,
) -> Response | StreamingResponse | SSEResponse | FileResponse:
    """Invoke a user-registered error handler with introspected arguments.

    Error handlers may accept zero, one (request), or two (request, exc) args.
    Supports both sync and async error handlers.
    """
    sig = inspect.signature(handler)
    params = list(sig.parameters.values())

    if len(params) >= 2:
        result = handler(request, exc)
    elif len(params) == 1:
        result = handler(request)
    else:
        result = handler()

    if inspect.isawaitable(result):
        result = await result

    if isinstance(result, Response):
        return result
    return negotiate(
        result,
        kida_env=kida_env,
        oob_registry=oob_registry,
        fragment_target_registry=fragment_target_registry,
    )


async def handle_http_error(
    exc: HTTPError,
    request: Request,
    error_handlers: dict[int | type, Callable[..., Any]],
    kida_env: Environment | None,
    debug: bool,
    oob_registry: OOBRegistry | None = None,
    fragment_target_registry: FragmentTargetRegistry | None = None,
) -> Response | StreamingResponse | SSEResponse | FileResponse:
    """Map an HTTPError to a Response using registered error handlers."""
    logger.debug("%d %s %s — %s", exc.status, request.method, request.path, exc.detail)
    error_headers = _error_headers(exc, request)

    # Try exact exception type, then status code
    handler = error_handlers.get(type(exc)) or error_handlers.get(exc.status)
    if handler is not None:
        response = await call_error_handler(
            handler,
            request,
            exc,
            kida_env,
            oob_registry=oob_registry,
            fragment_target_registry=fragment_target_registry,
        )
        # Preserve the HTTP status from the exception unless the handler
        # explicitly returned a Response/StreamingResponse with its own status.
        # SSEResponse has no status attr; its with_status is a no-op.
        if (
            isinstance(response, (Response, StreamingResponse, FileResponse))
            and response.status == 200
        ):
            response = response.with_status(exc.status)
        for name, value in error_headers:
            response = response.with_header(name, value)
        return response

    # Default error response
    detail = exc.detail or f"Error {exc.status}"
    if debug and exc.detail:
        detail = f"{exc.status}: {exc.detail}"

    # Fragment-aware: return a snippet instead of a full page
    body = default_fragment_error(exc.status, detail) if request.is_htmx else detail

    resp = Response(body=body).with_status(exc.status)
    for name, value in error_headers:
        resp = resp.with_header(name, value)
    return _with_htmx_error_headers(resp, request)


async def handle_internal_error(
    exc: Exception,
    request: Request,
    error_handlers: dict[int | type, Callable[..., Any]],
    kida_env: Environment | None,
    debug: bool,
    oob_registry: OOBRegistry | None = None,
    fragment_target_registry: FragmentTargetRegistry | None = None,
) -> Response | StreamingResponse | SSEResponse | FileResponse:
    """Handle unexpected exceptions as 500 errors."""
    from chirp.server.terminal_errors import log_error

    log_error(exc, request)

    handler = error_handlers.get(500) or error_handlers.get(type(exc))
    if handler is not None:
        return await call_error_handler(
            handler,
            request,
            exc,
            kida_env,
            oob_registry=oob_registry,
            fragment_target_registry=fragment_target_registry,
        )

    if debug:
        from chirp.server.debug_page import render_debug_page

        body = render_debug_page(exc, request, is_htmx=request.is_htmx)
        return _with_htmx_error_headers(Response(body=body, status=500), request)

    if request.is_htmx:
        resp = Response(body=default_fragment_error(500, "Internal Server Error"), status=500)
        return _with_htmx_error_headers(resp, request)

    return Response(body="Internal Server Error", status=500)
