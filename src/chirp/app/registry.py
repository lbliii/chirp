"""Registration helpers for App setup APIs."""

import inspect
import logging
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from chirp.http.request import Request
from chirp.pages.types import PageRoute, Section

from .hypermedia_program import TemplateDeclaration
from .state import MutableAppState, PendingRoute, PendingTool


class AppRegistry:
    """Owns setup-time registration and page mount wiring."""

    __slots__ = ("_ensure_mutable", "_lazy_preview_caches", "_state")

    def __init__(self, state: MutableAppState, ensure_mutable: Callable[[], None]) -> None:
        self._state = state
        self._ensure_mutable = ensure_mutable
        self._lazy_preview_caches: dict[str, dict[Path, ModuleType]] = {}

    def preview_lazy_page_routes(self, pages_dir: str) -> list[PendingRoute]:
        """Preview lazy filesystem routes without reading HTML templates.

        The preview imports each page Python module so route names, methods and
        handlers are the same as real discovery.  A registry-owned module cache
        lets the subsequent full discovery reuse those imports while still
        parsing layouts and sibling templates normally.
        """
        from chirp.pages.discovery import discover_pages_with_findings

        root = str(Path(pages_dir).resolve())
        cache = self._lazy_preview_caches.setdefault(root, {})
        page_routes, _ = discover_pages_with_findings(
            root,
            layout_presets=self._state.layout_presets,
            routes_only=True,
            module_cache=cache,
        )

        return [self.make_page_route(page_route) for page_route in page_routes]

    def route(
        self,
        path: str,
        *,
        methods: list[str] | None,
        name: str | None,
        referenced: bool,
        template: str | None,
        inline: bool,
        query_media_types: tuple[str, ...] | None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._ensure_mutable()
            self._state.pending_routes.append(
                PendingRoute(
                    path=path,
                    handler=func,
                    methods=methods,
                    name=name,
                    referenced=referenced,
                    template=template,
                    inline=inline,
                    query_media_types=query_media_types,
                )
            )
            return func

        return decorator

    def provide(self, annotation: type, factory: Callable[..., Any]) -> None:
        self._ensure_mutable()
        self._state.providers[annotation] = factory

    def declare_template(self, declaration: TemplateDeclaration) -> None:
        """Record a validated dynamic template declaration during setup."""
        self._ensure_mutable()
        self._state.template_declarations.append(declaration)

    def register_domain(self, domain: object) -> None:
        self._ensure_mutable()
        self._state.pending_domains.append(domain)

    def tool(
        self,
        name: str,
        *,
        description: str,
        approval_required: bool = False,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._ensure_mutable()
            self._state.pending_tools.append(
                PendingTool(name, description, func, approval_required)
            )
            return func

        return decorator

    def error(
        self,
        code_or_exception: int | type[Exception],
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._ensure_mutable()
            self._state.error_handlers[code_or_exception] = func
            return func

        return decorator

    def add_middleware(self, middleware: Any, *, priority: int = 0) -> None:
        self._ensure_mutable()
        self._state.middleware_list.append(middleware)
        self._state.middleware_priorities.append(priority)

    def add_reload_dir(self, path: str | Path) -> None:
        self._ensure_mutable()
        self._state.reload_dirs_extra.append(str(Path(path).resolve()))

    def register_section(self, section: Section) -> None:
        """Register a named section for route metadata resolution."""
        self._ensure_mutable()
        self._state.sections[section.id] = section

    def register_permission(self, name: str, *, description: str | None = None) -> None:
        """Declare a permission name for the ``auth_spec`` contract check.

        Declaring permissions makes the ``auth_spec`` check registry-backed: an
        ``AuthSpec`` (or bare-string) permission not in the declared set becomes
        a startup ERROR (env-aware) instead of a silent request-time 403.
        ``description`` is accepted for self-documentation but not yet stored.
        """
        self._ensure_mutable()
        self._state.permission_registry.add(name)

    def register_scope(self, name: str, *, description: str | None = None) -> None:
        """Declare a machine-token scope name for the ``auth_spec`` check.

        The machine-auth counterpart to :meth:`register_permission`. Declaring
        scopes makes the ``auth_spec`` check registry-backed for the scope axis:
        an ``AuthSpec.scopes`` entry not in the declared set becomes a startup
        ERROR (env-aware) instead of a silent request-time 403. ``description``
        is accepted for self-documentation but not yet stored. Setup-only.
        """
        self._ensure_mutable()
        self._state.scope_registry.add(name)

    def register_policy(self, name: str, fn: Callable[..., Any]) -> None:
        """Register a named policy callable resolved by the declarative auth gate.

        A declarative ``AuthSpec(policy=name)`` names this callable; the shared
        auth core resolves the name against this registry at request time
        (``policy(user, request) -> bool | Awaitable[bool]``). An unknown policy
        name fails loud (the ``auth_spec`` check flags it at startup).
        """
        self._ensure_mutable()
        if not callable(fn):
            msg = f"Policy {name!r} must be callable, got {type(fn).__name__}"
            raise TypeError(msg)
        self._state.policy_registry[name] = fn

    def register_setting(self, spec: Any) -> None:
        """Declare a runtime-mutable operator setting (#370).

        Setup-only (raises ``RuntimeError`` after freeze). Values are read
        in-memory via ``app.setting(name)``; mutations via ``await app.set_setting(...)``
        persist through the configured settings store and bump the
        ``chirp.settings.changed`` invalidation signal when signals are wired.
        """
        from chirp.settings.registry import SettingSpec

        self._ensure_mutable()
        if not isinstance(spec, SettingSpec):
            msg = f"register_setting expects SettingSpec, got {type(spec).__name__}"
            raise TypeError(msg)
        registry = self._settings_registry()
        registry.register(spec)

    def _settings_registry(self) -> Any:
        from chirp.settings.registry import SettingsRegistry
        from chirp.settings.store import DatabaseSettingsStore, FileSettingsStore

        if self._state.settings_registry is None:
            store = None
            if self._state.settings_store_path is not None:
                store = FileSettingsStore(Path(self._state.settings_store_path))
            elif self._state.db is not None:
                store = DatabaseSettingsStore(self._state.db)
            self._state.settings_registry = SettingsRegistry(store=store)
        return self._state.settings_registry

    def register_reactive_bus(self, bus: Any) -> None:
        """Register an app-owned ``ReactiveBus`` for ``kick_user`` eviction.

        Call during setup for buses passed to :func:`~chirp.pages.reactive.stream.reactive_stream`
        (the signal registry bus is wired automatically). Raises ``RuntimeError``
        after freeze.
        """
        from chirp.pages.reactive.bus import ReactiveBus

        self._ensure_mutable()
        if not isinstance(bus, ReactiveBus):
            msg = f"register_reactive_bus expects ReactiveBus, got {type(bus).__name__}"
            raise TypeError(msg)
        if bus not in self._state.reactive_buses:
            self._state.reactive_buses.append(bus)

    def add_health_check(self, check: Any) -> None:
        """Register a readiness check for the auto-mounted ``/ready`` probe.

        Setup-only (raises ``RuntimeError`` after freeze via ``_ensure_mutable``).
        ``check`` must be a :class:`~chirp.health.HealthCheck`; its ``check``
        callable (sync or async, returning truthy when healthy) runs on every
        ``/ready`` request once startup has completed. A ``Database.probe()``-backed
        check is auto-included at freeze when a db is wired, so DB connectivity is
        reflected with no hand-wiring.
        """
        self._ensure_mutable()
        from chirp.health import HealthCheck

        if not isinstance(check, HealthCheck):
            msg = f"add_health_check expects a chirp.HealthCheck, got {type(check).__name__}"
            raise TypeError(msg)
        self._state.health_checks.append(check)

    def template_filter(
        self, name: str | None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._ensure_mutable()
            filter_name = name or getattr(func, "__name__", "unknown")
            self._state.template_filters[filter_name] = func
            return func

        return decorator

    def template_global(
        self, name: str | None
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._ensure_mutable()
            global_name = name or getattr(func, "__name__", "unknown")
            self._state.template_globals[global_name] = func
            return func

        return decorator

    def on_startup(self, func: Callable[..., Any]) -> Callable[..., Any]:
        self._ensure_mutable()
        self._state.startup_hooks.append(func)
        return func

    def on_shutdown(self, func: Callable[..., Any]) -> Callable[..., Any]:
        self._ensure_mutable()
        self._state.shutdown_hooks.append(func)
        return func

    def on_worker_startup(self, func: Callable[..., Any]) -> Callable[..., Any]:
        self._ensure_mutable()
        self._state.worker_startup_hooks.append(func)
        return func

    def on_worker_shutdown(self, func: Callable[..., Any]) -> Callable[..., Any]:
        self._ensure_mutable()
        self._state.worker_shutdown_hooks.append(func)
        return func

    def add_loader(self, loader: Any) -> None:
        """Add a template loader (e.g., from a plugin)."""
        self._ensure_mutable()
        self._state.plugin_loaders.append(loader)

    def mount_pages(self, pages_dir: str | None, *, lazy_pages: bool) -> None:
        self._ensure_mutable()
        resolved = pages_dir or "pages"
        if lazy_pages:
            self._state.lazy_pages_dir = resolved
            return
        self.discover_and_register_pages(resolved)

    def discover_and_register_pages(self, pages_dir: str) -> None:
        from chirp.pages.discovery import discover_pages_with_findings

        root = str(Path(pages_dir).resolve())
        page_routes, findings = discover_pages_with_findings(
            root,
            layout_presets=self._state.layout_presets,
            module_cache=self._lazy_preview_caches.get(root),
        )
        self._lazy_preview_caches.pop(root, None)
        self._state.discovered_routes = page_routes
        self._state.page_handler_findings.extend(findings)
        for page_route in page_routes:
            self._state.page_route_paths.add(page_route.url_path)
            self._state.route_metas[page_route.url_path] = page_route.meta
            if page_route.template_name:
                self._state.route_templates[page_route.url_path] = page_route.template_name
            self._state.discovered_layout_chains.append(page_route.layout_chain)
            self._state.route_layout_chains[page_route.url_path] = page_route.layout_chain
            if page_route.template_name:
                self._state.page_leaf_templates.add(page_route.template_name)
                self._state.page_templates.add(page_route.template_name)
            for layout in page_route.layout_chain.layouts:
                self._state.page_templates.add(layout.template_name)

        for page_route in page_routes:
            self._state.pending_routes.append(self.make_page_route(page_route))

    def make_page_route(self, page: PageRoute) -> PendingRoute:
        """Build the runtime wrapper for one discovered page route."""
        from chirp._internal.invoke import invoke
        from chirp.pages.actions import dispatch_action
        from chirp.pages.auth_gate import enforce_route_meta_auth
        from chirp.pages.context import build_cascade_context
        from chirp.pages.debug import build_route_debug_info, set_route_debug_metadata
        from chirp.pages.resolve import resolve_kwargs, upgrade_result
        from chirp.pages.sections import resolve_section_context
        from chirp.pages.shell_context import build_shell_context, resolve_meta

        _handler = page.handler
        _kind = page.kind
        _chain = page.layout_chain
        _providers = page.context_providers
        _template = page.template_name
        _meta = page.meta
        _meta_provider = page.meta_provider
        _actions = page.actions
        _viewmodel_provider = page.viewmodel_provider
        _sections = self._state.sections
        _policy_registry = self._state.policy_registry
        _service_providers = self._state.providers

        def _resolve_policy(name: str) -> Callable[..., Any]:
            """Resolve a declarative ``AuthSpec.policy`` NAME to its callable.

            Fails loud (``LookupError`` -> 500) on an unregistered name: a
            named-policy route with no matching ``app.register_policy`` is a
            startup-detectable misconfiguration (also flagged by the
            ``auth_spec`` contract check), not a silent deny.
            """
            try:
                return _policy_registry[name]
            except KeyError:
                msg = (
                    f"Route declares policy '{name}' but no policy with that name "
                    "is registered. Register it with app.register_policy(name, fn) "
                    "during setup."
                )
                raise LookupError(msg) from None

        async def page_wrapper(request: Request) -> Any:
            cascade_ctx = await build_cascade_context(
                _providers,
                request.path_params,
                _service_providers,
                request=request,
            )
            meta_resolved = await resolve_meta(
                _meta, _meta_provider, request.path_params, _service_providers
            )
            await enforce_route_meta_auth(meta_resolved, request, policy_resolver=_resolve_policy)
            section_ctx = resolve_section_context(meta_resolved, _sections)
            shell_ctx = build_shell_context(request, meta_resolved, section_ctx, cascade_ctx)
            route_debug = build_route_debug_info(
                route_kind=_kind,
                template_name=_template,
                meta=_meta,
                meta_provider=_meta_provider,
                context_providers=_providers,
                layout_chain=_chain,
                actions=_actions,
                viewmodel_provider=_viewmodel_provider,
                meta_resolved=meta_resolved,
                section_ctx=section_ctx,
                shell_ctx=shell_ctx,
            )
            set_route_debug_metadata(request, route_debug)
            base_ctx = {**cascade_ctx, **section_ctx, **shell_ctx}
            viewmodel_ctx = {}
            if _viewmodel_provider:
                from chirp.pages.context import _call_provider

                vm_result = _call_provider(
                    _viewmodel_provider,
                    request.path_params,
                    base_ctx,
                    _service_providers,
                    request=request,
                )
                if inspect.isawaitable(vm_result):
                    vm_result = await vm_result
                if isinstance(vm_result, dict):
                    viewmodel_ctx = vm_result
            full_ctx = {**base_ctx, **viewmodel_ctx}

            # POST with actions: check _action form field first
            if request.method == "POST" and _actions:
                try:
                    form_data = dict(await request.form())
                except Exception:
                    logging.getLogger("chirp.pages").warning(
                        "Failed to parse form data for action dispatch on %s",
                        request.path,
                        exc_info=True,
                    )
                    form_data = {}
                action_name = form_data.get("_action")
                if action_name:
                    for act in _actions:
                        if act.name == action_name:
                            action_result = await dispatch_action(
                                act,
                                request.path_params,
                                full_ctx,
                                _service_providers,
                                form_data,
                                request=request,
                            )
                            return upgrade_result(
                                action_result,
                                full_ctx,
                                _chain,
                                _providers,
                                request=request,
                                template_name=_template,
                            )

            kwargs = await resolve_kwargs(_handler, request, full_ctx, _service_providers)
            result = await invoke(_handler, **kwargs)
            return upgrade_result(
                result,
                full_ctx,
                _chain,
                _providers,
                request=request,
                template_name=_template,
            )

        route_contract = getattr(_handler, "_chirp_contract", None)
        if route_contract is not None:
            page_wrapper.__dict__["_chirp_contract"] = route_contract

        return PendingRoute(
            page.url_path,
            page_wrapper,
            list(page.methods),
            name=page.name,
            referenced=False,
            page_source_handler=_handler,
        )
