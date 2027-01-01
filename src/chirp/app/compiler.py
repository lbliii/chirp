"""Compilation pipeline from mutable setup state to runtime state."""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from chirp._internal.invoke_plan import compile_invoke_plan
from chirp.config import AppConfig
from chirp.errors import ConfigurationError
from chirp.http.query_media import normalize_query_media_types
from chirp.routing.route import Route
from chirp.routing.router import Router, parse_path
from chirp.templating.integration import create_environment, register_oob_rendered_blocks
from chirp.templating.oob_registry import OOBRegistry
from chirp.tools.registry import compile_tools

from .htmx_manifest import HtmxProvisioningManifest, compile_htmx_manifest
from .registry import AppRegistry
from .skill_manifests import collect_skill_manifests
from .state import MutableAppState, PendingRoute, RuntimeAppState, RuntimeDebugWiring

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.realtime.signals import SignalRegistry


def _automatic_hsts(config: AppConfig) -> str | None:
    if config.env == "production" and config.ssl_certfile and not config.strict_transport_security:
        return "max-age=63072000; includeSubDomains"
    return None


def _collect_builtin_middleware(
    config: AppConfig,
    middleware_list: list,
    *,
    router: object | None = None,
    oob_registry: OOBRegistry | None = None,
    debug_wiring: RuntimeDebugWiring | None = None,
    htmx_manifest: HtmxProvisioningManifest | None = None,
) -> list:
    """Append builtin middleware (static, safe_target, sse_lifecycle, etc.) to list."""
    # AllowedHostsMiddleware — reject bad hosts first
    from chirp.middleware.allowed_hosts import AllowedHostsMiddleware

    middleware_list.insert(0, AllowedHostsMiddleware(config.allowed_hosts, debug=config.debug))

    # CacheMiddleware — site-wide GET caching (opt-in)
    if config.cache_middleware_enabled:
        from chirp.cache import create_backend
        from chirp.cache.middleware import CacheMiddleware

        backend = create_backend(config.cache_backend)
        middleware_list.append(CacheMiddleware(backend, ttl=config.cache_default_ttl))

    # LocaleMiddleware — i18n locale detection
    if config.i18n_enabled:
        from chirp.i18n.middleware import LocaleMiddleware

        middleware_list.append(
            LocaleMiddleware(
                supported_locales=config.i18n_supported_locales,
                default_locale=config.i18n_default_locale,
                cookie_name=config.i18n_cookie_name,
                url_prefix=config.i18n_url_prefix,
            )
        )

    # CSP nonce middleware
    if config.csp_nonce_enabled:
        from chirp.middleware.csp_nonce import CSPNonceMiddleware

        # Alpine needs 'unsafe-eval' (expressions are eval'd) AND style-src
        # 'unsafe-inline' (x-show writes un-nonceable inline style attrs). Both
        # are scoped narrowly: script-src stays nonce-only + 'unsafe-eval', and
        # the inline relaxation is confined to style-src. The @alpinejs/csp build
        # (alpine_csp) needs neither.
        needs_eval = config.alpine and not config.alpine_csp
        from chirp.app.managed_assets import script_origins

        middleware_list.append(
            CSPNonceMiddleware(
                unsafe_eval=needs_eval,
                style_unsafe_inline=needs_eval,
                script_origins=script_origins(config.managed_assets),
            )
        )

    # HSTS auto-enable in production with TLS
    if hsts := _automatic_hsts(config):
        # Auto-set HSTS — mutating config is not possible (frozen),
        # so we add SecurityHeadersMiddleware with HSTS manually
        from chirp.middleware.security_headers import (
            SecurityHeadersConfig,
            SecurityHeadersMiddleware,
            content_security_policy,
        )

        needs_eval = config.alpine and not config.alpine_csp
        csp = content_security_policy(
            include_script_cdns=config.managed_assets != "bundle",
            unsafe_eval=needs_eval,
        )
        sec_config = SecurityHeadersConfig(
            strict_transport_security=hsts,
            content_security_policy=csp,
        )
        middleware_list.append(SecurityHeadersMiddleware(sec_config))

    if config.static_dir is not None:
        static_path = Path(config.static_dir).resolve()
        if static_path.is_dir():
            from chirp.middleware.static import StaticFiles

            prefix = config.static_url.strip("/") or "static"
            cache = "no-cache" if config.debug else "public, max-age=3600"
            middleware_list.append(
                StaticFiles(
                    directory=str(static_path),
                    prefix=f"/{prefix}",
                    cache_control=cache,
                    stream_threshold=config.static_stream_threshold,
                )
            )
    # Framework handoff runtime (focus after settle). External script keeps
    # CSP nonce / no-inline policies intact (#859). Served at /_chirp/handoff.js.
    from importlib import resources as _resources

    from chirp.middleware.static import StaticFiles as _ChirpPackageStatic

    _chirp_static = _resources.files("chirp") / "static"
    middleware_list.append(
        _ChirpPackageStatic(
            directory=str(_chirp_static),
            prefix="/_chirp",
            cache_control="public, max-age=3600",
        )
    )
    from chirp.app.managed_assets import install_managed_assets

    install_managed_assets(middleware_list, config)
    # Every framework inline-script injection below is registered with a
    # per-request snippet *factory* (``nonce -> snippet``) rather than a fixed
    # string, so each ``<script>`` carries the live CSP nonce when a nonce
    # mechanism is active (CSPNonceMiddleware / csp_nonce_enabled) and survives a
    # strict nonce-only CSP. ``HTMLInject`` resolves the factory in request scope
    # from ``csp_nonce()`` (empty string when nonces are off). The per-request
    # cost is one string format. View-transitions HEAD markup is a
    # ``<meta>``/``<style>`` pair governed by ``style-src`` (not ``script-src``),
    # so it stays un-nonced.
    if config.safe_target:
        from chirp.middleware.inject import HTMLInject
        from chirp.server.htmx_safe_target import safe_target_snippet

        middleware_list.append(
            HTMLInject(lambda nonce: safe_target_snippet(nonce), full_page_only=True)
        )
    if config.sse_lifecycle:
        from chirp.middleware.inject import HTMLInject
        from chirp.server.sse_lifecycle import sse_lifecycle_snippet

        middleware_list.append(
            HTMLInject(lambda nonce: sse_lifecycle_snippet(nonce), full_page_only=True)
        )
    if config.delegation:
        from chirp.middleware.inject import HTMLInject
        from chirp.server.delegation import delegation_snippet

        middleware_list.append(
            HTMLInject(lambda nonce: delegation_snippet(nonce), full_page_only=True)
        )
    if config.alpine:
        from chirp.middleware.inject import AlpineInject
        from chirp.server.alpine import alpine_snippet

        # The inline ``safeData`` bootstrap is nonced; the external plugin/core
        # ``src=`` tags are unchanged. This lets a standard ``alpine=True`` app
        # run under a strict nonce-only CSP without adopting ``alpine_csp=True``.
        alpine_version = config.alpine_version
        alpine_csp = config.alpine_csp
        from chirp.app.managed_assets import alpine_asset_base

        alpine_base = alpine_asset_base(config.managed_assets)
        middleware_list.append(
            AlpineInject(
                lambda nonce: alpine_snippet(
                    alpine_version, alpine_csp, nonce=nonce, asset_base=alpine_base
                ),
                full_page_only=True,
            )
        )
    if config.htmx:
        from chirp.middleware.inject import StreamingHTMLInject
        from chirp.server.htmx import htmx_manifest_snippet

        # Mirror the Alpine path: dedup on ``data-chirp="htmx"`` so a template
        # that already ships its own htmx <script> (the v2
        # scaffold) is left untouched, and rewrite StreamingResponse chunks
        # (Suspense shells) via the same async_stream_inject_before_body path.
        # The external htmx core tag carries the live per-request nonce so it
        # survives a strict nonce-only CSP. ``StreamingHTMLInject`` already
        # implements both the buffered and streaming branches plus dedup, so no
        # bespoke injection subclass is needed.
        if htmx_manifest is None:
            raise RuntimeError("htmx middleware requires a compiled provisioning manifest")
        middleware_list.append(
            StreamingHTMLInject(
                lambda nonce: htmx_manifest_snippet(htmx_manifest, nonce=nonce),
                full_page_only=True,
                dedup_marker='data-chirp="htmx"',
            )
        )
    if config.islands:
        from chirp.middleware.inject import HTMLInject
        from chirp.server.islands import islands_snippet

        islands_version = config.islands_version
        middleware_list.append(
            HTMLInject(
                lambda nonce: islands_snippet(islands_version, nonce=nonce),
                full_page_only=True,
            )
        )
    if config.passkeys:
        from chirp.middleware.inject import HTMLInject
        from chirp.server.passkeys import passkeys_snippet

        # Plain HTMLInject (not StreamingHTMLInject): the bridge belongs on
        # login/register pages, which render via Page/Template and never stream
        # via Suspense — so the streaming-rewrite + dedup machinery htmx/alpine
        # need (they boot inside Suspense dashboard shells) is unnecessary here.
        # full_page_only=True keeps the bridge out of htmx fragment swaps.
        passkeys_version = config.passkeys_version
        middleware_list.append(
            HTMLInject(
                lambda nonce: passkeys_snippet(passkeys_version, nonce=nonce),
                full_page_only=True,
            )
        )
    from chirp.server.view_transitions import normalize_view_transitions

    vt_mode = normalize_view_transitions(config.view_transitions)
    if vt_mode in ("htmx", "full"):
        from chirp.middleware.inject import HTMLInject
        from chirp.server.view_transitions import view_transitions_script_snippet

        middleware_list.append(
            HTMLInject(lambda nonce: view_transitions_script_snippet(nonce), full_page_only=True)
        )
    if vt_mode == "full":
        from chirp.middleware.inject import HTMLInject
        from chirp.server.view_transitions import VIEW_TRANSITIONS_HEAD_SNIPPET

        # HEAD markup is a <meta>/<style> pair governed by style-src, not
        # script-src — left un-nonced by design.
        middleware_list.append(
            HTMLInject(
                VIEW_TRANSITIONS_HEAD_SNIPPET,
                before="</head>",
                full_page_only=True,
            )
        )
    if config.speculation_rules and router is not None:
        from chirp.server.speculation_rules import (
            build_speculation_rules_json,
            normalize_speculation_rules,
        )

        sr_mode = normalize_speculation_rules(config.speculation_rules)
        if sr_mode != "off":
            # Compute the rules JSON once at freeze time (it depends only on the
            # router); the factory only varies the nonce attribute per request.
            # A <script type="speculationrules"> element is governed by
            # script-src, so it must carry the live nonce under a nonce-only CSP.
            rules_json = build_speculation_rules_json(router, sr_mode)
            if rules_json:
                from chirp.middleware.inject import HTMLInject

                safe_json = rules_json.replace("<", "\\u003c").replace("&", "\\u0026")

                def _speculation_snippet(nonce: str, _json: str = safe_json) -> str:
                    nonce_attr = f' nonce="{nonce}"' if nonce else ""
                    return (
                        f'<script type="speculationrules" '
                        f'data-chirp="speculation-rules"{nonce_attr}>{_json}</script>'
                    )

                middleware_list.append(
                    HTMLInject(_speculation_snippet, before="</head>", full_page_only=True)
                )
    if config.debug:
        from chirp.middleware.inject import HTMLInject
        from chirp.middleware.layout_debug import LayoutDebugMiddleware

        middleware_list.append(LayoutDebugMiddleware())
        if debug_wiring is not None:
            for feature in debug_wiring.features:
                if not feature.enabled:
                    continue
                middleware_list.extend(
                    [
                        HTMLInject(
                            injection.snippet,
                            before=injection.before,
                            full_page_only=injection.full_page_only,
                            skip_htmx=injection.skip_htmx,
                        )
                        for injection in feature.injections
                    ]
                )
        if vt_mode == "off":
            from chirp.middleware.inject import ViewTransitionCssDebugWarning

            middleware_list.append(ViewTransitionCssDebugWarning())
        if config.debug_fragment_validator and oob_registry is not None:
            from chirp.middleware.debug_fragment_validator import DebugFragmentValidator

            middleware_list.append(DebugFragmentValidator(oob_registry))
    return middleware_list


