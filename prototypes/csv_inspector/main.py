"""CSV Inspector desktop entry point."""

import os
import sys
import threading
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from multiprocessing import freeze_support
from typing import Any

import webview
from chirp_desktop.instance import InstanceGuard, application_support_dir
from chirp_desktop.lifecycle import (
    CloseState,
    Desktop,
    ShutdownPath,
    bind_closing,
    install_shutdown_signals,
)
from chirp_desktop.session import serve_window
from inspector import BUNDLE_ID, Editor, allow_close, create_app

from desktop import save_document


def main() -> None:
    # A windowed bundle has no console. Keep startup logs off a missing stream.
    with ExitStack() as streams:
        if sys.stderr is None or sys.stdout is None:
            sink = streams.enter_context(open(os.devnull, "w", encoding="utf-8"))
            if sys.stderr is None:
                streams.enter_context(redirect_stderr(sink))
            if sys.stdout is None:
                streams.enter_context(redirect_stdout(sink))
        _open_window()


def _open_window() -> None:
    editor = Editor()
    windows: list[Any] = []
    window_lock = threading.Lock()

    def current_window() -> Any:
        with window_lock:
            return windows[-1] if windows else None

    def focus() -> None:
        window = current_window()
        show = getattr(window, "show", None)
        if callable(show):
            show()
        restore = getattr(window, "restore", None)
        if callable(restore):
            restore()

    desktop = Desktop()

    @desktop.on_close_requested
    def keep_unexported(_request: object) -> bool:
        return allow_close(editor)

    state = CloseState()
    path = ShutdownPath(state, desktop, None, current_window)
    guard = InstanceGuard(application_support_dir(BUNDLE_ID), on_focus=focus)
    if not guard.acquire():
        sys.stderr.write("CSV Inspector is already open.\n")
        return
    try:
        app = create_app(save_csv=lambda data: save_document(current_window(), data), editor=editor)
        webview.settings["ALLOW_FILE_URLS"] = False
        smoke = "--smoke-test" in sys.argv
        result: dict[str, object] = {}
        restore_signals = install_shutdown_signals(path.on_signal)
        try:
            with serve_window(
                app,
                max_request_size=app.config.max_request_body_size,
                close_state=state,
            ) as url:
                window = webview.create_window(
                    "CSV Inspector",
                    url,
                    width=1120,
                    height=760,
                    min_size=(680, 480),
                    text_select=True,
                )
                with window_lock:
                    windows.append(window)
                # The packaged smoke destroys the window after an edit. Skip the
                # veto there so that destroy can finish. A normal launch keeps it.
                if not smoke:
                    bind_closing(window, path.on_gui_close)
                gui = "edgechromium" if sys.platform == "win32" else None
                if smoke:
                    from smoke import run_smoke

                    webview.start(run_smoke, (window, result), gui=gui, private_mode=True)
                else:
                    webview.start(gui=gui, private_mode=True)
        finally:
            restore_signals()
        if smoke:
            from smoke import report

            report(result)
    finally:
        guard.release()


if __name__ == "__main__":
    freeze_support()
    main()
