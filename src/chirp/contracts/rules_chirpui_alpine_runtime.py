"""chirp-ui Alpine runtime probe — rendered HTML must wire chirpui-alpine.js (#191).

When an app calls ``use_chirp_ui(app)`` and renders interactive chirp-ui macros
(theme toggle, dialogs, dropdowns, …) but the ``chirpui-alpine.js`` registration
script is missing from the served HTML, every component is silently inert. The
pure helper ``chirp_ui.alpine.check_alpine_runtime`` detects that mismatch; this
rule probes a representative full-page GET route through the live middleware
stack (so injection is included) and surfaces problems at ``app.check()`` /
freeze-time debug checks.

Severity mirrors the #191 contract: **ERROR** when ``app.config.debug`` is
True (dev/freeze path fails loud), **WARNING** otherwise. Skipped when chirp-ui
is inactive or no app template uses a chirp-ui Alpine factory.
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import TYPE_CHECKING, Any

from chirp.contracts.types import ContractIssue, Severity
from chirp.errors import MethodNotAllowed, NotFound

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.app.state import ContractCheckSnapshot

_LOG = logging.getLogger("chirp.contracts")


def _probe_get_paths(snapshot: ContractCheckSnapshot) -> tuple[str, ...]:
    router = snapshot.router
    if router is None:
        return ()
    paths: list[str] = []
    for route in router.routes:
        methods = route.methods or ["GET"]
        if "GET" not in methods:
            continue
        path = route.path
        if "{" in path:
            continue
        paths.append(path)
    return tuple(sorted(paths, key=lambda p: (p != "/", p)))


def _run_probe(coro):
    """Run an async probe from sync contract checks (pytest may have a loop)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(copy_context().run, asyncio.run, coro).result()


def _probe_failure(path: str, severity: Severity, reason: str) -> list[ContractIssue]:
    return [
        ContractIssue(
            severity=severity,
            category="chirpui_alpine_runtime",
            message=(
                f"Alpine runtime probe failed because {reason}. "
                "Set alpine_probe_path to a local GET route that returns HTTP 200 HTML "
                "during startup and app.check()."
            ),
            route=path,
        )
    ]


def check_chirpui_alpine_runtime(
    app: App,
    snapshot: ContractCheckSnapshot,
    config: Any,
) -> list[ContractIssue]:
    """Probe rendered HTML for missing chirp-ui Alpine runtime wiring."""
    from chirp.app.diagnostics import probe_page

    selected_path: str | None = snapshot.extras.get("chirpui_alpine_probe_path")
    if selected_path is None and not snapshot.extras.get("chirpui_components"):
        return []

    try:
        import chirp_ui
    except ImportError:
        check_alpine_runtime = None
    else:
        check_alpine_runtime = getattr(chirp_ui, "check_alpine_runtime", None)

    severity = Severity.ERROR if bool(getattr(config, "debug", False)) else Severity.WARNING
    if check_alpine_runtime is None:
        if selected_path is not None:
            return _probe_failure(
                selected_path, severity, "the chirp-ui runtime checker is unavailable"
            )
        return []

    if selected_path is not None:
        router = snapshot.router
        if router is None:
            return _probe_failure(selected_path, severity, "the app has no compiled router")
        try:
            router.match("GET", selected_path)
        except NotFound:
            return _probe_failure(selected_path, severity, "no GET route matches the path")
        except MethodNotAllowed:
            return _probe_failure(selected_path, severity, "the route does not accept GET")

    paths = (selected_path,) if selected_path is not None else _probe_get_paths(snapshot)
    for path in paths:
        try:
            response = _run_probe(probe_page(app, path))
            html = response.text
        except Exception:
            _LOG.debug("chirp-ui Alpine runtime probe failed for %s", path, exc_info=True)
            if selected_path is not None:
                return _probe_failure(path, severity, "the GET probe raised an exception")
            continue
        if response.status != 200:
            if selected_path is not None:
                return _probe_failure(path, severity, f"the GET returned HTTP {response.status}")
            continue
        if selected_path is not None:
            media_type = response.content_type.partition(";")[0].strip().lower()
            if media_type != "text/html":
                return _probe_failure(path, severity, "the GET did not return text/html")
        probe_result = check_alpine_runtime(html)
        if probe_result.factories_used:
            break
    else:
        return []

    if probe_result.ok and not probe_result.problems:
        return []

    details_parts: list[str] = []
    if probe_result.factories_used:
        details_parts.append("factories: " + ", ".join(sorted(probe_result.factories_used)))
    if probe_result.problems:
        details_parts.extend(probe_result.problems)

    message = (
        "Rendered page uses chirp-ui Alpine factories but the runtime is not "
        "fully wired in the served HTML"
    )
    if not probe_result.ok:
        missing = ", ".join(sorted(probe_result.missing))
        message += f" (missing registration script for: {missing})"
    elif probe_result.problems:
        message += f" ({probe_result.problems[0]})"

    return [
        ContractIssue(
            severity=severity,
            category="chirpui_alpine_runtime",
            message=message,
            route=path,
            details="; ".join(details_parts) if details_parts else None,
        )
    ]