def _compile_routes(
    pending_routes: list,
    providers: dict[type, Callable[..., Any]] | None,
) -> Router:
    """Build router from pending routes."""
    router = Router()
    for pending in pending_routes:
        methods = frozenset(m.upper() for m in (pending.methods or ["GET"]))
        declared_query_media_types = pending.query_media_types
        has_query = "QUERY" in methods
        if has_query and not declared_query_media_types:
            raise ConfigurationError(
                f"QUERY route {pending.path!r} must declare at least one media range "
                "with query_media_types=(...)."
            )
        if not has_query and declared_query_media_types is not None:
            raise ConfigurationError(
                f"Route {pending.path!r} declares query_media_types but does not "
                "include 'QUERY' in methods."
            )
        query_media_types: tuple[str, ...] | None = None
        if declared_query_media_types is not None:
            try:
                query_media_types = normalize_query_media_types(declared_query_media_types)
            except (TypeError, ValueError) as exc:
                raise ConfigurationError(
                    f"Invalid query_media_types for route {pending.path!r}: {exc}"
                ) from exc
        segments = parse_path(pending.path)
        path_param_names = frozenset(s.param_name for s in segments if s.is_param and s.param_name)
        invoke_plan = compile_invoke_plan(
            pending.handler,
            providers,
            path_param_names=path_param_names,
            inline=pending.inline,
        )
        route = Route(
            path=pending.path,
            handler=pending.handler,
            methods=methods,
            name=pending.name,
            referenced=pending.referenced,
            template=pending.template,
            invoke_plan=invoke_plan,
            inline=pending.inline,
            query_media_types=query_media_types,
            page_source_handler=pending.page_source_handler,
        )
        router.add(route)
    router.compile()
    return router


