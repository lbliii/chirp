"""App registration, runtime publication, ASGI lifespan and worker lifecycle."""

import contextlib
import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any

from chirp._internal.asgi import Receive, Scope, Send
from chirp.config import AppConfig
from chirp.context import _app_runtime
from chirp.server.terminal_errors import _plain_error_message

from .state import MutableAppState

if TYPE_CHECKING:
    from chirp.app import App


def ensure_registration_open(app: App) -> None:
    """Apply App's registration guard to a setup operation on an extension."""
    app._check_not_frozen()


def is_runtime_published(app: App) -> bool:
    """Return whether freeze completed successfully, without starting or waiting for it."""
    return app._runtime_state.frozen


async def _run_hook(hook: Callable[..., Any]) -> None:
    result = hook()
    if inspect.isawaitable(result):
        await result


@contextlib.asynccontextmanager
async def _shutdown_on_exit(shutdown: Callable[[], Awaitable[None]]) -> AsyncIterator[None]:
    """Finish cleanup while preserving an exception from the active lifespan."""
    try:
        yield
    except BaseException as primary:
        try:
            await shutdown()
        except Exception as secondary:
            primary.add_note(f"Additional shutdown failure: {secondary!r}")
        raise
    else:
        await shutdown()


class LifecycleCoordinator:
    """Owns lifespan and worker startup/shutdown behavior."""

    __slots__ = ("_config", "_ensure_frozen", "_state")

    def __init__(
        self,
        config: AppConfig,
        state: MutableAppState,
        ensure_frozen: Callable[[], None],
    ) -> None:
        self._config = config
        self._state = state
        self._ensure_frozen = ensure_frozen

    async def handle_lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        del scope
        self._ensure_frozen()
        with contextlib.ExitStack() as bindings:
            while True:
                message = await receive()
                msg_type = message["type"]

                if msg_type == "lifespan.startup":
                    try:
                        await self._on_startup(bindings)
                        await send({"type": "lifespan.startup.complete"})
                    except Exception as exc:
                        await send(
                            {
                                "type": "lifespan.startup.failed",
                                "message": _plain_error_message(exc),
                            }
                        )
                        return
                elif msg_type == "lifespan.shutdown":
                    await self._on_shutdown()
                    await send({"type": "lifespan.shutdown.complete"})
                    return

    async def handle_worker_startup(self) -> None:
        self._ensure_frozen()
        await self._on_worker_startup()

    async def _on_worker_startup(self) -> None:
        for hook in self._state.worker_startup_hooks:
            await _run_hook(hook)

    async def handle_worker_shutdown(self) -> None:
        for hook in self._state.worker_shutdown_hooks:
            await _run_hook(hook)

    async def _on_startup(
        self, bindings: contextlib.ExitStack, *, publish_readiness: bool = True
    ) -> None:
        db_connected = False
        try:
            if self._config.audit_sink == "log":
                from chirp.logging import structured_log
                from chirp.security.audit import SecurityEvent, set_security_event_sink

                def _log_sink(event: SecurityEvent) -> None:
                    structured_log(
                        20,
                        f"security:{event.name}",
                        path=event.path,
                        method=event.method,
                        user_id=event.user_id,
                        **event.details,
                    )

                set_security_event_sink(_log_sink)
            elif self._config.audit_sink == "none":
                from chirp.security.audit import set_security_event_sink

                set_security_event_sink(None)

            if self._state.db is not None:
                await self._state.db.connect()
                db_connected = True
                from chirp.data.database import bind_database

                bindings.enter_context(bind_database(self._state.db))
                if self._state.migrations_dir is not None:
                    if self._config.skip_migrations:
                        # Operator opted out of the on-boot run (CHIRP_SKIP_MIGRATIONS
                        # / AppConfig(skip_migrations=True)) so a one-shot deploy job
                        # (`chirp migrate`) can own migration application instead of
                        # every replica racing on startup. Log loudly so a missing
                        # deploy job (= app serving a stale schema) is visible.
                        from chirp.logging import structured_log

                        structured_log(
                            30,  # WARNING
                            "lifecycle:migrations-skipped",
                            migrations_dir=str(self._state.migrations_dir),
                        )
                    else:
                        from chirp.data.migrate import migrate

                        await migrate(self._state.db, self._state.migrations_dir)

            signal_registry = self._state.signal_registry
            if signal_registry is not None and not signal_registry.empty:
                await signal_registry.start_backplane()

            settings_registry = self._state.settings_registry
            if settings_registry is not None and not settings_registry.empty:
                store = settings_registry.store
                if store is not None:
                    doc = await store.load()
                    settings_registry.apply_persisted(doc)
                settings_registry.apply_env()

            for hook in self._state.startup_hooks:
                await _run_hook(hook)
            # Startup complete: flip the readiness gate True AFTER all startup
            # hooks (and the db connect/migrate) succeed. If startup raised above
            # this point, the except re-raises before we get here, so the flag
            # stays False and /ready keeps returning 503. Single writer,
            # monotonic for a process life (reset only on shutdown).
            if publish_readiness:
                self._state.ready = True
        except BaseException:
            signal_registry = self._state.signal_registry
            if signal_registry is not None:
                # silent: preserve the original startup failure after best-effort cleanup.
                with contextlib.suppress(Exception):
                    await signal_registry.close_backplane()
            if db_connected and self._state.db is not None:
                with contextlib.suppress(Exception):
                    await self._state.db.disconnect()
            with contextlib.suppress(Exception):
                self._state.tool_events.close()
            raise

    async def _on_shutdown(self, *, publish_readiness: bool = True) -> None:
        # Drop out of the load balancer rotation first: /ready returns 503 while
        # shutdown hooks drain.
        if publish_readiness:
            self._state.ready = False
        resources = contextlib.AsyncExitStack()
        async with _shutdown_on_exit(resources.aclose):
            resources.callback(self._state.tool_events.close)
            if self._state.db is not None:
                resources.push_async_callback(self._state.db.disconnect)
            if self._state.signal_registry is not None:
                resources.push_async_callback(self._state.signal_registry.close_backplane)
            for hook in self._state.shutdown_hooks:
                await _run_hook(hook)


async def _dispatch_worker_event(
    app: App, event_type: str, *, validation_probe: bool = False
) -> None:
    async def receive() -> Scope:
        return {"type": "http.disconnect"}

    async def send(message: Scope) -> None:
        pass

    scope = {"type": event_type, "worker_id": 0}
    if validation_probe:
        from .diagnostics import dispatch_probe_scope

        await dispatch_probe_scope(app, scope, receive, send)
    else:
        await app(scope, receive, send)


@contextlib.asynccontextmanager
async def single_worker_lifespan(
    app: App, *, validation_probe: bool = False
) -> AsyncIterator[None]:
    """Run a paired app/worker lifespan. A compiled validation probe stays unready."""
    if not validation_probe:
        app.freeze()
    lifecycle = app._lifecycle

    async def shutdown() -> None:
        with _app_runtime.set(app._runtime_state):
            await lifecycle._on_shutdown(publish_readiness=not validation_probe)

    with contextlib.ExitStack() as bindings:
        with _app_runtime.set(app._runtime_state):
            await lifecycle._on_startup(bindings, publish_readiness=not validation_probe)
        async with _shutdown_on_exit(shutdown):
            await _dispatch_worker_event(
                app, "pounce.worker.startup", validation_probe=validation_probe
            )
            async with _shutdown_on_exit(
                partial(_dispatch_worker_event, app, "pounce.worker.shutdown")
            ):
                yield
