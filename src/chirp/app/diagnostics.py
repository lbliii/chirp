"""Diagnostics and contract checking for App."""

import threading
import time
from collections.abc import Coroutine
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from chirp.config import AppConfig
from chirp.server.terminal_checks import format_check_result

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.contracts.types import CheckResult
    from chirp.routing.route import Route
    from chirp.templating.fragment_target_registry import FragmentTargetRegistry


# Probe handlers and hooks may inspect compiled routes. Inherited contexts never
# authorize startup or request dispatch; the rule calls the compiled handler directly.
_validation_probe: ContextVar[App | None] = ContextVar("chirp_validation_probe", default=None)


def probe_page(app: App, path: str) -> Coroutine[Any, Any, tuple[int, str]]:
    """Authorize one GET on the checking thread before it switches event loops."""
    validating = (
        app._runtime_state.contracts_ready
        and app._freeze_owner is threading.current_thread()
        and _validation_probe.get() is not app
    )
    if not validating:
        app.freeze()
    return _fetch_probe_page(app, path, validating=validating)


async def _fetch_probe_page(app: App, path: str, *, validating: bool) -> tuple[int, str]:
    from chirp.app.lifecycle import single_worker_lifespan
    from chirp.context import _app_runtime
    from chirp.testing import TestClient

    client = TestClient(app)
    if validating:
        with _validation_probe.set(app), _app_runtime.set(app._runtime_state):
            async with single_worker_lifespan(app, validation_probe=True):
                response = await client._request(app._runtime.handle_http, "GET", path)
    elif app._mutable_state.ready:
        response = await client.get(path)
    else:
        async with client:
            response = await client.get(path)
    return response.status, response.text


def route_table(app: App, *, discover: bool = False) -> tuple[Route, ...] | None:
    """Read the published routes, or discover registrations for a cold CLI listing.

    A passive reader such as autodoc waits for complete runtime publication.
    Discovery runs pending registration hooks under the same lock as startup.
    The inspection router stays local and never handles requests.
    """
    runtime = app._runtime_state
    if not runtime.frozen:
        if not discover:
            return None
        with app._freeze_lock:
            if app._freeze_owner is None and not runtime.contracts_ready:
                app._assert_not_consumed()
                return app._compiler.preview_router(app).route_table
        app._ensure_compiled_for_inspection()
    return runtime.router.route_table if runtime.router is not None else None


def collect_check_diagnostics(
    app: App, *, deploy: bool = False
) -> tuple[CheckResult, FragmentTargetRegistry | None]:
    """Collect one timed check and the fragment targets shown by terminal diagnostics."""
    from chirp.contracts.checker import check_with_fragment_targets

    started = time.perf_counter()
    result, targets = check_with_fragment_targets(app, deploy=deploy)
    result.elapsed_ms = (time.perf_counter() - started) * 1000
    return result, targets


def format_check_diagnostics(
    app: App,
    result: CheckResult,
    targets: FragmentTargetRegistry | None,
    *,
    verbose_registry: bool,
    show_coverage: bool = False,
) -> str:
    """Render the registry used for validation, or the setup targets on an early failure."""
    # Setup can fail before a snapshot exists. Preserve the diagnostic listing
    # of targets the application successfully registered before that failure.
    if targets is None:
        targets = app._mutable_state.fragment_target_registry
    return format_check_result(
        result,
        fragment_target_registry=targets,
        verbose_registry=verbose_registry,
        show_coverage=show_coverage,
    )


class ContractCheckRunner:
    """Runs contract checks and formats terminal output."""

    __slots__ = ("_config",)

    def __init__(self, config: AppConfig) -> None:
        self._config = config

    def run_debug_checks(self, app: App) -> None:
        import sys

        result, targets = collect_check_diagnostics(app)
        sys.stderr.write(
            format_check_diagnostics(
                app,
                result,
                targets,
                verbose_registry=self._config.debug,
            )
        )
        if not result.ok:
            sys.exit(1)

    def check(
        self,
        app: App,
        *,
        warnings_as_errors: bool = False,
        coverage: bool = False,
        deploy: bool = False,
    ) -> None:
        result, targets = collect_check_diagnostics(app, deploy=deploy)
        print(
            format_check_diagnostics(
                app,
                result,
                targets,
                verbose_registry=self._config.debug,
                show_coverage=coverage,
            )
        )
        has_warnings = len(result.warnings) > 0
        if not result.ok or (warnings_as_errors and has_warnings):
            raise SystemExit(1)