def _reject_reserved_prefix_collisions(pending_routes: list, prefix: str) -> None:
    """Raise if any pending route starts with a framework-reserved URL prefix.

    The block-fetch dispatcher owns ``/_frag/**`` — a user route like
    ``/_frag/custom`` would either shadow the dispatcher or be shadowed by it,
    and there's no policy where that ambiguity is a good idea. Fail fast with
    a message that points the user at what to change.
    """
    bad = [r for r in pending_routes if r.path == prefix or r.path.startswith(prefix + "/")]
    if not bad:
        return
    from chirp.errors import ConfigurationError

    lines = "\n".join(f"  - {r.path}" for r in bad)
    raise ConfigurationError(
        f"Route path cannot start with reserved prefix {prefix!r}; "
        "this prefix is owned by the block-fetch dispatcher. "
        f"Rename the following route(s):\n{lines}"
    )


def _reject_internal_route_collisions(
    pending_routes: list,
    debug_wiring: RuntimeDebugWiring,
) -> None:
    """Raise if a user route collides with Chirp-owned internal URL space."""
    collisions: list[tuple[str, str, str]] = []
    for route in pending_routes:
        path = getattr(route, "path", "")
        for spec in debug_wiring.routes:
            if spec.owns(path):
                reserved = spec.reserved_prefix or spec.path
                collisions.append((path, spec.owner, reserved))
                break
    if not collisions:
        return
    from chirp.errors import ConfigurationError

    lines = "\n".join(
        f"  - {path} (reserved by {owner}, namespace {reserved!r})"
        for path, owner, reserved in collisions
    )
    raise ConfigurationError(
        "Route path collides with Chirp's reserved internal runtime URL space "
        "(reserved prefix). "
        "Rename the following route(s):\n"
        f"{lines}"
    )


