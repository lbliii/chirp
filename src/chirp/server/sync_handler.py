"""Fused sync handler — bypasses ASGI for simple request-response paths."""

import json
import logging
from typing import Any

from pounce.sync_protocol import RawRequest, RawResponse

from chirp._internal.invoke_plan import InvokePlan
from chirp.errors import HTTPError, MethodNotAllowed, NotFound
from chirp.http.sync_request import SyncRequest
from chirp.routing.router import Router

_HTML_CONTENT_TYPE = ((b"content-type", b"text/html; charset=utf-8"),)


def handle_sync(
    raw: RawRequest,
    router: Router,
    middleware: tuple[Any, ...],
    providers: dict[type, Any] | None,
) -> RawResponse | None:
    """Handle a sync request via the fused path.

    Returns RawResponse for sync handling, or None to fall through to ASGI.
    Requires no middleware (middleware bypasses sync path).

    Once a handler has been invoked, this function never returns None:
    Pounce would otherwise fall through to ASGI and run the handler again.
    """

    # Middleware must be empty for sync path — we bypass it
    if middleware:
        return None

    try:
        method = raw.method.decode("ascii")
        path = raw.path.split(b"?", 1)[0].decode("ascii")
    except UnicodeDecodeError:
        return None
    if method == "QUERY":
        return None

    try:
        match = router.match(method, path)
    except NotFound:
        return None
    except MethodNotAllowed:
        return None

    plan = getattr(match.route, "invoke_plan", None)
    if plan is None or not getattr(plan, "sync_eligible", False):
        return None

    # Build SyncRequest only if handler needs it
    needs_request = any(p.source == "request" for p in plan.params)
    request: SyncRequest | None = None
    if needs_request:
        request = SyncRequest(method=method, path=path, _raw=raw, path_params=match.path_params)

    kwargs = _build_sync_kwargs(plan, request, match.path_params, providers)

    try:
        result = match.route.handler(**kwargs)
    except HTTPError as exc:
        detail = exc.detail or f"Error {exc.status}"
        headers = list(_HTML_CONTENT_TYPE)
        headers.extend(
            (name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in exc.headers
        )
        return RawResponse(exc.status, tuple(headers), detail.encode())
    except Exception:
        logging.getLogger("chirp.server").exception(
            "Sync handler %s raised an exception",
            path,
        )
        # Never return None after executing the handler: falling through to
        # ASGI would re-execute the handler (and any side effects) a second time.
        return RawResponse(500, _HTML_CONTENT_TYPE, b"Internal Server Error")

    # Fast negotiate for common types — use pre-encoded content-type when available
    content_type = getattr(plan, "response_content_type_bytes", None)
    match result:
        case dict() | list():
            body = json.dumps(result, default=str, separators=(",", ":")).encode()
            ct = content_type if content_type else b"application/json"
            return RawResponse(200, ((b"content-type", ct),), body)
        case str():
            body = result.encode()
            ct = content_type if content_type else b"text/html; charset=utf-8"
            return RawResponse(200, ((b"content-type", ct),), body)
        case bytes():
            ct = content_type if content_type else b"application/octet-stream"
            return RawResponse(200, ((b"content-type", ct),), result)
        case _:
            # Eligibility is decided before invocation, but a mismatched runtime
            # return must still not fall through and re-run the handler.
            return RawResponse(500, _HTML_CONTENT_TYPE, b"Internal Server Error")


def _build_sync_kwargs(
    plan: InvokePlan,
    request: SyncRequest | None,
    path_params: dict[str, str],
    providers: dict[type, Any] | None,
) -> dict[str, Any]:
    """Build kwargs for sync handler from InvokePlan."""
    kwargs: dict[str, Any] = {}
    for spec in plan.params:
        if spec.source == "request" and request is not None:
            kwargs[spec.name] = request
        elif spec.source == "path" and spec.name in path_params:
            value = path_params[spec.name]
            if spec.annotation is not None:
                try:
                    kwargs[spec.name] = spec.annotation(value)
                except ValueError, TypeError:
                    kwargs[spec.name] = value
            else:
                kwargs[spec.name] = value
        elif spec.source == "provider" and spec.annotation and providers:
            provider = providers.get(spec.annotation)
            if provider is not None:
                kwargs[spec.name] = provider()
    return kwargs
