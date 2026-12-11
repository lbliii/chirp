"""CSV Inspector desktop entry point."""

import os
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from multiprocessing import freeze_support

import webview
from chirp_desktop.session import serve_window
from inspector import create_app

from desktop import save_document


def main() -> None:
    # A windowed bundle has no console. Pounce still writes a startup banner.
    with ExitStack() as streams:
        if sys.stderr is None or sys.stdout is None:
            sink = streams.enter_context(open(os.devnull, "w", encoding="utf-8"))
            if sys.stderr is None:
                streams.enter_context(redirect_stderr(sink))
            if sys.stdout is None:
                streams.enter_context(redirect_stdout(sink))
        _open_window()


def _open_window() -> None:
    app = create_app(save_csv=lambda data: save_document(window, data))
    webview.settings["ALLOW_FILE_URLS"] = False
    smoke = "--smoke-test" in sys.argv
    result: dict[str, object] = {}
    with serve_window(app, max_request_size=app.config.max_request_body_size) as url:
        window = webview.create_window(
            "CSV Inspector",
            url,
            width=1120,
            height=760,
            min_size=(680, 480),
            text_select=True,
        )
        gui = "edgechromium" if sys.platform == "win32" else None
        if smoke:
            from smoke import run_smoke

            webview.start(run_smoke, (window, result), gui=gui, private_mode=True)
        else:
            webview.start(gui=gui, private_mode=True)
    if smoke:
        from smoke import report

        report(result)


if __name__ == "__main__":
    freeze_support()
    main()