def _resolve_session_cookie_secure(middleware_list: list, env: str) -> None:
    """Resolve ``SessionConfig.secure`` (``"auto"`` -> bool) at freeze, by env.

    ``secure`` defaults to the string ``"auto"``, which means "Secure in
    production/staging, off in local dev". The store reads ``cfg.secure`` and
    passes it straight to ``with_cookie`` (typed ``bool``), so the string must
    be resolved to a concrete bool before any request runs. Doing it at freeze
    keeps resolution deterministic and statically checkable, and uses
    ``config.env`` — the single posture signal — exactly like the secret_key
    env gate and the security-stack severity matrix.

    Detection is by class **name** (``type(mw).__name__``), mirroring the
    contracts layer, so a SessionMiddleware is found without importing it here
    purely for an isinstance check. The actual resolution is delegated to the
    middleware's ``resolve_secure``, which also resolves the store's inner
    config (the two-config pattern).
    """
    for mw in middleware_list:
        if type(mw).__name__ == "SessionMiddleware":
            resolve = getattr(mw, "resolve_secure", None)
            if callable(resolve):
                resolve(env)


def _validate_middleware_ordering(middleware_list: list) -> None:
    """Check that middleware dependencies are satisfied.

    CSRFMiddleware requires SessionMiddleware to wrap it (i.e. Session must
    be registered *before* CSRF in add_middleware calls).  Detects the
    mis-ordering early at freeze time rather than waiting for a request to
    fail.
    """
    import sys

    from chirp.middleware.csrf import CSRFMiddleware

    # Sessions need the optional itsdangerous extra. An app that never imported
    # the sessions module cannot hold a SessionMiddleware, so look it up instead
    # of importing it; importing it here broke every app installed without the
    # sessions extra.
    sessions_module = sys.modules.get("chirp.middleware.sessions")
    session_cls = getattr(sessions_module, "SessionMiddleware", None)

    seen_session = False
    for mw in middleware_list:
        if session_cls is not None and isinstance(mw, session_cls):
            seen_session = True
        elif isinstance(mw, CSRFMiddleware) and not seen_session:
            from chirp.errors import ConfigurationError

            msg = (
                "CSRFMiddleware requires SessionMiddleware. "
                "Add SessionMiddleware before CSRFMiddleware:\n\n"
                "    app.add_middleware(SessionMiddleware(SessionConfig(secret_key=...)))\n"
                "    app.add_middleware(CSRFMiddleware(CSRFConfig()))\n"
            )
            raise ConfigurationError(msg)


