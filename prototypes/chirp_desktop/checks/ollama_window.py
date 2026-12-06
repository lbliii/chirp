"""Drive the Ollama example inside a bundled macOS window.

Build with ``chirp-desktop build --smoke prototypes/chirp_desktop/checks/ollama_window.py``
and launch the ``.app`` with ``--smoke-test``. This file is not collected by pytest.
``CHIRP_DESKTOP_CHECK`` selects the case:

- ``unavailable`` — Ollama is not running; the page must say how to start it
- ``empty`` — Ollama is up and has no models; the page must name ``ollama pull``
- ``live`` (default) — pick ``CHIRP_DESKTOP_CHECK_MODEL`` when set, ask for 41*19,
  and wait for the calculate tool to stream 779
"""

from __future__ import annotations

import json
import os
import sys
import sysconfig
import time
from typing import Any


def verify(window: Any) -> dict[str, Any]:
    def wait_until(expression: str, timeout: float = 15) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if window.run_js(expression):
                return
            time.sleep(0.1)
        visible = window.run_js("document.body.innerText.slice(-1200)")
        raise RuntimeError(f"Timed out waiting for {expression}. Window text: {visible}")

    wait_until("window.htmx?.version === '4.0.2'")
    roles = window.run_js(
        """JSON.stringify([...document.scripts]
      .filter(s => s.dataset.chirpHtmxVersion)
      .map(s => [s.dataset.chirpHtmxRole || s.dataset.chirpHtmxExtension,
                 new URL(s.src).origin === location.origin]))"""
    )
    if json.loads(roles) != [["core", True], ["compat", True], ["sse", True]]:
        raise RuntimeError(f"Unexpected htmx bundle in the window: {roles}")

    report: dict[str, Any] = {
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": sys.version.split()[0],
        "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "local_htmx": window.run_js("htmx.version"),
    }
    case = os.environ.get("CHIRP_DESKTOP_CHECK", "live")
    if case in {"unavailable", "empty"}:
        wait_until(
            "!!document.querySelector('.provider-status a') "
            "&& document.querySelector('button[type=submit]').disabled"
        )
        message = window.run_js("document.querySelector('.provider-status').innerText")
        needle = "ollama pull" if case == "empty" else "ollama serve"
        if needle not in message:
            raise RuntimeError(f"Missing provider recovery instruction: {message}")
        report.update(provider=case, message=message)
    elif case == "live":
        wait_until("!!document.querySelector('#model-selector')")
        wanted = os.environ.get("CHIRP_DESKTOP_CHECK_MODEL")
        if wanted:
            window.run_js("document.querySelector('#model-selector').value = " + json.dumps(wanted))
            if window.run_js("document.querySelector('#model-selector').value") != wanted:
                raise RuntimeError(f"The requested local model {wanted} is not installed.")
            window.run_js(
                "document.querySelector('#model-selector')"
                ".dispatchEvent(new Event('change', {bubbles:true}))"
            )
            wait_until("document.querySelector('#model-confirm').innerText.includes('\\u2713')")
        report["model"] = window.run_js("document.querySelector('#model-selector').value")
        window.run_js(
            "document.querySelector('input[name=message]').value = "
            "'Call the calculate tool to multiply 41 by 19. Reply with just the result from the tool.';"
            "document.querySelector('button[type=submit]').click();"
        )
        wait_until(
            "!!document.querySelector('.msg-user') && !!document.querySelector('.msg-streaming')"
        )
        wait_until(
            "document.querySelector('.msg-streaming').innerText.includes('779') "
            "&& !document.querySelector('.msg-streaming .cursor')",
            200,
        )
        wait_until("document.querySelector('#activity-rows')?.innerText.includes('calculate')")
        report["streamed_reply"] = window.run_js(
            "document.querySelector('.msg-streaming').innerText.trim()"
        )
        report["tool"] = window.run_js(
            "document.querySelector('#activity-rows .tool-name').innerText"
        )
        window.run_js("document.querySelector('.clear-btn').click()")
        wait_until(
            "!!document.querySelector('.msg-cleared') && !document.querySelector('.msg-user')"
        )
    else:
        raise ValueError(f"Unknown smoke case {case}.")
    report["gil_enabled_after_interaction"] = sys._is_gil_enabled()
    return report
