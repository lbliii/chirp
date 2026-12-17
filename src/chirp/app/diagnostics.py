"""Diagnostics and contract checking for App."""

import threading
import time
from asyncio import Task, current_task
from collections.abc import Coroutine
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from chirp._internal.asgi import Receive, Scope, Send
from chirp.config import AppConfig
from chirp.server.terminal_checks import format_check_result

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.app.state import RuntimeAppState
    from chirp.contracts.types import CheckResult
    from chirp.http.response import Response
    from chirp.routing.route import Route
    from chirp.templating.fragment_target_registry import FragmentTargetRegistry


# Probe handlers and hooks may inspect compiled routes. Entering the ASGI stack
# also requires the designated single-use scope on the task which dispatched it.
_validation_probe: ContextVar[App | None] = ContextVar("chirp_validation_probe", default=None)


@dataclass(slots=True)
class _ProbeScope:
    runtime: RuntimeAppState
    target: tuple[object, ...]
    owner: Task[Any] | None
    key: object


_probe_scope: ContextVar[_ProbeScope | None] = ContextVar("chirp_probe_scope", default=None)


def _probe_target(scope: Scope) -> tuple[object, ...]:
    return tuple(
        scope.get(name)
        for name in ("type", "method", "path", "raw_path", "query_string", "worker_id")
    )


async def dispatch_probe_scope(app: App, scope: Scope, receive: Receive, send: Send) -> None:
    marker = _ProbeScope(app._runtime_state, _probe_target(scope), current_task(), object())
    scope["chirp.validation_scope"] = marker.key
    with _probe_scope.set(marker):
        try:
            await app(scope, receive, send)
        finally:
            marker.owner = None


def consume_probe_scope(runtime: RuntimeAppState, scope: Scope) -> bool:
    marker = _probe_scope.get()
    if (
        marker is not None
        and marker.runtime is runtime
        and marker.key is scope.get("chirp.validation_scope")
        and marker.target == _probe_target(scope)
        and marker.owner is not None
        and marker.owner is current_task()
    ):
        marker.owner = None
        del scope["chirp.validation_scope"]
        return True
    return False


def probe_page(app: App, path: str) -> Coroutine[Any, Any, Response]:
    """Authorize one GET on the checking thread before it switches event loops."""
    validating = (
        app._runtime_state.contracts_ready
        and app._freeze_owner is threading.current_thread()
        and _validation_probe.get() is not app
    )
    if not validating:
        app.freeze()
    return _fetch_probe_page(app, path, validating=validating)


async def _fetch_probe_page(app: App, path: str, *, validating: bool) -> Response:
    from chirp.app.lifecycle import single_worker_lifespan
    from chirp.context import _app_runtime
    from chirp.security.audit import _isolated_security_event_sink
    from chirp.testing import TestClient

    client = TestClient(app)
    if not validating and app._mutable_state.ready:
        return await client.get(path)
    with _isolated_security_event_sink():
        try:
            if validating:
                with _validation_probe.set(app), _app_runtime.set(app._runtime_state):
                    async with single_worker_lifespan(app, validation_probe=True):
                        response = await client._request(
                            partial(dispatch_probe_scope, app), "GET", path
                        )
            else:
                async with client:
                    response = await client.get(path)
        finally:
            # A cold probe owns its lifespan. Leave the frozen app able to
            # emit in memory and to start a new Redis connection when served.
            registry = app._mutable_state.signal_registry
            if registry is not None:
                registry.prepare_backplane()
    return response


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
    app: App, *, deploy: bool = False, profile: str | None = None
) -> tuple[CheckResult, FragmentTargetRegistry | None]:
    """Collect one timed check and the fragment targets shown by terminal diagnostics."""
    from chirp.contracts.checker import check_with_fragment_targets

    started = time.perf_counter()
    result, targets = check_with_fragment_targets(app, deploy=deploy, profile=profile)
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
        result = result.for_app()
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
        profile: str | None = None,
        include_all_owners: bool = False,
    ) -> None:
        result, targets = collect_check_diagnostics(app, deploy=deploy, profile=profile)
        if not include_all_owners:
            result = result.for_app()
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
