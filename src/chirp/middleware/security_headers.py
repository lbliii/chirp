"""Security headers middleware — X-Frame-Options, X-Content-Type-Options, Referrer-Policy.

Adds common security headers to HTML responses per HTML Living Standard
recommendations (clickjacking, MIME sniffing, referrer leakage).

Headers are applied only to text/html responses. Skipped for JSON, SSE,
static files, and other non-HTML content types.
"""

from dataclasses import dataclass

from chirp.http.request import Request
from chirp.http.response import FileResponse, Response, SSEResponse, StreamingResponse
from chirp.middleware.protocol import AnyResponse, Next


def content_security_policy(*, include_script_cdns: bool = True, unsafe_eval: bool = False) -> str:
    """Build the framework Content-Security-Policy value.

    ``include_script_cdns`` adds the jsDelivr and unpkg script origins used when
    ``managed_assets`` is ``cdn``. Bundle mode passes False. ``unsafe_eval``
    adds ``'unsafe-eval'`` for the standard Alpine build.
    """
    script = "script-src 'self'"
    if unsafe_eval:
        script += " 'unsafe-eval'"
    if include_script_cdns:
        script += " https://unpkg.com https://cdn.jsdelivr.net"
    return (
        "default-src 'self'; "
        "img-src 'self' data:; "
        f"{script}; "
        "base-uri 'self'; frame-ancestors 'none'; object-src 'none'"
    )


@dataclass(frozen=True, slots=True)
class SecurityHeadersConfig:
    """Configuration for security headers.

    All values are applied as-is. Use standard header values.
    """

    x_frame_options: str = "DENY"
    x_content_type_options: str = "nosniff"
    referrer_policy: str = "strict-origin-when-cross-origin"
    content_security_policy: str | None = content_security_policy()
    strict_transport_security: str | None = None


def _is_html_response(response: AnyResponse) -> bool:
    """True if response is HTML and should receive security headers."""
    if isinstance(response, SSEResponse):
        return False
    # FileResponse auto-detects its content type from the path; use the
    # resolved value so a static .html served with content_type=None still
    # counts as HTML (StaticFiles sets it explicitly, but other callers may not).
    if isinstance(response, FileResponse):
        ct = response.resolved_content_type
    else:
        ct = getattr(response, "content_type", "") or ""
    return ct.startswith("text/html")


def _add_headers(
    response: Response | StreamingResponse | FileResponse, config: SecurityHeadersConfig
) -> AnyResponse:
    """Add security headers to a Response, StreamingResponse, or FileResponse."""
    secured = (
        response.with_header("X-Frame-Options", config.x_frame_options)
        .with_header("X-Content-Type-Options", config.x_content_type_options)
        .with_header("Referrer-Policy", config.referrer_policy)
    )
    if config.content_security_policy:
        secured = secured.with_header("Content-Security-Policy", config.content_security_policy)
    if config.strict_transport_security:
        secured = secured.with_header("Strict-Transport-Security", config.strict_transport_security)
    return secured


class SecurityHeadersMiddleware:
    """Add security headers to HTML responses.

    Per HTML spec recommendations:
    - X-Frame-Options — prevents clickjacking
    - X-Content-Type-Options — prevents MIME sniffing
    - Referrer-Policy — controls referrer leakage

    Usage::

        from chirp.middleware import SecurityHeadersMiddleware

        app.add_middleware(SecurityHeadersMiddleware())

    Or with custom config::

        from chirp.middleware.security_headers import (
            SecurityHeadersConfig,
            SecurityHeadersMiddleware,
        )

        app.add_middleware(SecurityHeadersMiddleware(SecurityHeadersConfig(
            x_frame_options="SAMEORIGIN",
        )))
    """

    __slots__ = ("config",)

    def __init__(self, config: SecurityHeadersConfig | None = None) -> None:
        self.config = config or SecurityHeadersConfig()

    async def __call__(self, request: Request, next: Next) -> AnyResponse:
        response = await next(request)
        if not _is_html_response(response):
            return response
        # FileResponse included so static HTML files (root-prefix static
        # sites, custom 404.html) keep their clickjacking/MIME/CSP headers —
        # it exposes with_header()/content_type and composes like Response.
        if isinstance(response, (Response, StreamingResponse, FileResponse)):
            return _add_headers(response, self.config)
        return response
