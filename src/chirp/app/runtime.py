"""ASGI runtime dispatch for App."""

import asyncio
import threading
from collections.abc import Callable

from chirp._internal.asgi import Receive, Scope, Send
from chirp.config import AppConfig
from chirp.server.handler import create_request_handler, handle_request

from .diagnostics import consume_probe_scope
from .lifecycle import LifecycleCoordinator
from .state import MutableAppState, RuntimeAppState


class _WorkerDrains(threading.local):
    """Each Pounce worker runs its hooks and requests on the same loop."""

    def __init__(self) -> None:
        self.signals: dict[tuple[int, int], asyncio.Future[str]] = {}

    @staticmethod
    def key(worker: Scope) -> tuple[int, int]:
        return worker.get("worker_id", 0), worker.get("generation", 0)

    def __call__(self, scope: Scope) -> asyncio.Future[str] | None:
        worker = scope.get("extensions", {}).get("pounce.worker")
        if not worker or "worker_id" not in worker:
            return None
        return self.signals.get(self.key(worker))


class ASGIRuntime:
    """Dispatches ASGI scopes to lifecycle or request handling."""

    __slots__ = (
        "_compiled_handler",
        "_config",
        "_drains",
        "_ensure_frozen",
        "_lifecycle",
        "_mutable",
        "_runtime",
    )

    def __init__(
        self,
        config: AppConfig,
        mutable_state: MutableAppState,
        runtime_state: RuntimeAppState,
        lifecycle: LifecycleCoordinator,
        ensure_frozen: Callable[[], None],
    ) -> None:
        self._drains = _WorkerDrains()
        self._config = config
        self._mutable = mutable_state
        self._runtime = runtime_state
        self._lifecycle = lifecycle
        self._ensure_frozen = ensure_frozen
        self._compiled_handler = None

    def _get_compiled_handler(self):
        if self._compiled_handler is None:
            assert self._runtime.router is not None
            self._compiled_handler = create_request_handler(
                router=self._runtime.router,
                middleware=self._runtime.middleware,
                production=self._mutable.production,
                tool_registry=self._runtime.tool_registry,
                mcp_path=self._config.mcp_path,
                mcp_connect_default=self._config.mcp_connect_default,
                debug=self._config.debug,
                providers=self._mutable.providers or None,
                kida_env=self._runtime.kida_env,
                oob_registry=self._runtime.oob_registry,
                fragment_target_registry=self._runtime.fragment_target_registry,
                shell_actions_renderer=self._runtime.shell_actions_renderer,
                route_layout_chains=self._runtime.route_layout_chains,
                swap_scope_map=self._runtime.swap_scope_map,
                discovered_routes=self._runtime.discovered_routes or [],
                debug_wiring=self._runtime.debug_wiring,
                suspense_error_template=self._config.suspense_error_template,
                suspense_error_block=self._config.suspense_error_block,
                health_path=self._config.health_path,
                ready_path=self._config.ready_path,
                probe_state=self._mutable,
                hypermedia_program=self._runtime.hypermedia_program,
                htmx_manifest=self._runtime.htmx_manifest,
            )
        return self._compiled_handler

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifecycle.handle_lifespan(scope, receive, send)
            return
        if scope["type"] == "pounce.worker.draining":
            signal = self._drains.signals.get(self._drains.key(scope))
            if signal is not None and not signal.done():
                reason = scope.get("reason")
                signal.set_result(reason if reason in ("reload", "shutdown") else "worker drain")
            return
        if scope["type"] == "pounce.worker.shutdown":
            self._drains.signals.pop(self._drains.key(scope), None)
            await self._lifecycle.handle_worker_shutdown()
            return

        if not self._runtime.frozen and not consume_probe_scope(self._runtime, scope):
            self._ensure_frozen()
        if scope["type"] == "pounce.worker.startup":
            await self._lifecycle._on_worker_startup()
            self._drains.signals[self._drains.key(scope)] = (
                asyncio.get_running_loop().create_future()
            )
            return

        assert self._runtime.router is not None
        routes_by_name = self._runtime.routes_by_name or {}

        def url_for(name: str, /, **params: object) -> str:
            from chirp.app.url_for import resolve_url

            return resolve_url(routes_by_name, name, **params)

        await handle_request(
            scope,
            receive,
            send,
            router=self._runtime.router,
            middleware=self._runtime.middleware,
            error_handlers=self._mutable.error_handlers,
            kida_env=self._runtime.kida_env,
            debug=self._config.debug,
            providers=self._mutable.providers or None,
            tool_registry=self._runtime.tool_registry,
            mcp_path=self._config.mcp_path,
            sse_heartbeat_interval=self._config.sse_heartbeat_interval,
            sse_retry_ms=self._config.sse_retry_ms,
            worker_drain=self._drains,
            sse_close_event=self._config.sse_close_event,
            max_request_body_size=self._config.max_request_body_size,
            max_upload_size=self._config.max_upload_size,
            upload_spool_threshold=self._config.upload_spool_threshold,
            max_upload_parts=self._config.max_upload_parts,
            compiled_handler=self._get_compiled_handler(),
            oob_registry=self._runtime.oob_registry,
            fragment_target_registry=self._runtime.fragment_target_registry,
            shell_actions_renderer=self._runtime.shell_actions_renderer,
            url_for=url_for,
            debug_wiring=self._runtime.debug_wiring,
            htmx_manifest=self._runtime.htmx_manifest,
        )
