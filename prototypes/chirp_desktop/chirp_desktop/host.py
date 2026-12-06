"""Keep the macOS GUI on the main thread and Chirp on its own worker."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from chirp import App

from .assets import prepare_assets
from .session import serve_window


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
        import webview
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Install pywebview==6.2.1 to open a desktop window. "
            "Linux CI covers the private server and the build plan; the window needs macOS."
        ) from exc

    prepare_assets(app)
    webview.settings["ALLOW_FILE_URLS"] = False
    with serve_window(app, max_request_size=app.config.max_request_body_size) as url:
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

        result = None
        error: Exception | None = None

        def exercise() -> None:
            nonlocal result, error
            try:
                if window.events.loaded.wait(30):
                    result = on_ready(window)
                else:
                    error = TimeoutError("The desktop window did not finish loading.")
            except (
                Exception
            ) as exc:  # the window must close before the GUI thread reports the failure
                error = exc
            finally:
                window.destroy()

        webview.start(exercise, private_mode=True)
    if error is not None:
        raise error
    return result
