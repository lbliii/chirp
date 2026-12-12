"""Serve one Chirp app on loopback without opening a window.

The frozen executable's ``--service`` branch calls :func:`serve_headless`.
The launch URL is a one-time ticket, same as a window. The process writes
that URL to ``CHIRP_DESKTOP_READY`` and to stdout, then waits for SIGTERM.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from chirp import App
from chirp.packaging import IDENTITY

from .lifecycle import CloseState, ShutdownPath, install_shutdown_signals
from .offline import enable_bundled_assets
from .session import serve_window


def serve_headless(app: App, *, started: float | None = None) -> None:
    """Listen on 127.0.0.1 and stop when the process receives SIGTERM or SIGINT.

    ``started`` is a ``time.perf_counter`` value from the executable's first
    lines, before the app import. The ready message reports ``import_s`` and
    ``listen_s`` as seconds since that mark. Call this on the main thread.
    """
    origin = time.perf_counter() if started is None else started
    import_s = time.perf_counter() - origin
    enable_bundled_assets(app)
    stop = threading.Event()
    state = CloseState()
    path = ShutdownPath(state, None, None, lambda: None)

    def on_signal(reason: str) -> None:
        path.on_signal(reason)
        stop.set()

    restore_signals = install_shutdown_signals(on_signal)
    try:
        with serve_window(
            app,
            max_request_size=app.config.max_request_body_size,
            close_state=state,
        ) as url:
            listen_s = time.perf_counter() - origin
            gil = _gil_enabled()
            frozen = getattr(sys, "frozen", False) is True
            _publish_ready(
                {
                    "event": "ready",
                    "url": url,
                    "pid": os.getpid(),
                    "frozen": frozen,
                    "gil_enabled": gil,
                    "import_s": round(import_s, 6),
                    "listen_s": round(listen_s, 6),
                }
            )
            _write_stderr(
                f"{IDENTITY.command} service ready pid={os.getpid()} "
                f"frozen={frozen} gil_enabled={gil}\n"
            )
            stop.wait()
    finally:
        restore_signals()


def _gil_enabled() -> bool | None:
    checker: Any = getattr(sys, "_is_gil_enabled", None)
    if not callable(checker):
        return None
    return bool(checker())


def _publish_ready(payload: dict[str, object]) -> None:
    line = json.dumps(payload) + "\n"
    path = os.environ.get("CHIRP_DESKTOP_READY")
    if path:
        target = Path(path)
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(line, encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(target)
    stream = sys.stdout
    if stream is None:
        return
    stream.write(line)
    stream.flush()


def _write_stderr(text: str) -> None:
    stream = sys.stderr
    if stream is None:
        return
    stream.write(text)
    stream.flush()
