"""Keep the macOS GUI on the main thread and Chirp on its own worker."""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Any
from urllib.parse import urlsplit

from chirp import App

from .offline import enable_bundled_assets
from .session import serve_window


def _validate_window_url(url: str) -> None:
    """Accept only syntactically valid HTTP(S) URLs hosted on loopback."""
    if not isinstance(url, str) or not url or url != url.strip():
        raise ValueError("The window URL must be an HTTP(S) loopback URL.")
    if any(ord(char) <= 32 or ord(char) == 127 or char == "\\" for char in url):
        raise ValueError("The window URL must be an HTTP(S) loopback URL.")
    try:
        parts = urlsplit(url)
        _ = parts.port  # Validate an explicit port, including its numeric range.
    except ValueError as exc:
        raise ValueError("The window URL must be a valid HTTP(S) loopback URL.") from exc

    host = parts.hostname
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not parts.netloc
        or host is None
        or parts.username is not None
        or parts.password is not None
        or parts.netloc.endswith(":")
    ):
        raise ValueError("The window URL must be an HTTP(S) loopback URL without credentials.")
    try:
        is_loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host.lower() == "localhost"
    if not is_loopback:
        raise ValueError("The window URL host must be localhost or a loopback IP address.")


def open_window(
    url: str,
    *,
    title: str,
    on_ready: Callable[[Any], Any] | None = None,
    window_context: AbstractContextManager[Any] | None = None,
) -> Any:
    """Open a pywebview window for an existing HTTP(S) loopback service.

    The caller owns the service lifecycle and is responsible for authenticating
    the launch URL. ``window_context``, when supplied, wraps GUI creation and
    startup so an embedding application can apply its own native policy.
    """
    _validate_window_url(url)
    try:
        import webview
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Install pywebview==6.2.1 to open a desktop window. "
            "Linux CI covers the private server and the build plan; the window needs macOS."
        ) from exc

    webview.settings["ALLOW_FILE_URLS"] = False
    result = None
    error: Exception | None = None
    context = window_context if window_context is not None else nullcontext()
    with context:
        window = webview.create_window(
            title,
            url,
            width=1120,
            height=760,
            min_size=(680, 480),
            text_select=True,
        )
        if on_ready is None:
            webview.start(private_mode=True)
            return None

        def exercise() -> None:
            nonlocal result, error
            try:
                if window.events.loaded.wait(30):
                    result = on_ready(window)
                else:
                    error = TimeoutError("The desktop window did not finish loading.")
            except Exception as exc:  # close the window before reporting callback failures
                error = exc
            finally:
                window.destroy()

        webview.start(exercise, private_mode=True)
    if error is not None:
        raise error
    return result


def run_app(
    app: App,
    *,
    title: str,
    on_ready: Callable[[Any], Any] | None = None,
) -> Any:
    """Open one window on the app. ``on_ready`` runs inside the GUI session.

    The callback is how a packaged smoke test drives the page. It receives the
    pywebview window. The server is already shut down by the time this returns
    if the callback raises, so the traceback is the page failure rather than a
    leftover port.
    """
    try:
        import webview  # noqa: F401  # fail before assets or service startup
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Install pywebview==6.2.1 to open a desktop window. "
            "Linux CI covers the private server and the build plan; the window needs macOS."
        ) from exc

    enable_bundled_assets(app)
    with serve_window(app, max_request_size=app.config.max_request_body_size) as url:
        return open_window(url, title=title, on_ready=on_ready)