class AppCompiler:
    """Compiles app setup state into immutable runtime state."""

    __slots__ = ("_config", "_mutable", "_registered_domains", "_registry", "_runtime")

    def __init__(
        self,
        config: AppConfig,
        registry: AppRegistry,
        mutable_state: MutableAppState,
        runtime_state: RuntimeAppState,
    ) -> None:
        self._config = config
        self._registry = registry
        self._mutable = mutable_state
        self._runtime = runtime_state
        self._registered_domains = 0

    def _register_domains(self, app: object) -> None:
        # Domains can add routes, and can themselves register another domain.
        # Materialize each registration once across inspection and startup.
        domains = self._mutable.pending_domains
        while self._registered_domains < len(domains):
            register = getattr(domains[self._registered_domains], "register", None)
            if callable(register):
                register(app)
            self._registered_domains += 1

    def _route_signal_registry(self) -> SignalRegistry | None:
        registry = self._mutable.signal_registry
        if registry is not None and not registry.empty:
            return registry
        settings = self._mutable.settings_registry
        if settings is None or settings.empty:
            return None
        # Settings add their signal at freeze. A preview can build the same
        # route without publishing a registry or binding a backplane.
        from chirp.realtime.signals import SignalRegistry

        return registry if registry is not None else SignalRegistry()

    def _build_router(
        self,
        pending: list[PendingRoute],
        debug_wiring: RuntimeDebugWiring,
        signal_registry: SignalRegistry | None,
    ) -> Router:
        # Framework routes are compiler inputs. Keep them out of user registration
        # state so repeated inspections and the final freeze see the same inputs.
        routes = pending.copy()
        _reject_internal_route_collisions(routes, debug_wiring)

        if self._config.debug and self._config.dev_browser_reload:
            from chirp.server.dev_browser_reload import (
                is_dev_browser_reload_enabled,
                make_dev_reload_pending_route,
            )

            if is_dev_browser_reload_enabled(self._config):
                routes.append(
                    make_dev_reload_pending_route(
                        self._config,
                        self._runtime,
                        self._mutable.fragment_target_registry,
                    )
                )

        from chirp.server.fragment_dispatch import (
            FRAGMENT_ROUTE_PREFIX,
            make_fragment_dispatch_pending_route,
        )

        _reject_reserved_prefix_collisions(routes, FRAGMENT_ROUTE_PREFIX)
        routes.append(make_fragment_dispatch_pending_route(self._runtime, self._mutable.providers))

        if signal_registry is not None:
            from chirp.realtime.signal_globals import SIGNAL_STREAM_PREFIX
            from chirp.realtime.signal_stream import make_signal_pending_route

            _reject_reserved_prefix_collisions(routes, SIGNAL_STREAM_PREFIX)
            routes.append(make_signal_pending_route(signal_registry))
        return _compile_routes(routes, self._mutable.providers)

    def preview_router(self, app: App) -> Router:
        """Compile route registrations without publishing a serving runtime."""
        from chirp.server.debug_runtime import build_runtime_debug_wiring

        self._register_domains(app)
        routes = self._mutable.pending_routes
        if self._mutable.lazy_pages_dir is not None:
            routes = routes + self._registry.preview_lazy_page_routes(self._mutable.lazy_pages_dir)
        return self._build_router(
            routes, build_runtime_debug_wiring(self._config), self._route_signal_registry()
        )

    def freeze(self, app: object) -> None:
        self._runtime.contracts_ready = False
        self._register_domains(app)

        if self._mutable.lazy_pages_dir is not None:
            self._registry.discover_and_register_pages(self._mutable.lazy_pages_dir)
            self._mutable.lazy_pages_dir = None

        # Auto-include a Database.probe()-backed readiness check when a db is
        # wired, so the auto-mounted /ready probe reflects DB connectivity with
        # no hand-wiring. Idempotent: never append twice across re-freeze.
        # Guarded by hasattr so a duck-typed db without probe() (test stubs,
        # legacy facades) does not break freeze — only a real Database opts in.
        db = self._mutable.db
        probe = getattr(db, "probe", None)
        if (
            db is not None
            and callable(probe)
            and not any(hc.name == "database" for hc in self._mutable.health_checks)
        ):
            from chirp.health import HealthCheck

            self._mutable.health_checks.append(
                HealthCheck("database", check=probe, message="database: probe failed")
            )

        from chirp.app.managed_assets import (
            require_alpine_bundle,
            resolved_htmx_asset_prefix,
            verify_managed_bundle,
        )

        if self._config.managed_assets == "bundle":
            verify_managed_bundle()
            if self._config.alpine:
                require_alpine_bundle(self._config.alpine_version, csp=self._config.alpine_csp)
        self._runtime.htmx_manifest = compile_htmx_manifest(
            enabled=self._config.htmx,
            version=self._config.htmx_version,
            asset_prefix=resolved_htmx_asset_prefix(self._config),
        )

        from chirp.server.debug_runtime import build_runtime_debug_wiring

        debug_wiring = build_runtime_debug_wiring(self._config)
        self._runtime.debug_wiring = debug_wiring
        signal_registry = self._route_signal_registry()
        router = self._build_router(self._mutable.pending_routes, debug_wiring, signal_registry)
        settings_registry = self._mutable.settings_registry
        if (
            settings_registry is not None
            and not settings_registry.empty
            and signal_registry is not None
        ):
            settings_registry.freeze()
            from chirp.realtime.signals import SignalSpec
            from chirp.settings.registry import SETTINGS_CHANGED_SIGNAL

            self._mutable.signal_registry = signal_registry
            if not signal_registry.has(SETTINGS_CHANGED_SIGNAL):
                version = settings_registry.version
                signal_registry.register(
                    SignalSpec(
                        name=SETTINGS_CHANGED_SIGNAL,
                        initial=lambda: version,
                    )
                )

        # Signals: auto-register the single merged /_chirp/live stream IFF any
        # signal exists, mirroring the live_blocks gating. Apps with no signals
        # pay nothing — no route, no globals, no ReactiveBus.
        if signal_registry is not None:
            from chirp.realtime.signal_backplane import compile_signal_backplane_plan
            from chirp.realtime.signal_globals import (
                make_signal_globals,
            )

            backplane_plan = compile_signal_backplane_plan(
                redis_url=self._config.redis_url,
                secret_key=self._config.secret_key,
            )
            signal_registry.bind_backplane(backplane_plan)
            self._runtime.signal_emitter = cast("App", app).emit
            self._runtime._signal_backplane_descriptor = backplane_plan.descriptor
            for name, fn in make_signal_globals(
                signal_registry,
                htmx4=self._runtime.htmx_manifest.tier == "4-preview",
            ).items():
                self._mutable.template_globals.setdefault(name, fn)

        self._runtime.router = router
        self._runtime.discovered_routes = list(self._mutable.discovered_routes)

        from chirp.webmcp import compile_webmcp_registry

        webmcp_compilation = compile_webmcp_registry(router.routes)
        if webmcp_compilation.diagnostics:
            self._mutable.contract_check_data["webmcp_compile_diagnostics"] = (
                webmcp_compilation.diagnostics
            )
        if webmcp_compilation.valid_tools:
            self._mutable.contract_check_data["webmcp_valid_tools"] = webmcp_compilation.valid_tools
        webmcp_registry = webmcp_compilation.registry
        if webmcp_registry is not None:
            webmcp_globals = {
                "webmcp_form_attrs": webmcp_registry.form_attrs,
                "webmcp_control_attrs": webmcp_registry.control_attrs,
            }
            custom_env_globals = (
                self._mutable.custom_kida_env.globals
                if self._mutable.custom_kida_env is not None
                else {}
            )
            for name, helper in webmcp_globals.items():
                if name in self._mutable.template_globals or name in custom_env_globals:
                    from chirp.webmcp import WebMCPCompileDiagnostic

                    collisions = tuple(
                        WebMCPCompileDiagnostic(
                            message=(
                                f"Template global {name!r} is reserved by an opted-in "
                                "WebMCP FormContract. Remove the custom registration so "
                                "Chirp can render the verified declarative attributes."
                            ),
                            route=projection.route,
                            template=projection.template,
                            block=projection.block,
                            tool_name=projection.tool_name,
                        )
                        for projection in webmcp_compilation.projections
                    )
                    existing = tuple(
                        self._mutable.contract_check_data.get("webmcp_compile_diagnostics", ())
                    )
                    self._mutable.contract_check_data["webmcp_compile_diagnostics"] = (
                        existing + collisions
                    )
                    continue
                self._mutable.template_globals[name] = helper

        from chirp.app.url_for import build_routes_by_name

        routes_by_name, name_collisions = build_routes_by_name(router.routes)
        self._runtime.routes_by_name = routes_by_name
        self._runtime.route_name_collisions = name_collisions

        # Stable priority sort of USER middleware (default priority 0 keeps
        # registration order byte-identical). Runs under the freeze lock before
        # publication, and before _validate_middleware_ordering so the hard
        # CSRF-before-Session floor sees the resolved order. Builtins are added
        # after this and stay positionally pinned.
        from chirp.middleware.ordering import sort_user_middleware

        middleware_list = sort_user_middleware(
            self._mutable.middleware_list,
            self._mutable.middleware_priorities,
        )
        _validate_middleware_ordering(middleware_list)
        middleware_list = _collect_builtin_middleware(
            self._config,
            middleware_list,
            router=router,
            oob_registry=self._mutable.oob_registry,
            debug_wiring=debug_wiring,
            htmx_manifest=self._runtime.htmx_manifest,
        )
        if self._mutable.production is not None:
            self._mutable.production.validate(middleware_list, self._mutable.providers, router)
        # Resolve SessionConfig.secure="auto" -> concrete bool using config.env
        # (production/staging -> Secure cookies, local dev -> off). Must run
        # before publication so no request ever sees the "auto" sentinel.
        _resolve_session_cookie_secure(middleware_list, self._config.env)
        self._runtime.middleware = tuple(middleware_list)

        for middleware in self._runtime.middleware:
            mw_globals = getattr(middleware, "template_globals", None)
            if mw_globals and isinstance(mw_globals, dict):
                for name, func in mw_globals.items():
                    existing = self._mutable.template_globals.get(name)
                    if existing is None:
                        self._mutable.template_globals[name] = func

        # Register i18n template global if enabled
        if self._config.i18n_enabled:
            from chirp.i18n import MessageCatalog, get_locale

            catalog = MessageCatalog(self._config.i18n_directory)
            self._runtime.i18n_catalog = catalog

            def _translate(key: str, **kwargs: Any) -> str:
                return catalog.translate(get_locale(), key, **kwargs)

            self._mutable.template_globals.setdefault("t", _translate)

        if self._config.alpine:
            from chirp.server.alpine import alpine_json_config

            self._mutable.template_globals.setdefault("alpine_json_config", alpine_json_config)

        from chirp.server.fragment_dispatch import fragment_url as _fragment_url

        self._mutable.template_globals.setdefault("fragment_url", _fragment_url)

        def _request_aware_url_for(name: str, /, **params: Any) -> str:
            app_ref = cast("App", app)
            try:
                from chirp.context import get_request

                request = get_request()
            except LookupError:
                return app_ref.url_for(name, **params)
            try:
                return request.url_for(name, **params)
            except RuntimeError:
                return app_ref.url_for(name, **params)

        self._mutable.template_globals.setdefault("url_for", _request_aware_url_for)

        if self._mutable.custom_kida_env is not None:
            self._runtime.kida_env = self._mutable.custom_kida_env
            if self._mutable.template_filters:
                self._runtime.kida_env.update_filters(self._mutable.template_filters)
            for name, value in self._mutable.template_globals.items():
                self._runtime.kida_env.add_global(name, value)
        else:
            self._runtime.kida_env = create_environment(
                self._config,
                self._mutable.template_filters,
                self._mutable.template_globals,
                plugin_loaders=self._mutable.plugin_loaders,
            )

        if self._runtime.kida_env is not None:
            from chirp.app.managed_assets import layout_htmx2_urls
            from chirp.realtime.sse import _validate_htmx4_sse_target

            core_url, sse_url = layout_htmx2_urls(self._config.managed_assets)
            self._runtime.kida_env.add_global("__chirp_htmx2_core_url__", core_url)
            self._runtime.kida_env.add_global("__chirp_htmx2_sse_url__", sse_url)
            self._runtime.kida_env.add_global(
                "__chirp_htmx_tier__",
                self._runtime.htmx_manifest.tier,
            )
            self._runtime.kida_env.add_global(
                "__chirp_sse_target__",
                _validate_htmx4_sse_target,
            )

        signal_registry = self._mutable.signal_registry
        if (
            signal_registry is not None
            and not signal_registry.empty
            and self._runtime.kida_env is not None
        ):
            setattr(  # noqa: B010 — attach registry for signal_connect finalization
                self._runtime.kida_env,
                "_chirp_signal_registry",
                signal_registry,
            )

        self._runtime.route_layout_chains = dict(self._mutable.route_layout_chains)
        self._runtime.swap_scope_map = dict(self._mutable.swap_scope_map)
        if (
            "swap_attrs" not in self._mutable.template_globals
            and self._runtime.kida_env is not None
        ):
            from chirp.templating.navigation_swap import make_swap_attrs

            self._runtime.kida_env.add_global(
                "swap_attrs",
                make_swap_attrs(
                    route_layout_chains=self._runtime.route_layout_chains,
                    router=self._runtime.router,
                    fragment_target_registry=self._mutable.fragment_target_registry,
                    swap_scope_map=self._runtime.swap_scope_map,
                ),
            )

        # Wire kida's {% trans %} blocks to chirp's i18n catalog
        if self._config.i18n_enabled and self._runtime.kida_env is not None:

            def _ngettext(singular: str, plural: str, n: int) -> str:
                # Plural selection only — chirp's JSON catalogs don't store
                # plural form rules, so we pick singular/plural by English
                # rules (n==1) and return untranslated.  Full ngettext with
                # CLDR plural categories requires a catalog format upgrade.
                return singular if n == 1 else plural

            cast(Any, self._runtime.kida_env).install_gettext_callables(_translate, _ngettext)

        self._runtime.tool_registry = compile_tools(
            [
                (t.name, t.description, t.handler, t.approval_required)
                for t in self._mutable.pending_tools
            ],
            self._mutable.tool_events,
        )

        from chirp.shell_actions import SHELL_ACTIONS_TARGET
        from chirp.templating.oob_registry import OOBRegionConfig

        if self._mutable.oob_registry.get("shell_actions_oob") is None:
            # Auto-registered: layouts without an explicit shell_actions region
            # are common (narrow apps, marketing pages), so mark optional so
            # the contract check doesn't block freeze for them.
            self._mutable.oob_registry.register(
                "shell_actions_oob",
                OOBRegionConfig(
                    target_id=SHELL_ACTIONS_TARGET,
                    swap="innerHTML",
                    wrap=True,
                    optional=True,
                ),
            )

        # Register before any template compile. Kida's register_rendered_block
        # clears the template cache, and freeze compiles layouts next.
        if self._runtime.kida_env is not None:
            register_oob_rendered_blocks(
                self._runtime.kida_env,
                self._mutable.oob_registry.registered_blocks,
            )

        from chirp.app.hypermedia_program_compiler import compile_hypermedia_program

        router = self._runtime.router
        if router is None:
            raise RuntimeError("Cannot compile hypermedia program before router publication.")
        self._runtime.hypermedia_program = compile_hypermedia_program(
            router=router,
            kida_env=self._runtime.kida_env,
            page_templates=self._mutable.page_templates,
            page_leaf_templates=self._mutable.page_leaf_templates,
            fragment_target_registry=self._mutable.fragment_target_registry,
            template_declarations=self._mutable.template_declarations,
        )
        from chirp.app._signal_graph import compile_signal_graph

        self._runtime._signal_graph = compile_signal_graph(
            registry=signal_registry,
            program=self._runtime.hypermedia_program,
            kida_env=self._runtime.kida_env,
            route_templates=self._mutable.route_templates,
            route_layout_chains=self._mutable.route_layout_chains,
        )
        from chirp.app._suspense_dag import compile_suspense_defer_dag

        self._runtime._suspense_defer_dag = compile_suspense_defer_dag(
            router=router,
            kida_env=self._runtime.kida_env,
            program=self._runtime.hypermedia_program,
        )

        self._mutable.oob_registry.freeze()
        self._runtime.oob_registry = self._mutable.oob_registry
        self._runtime.shell_actions_renderer = self._mutable.shell_actions_renderer

        self._mutable.fragment_target_registry.freeze()
        self._runtime.fragment_target_registry = self._mutable.fragment_target_registry

        self._runtime.skill_manifests = collect_skill_manifests(
            self._mutable.pending_domains, self._mutable.contract_check_data.get("skills", ())
        )
        self._runtime.contracts_ready = True
