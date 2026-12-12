"""Production profile assembly, freeze checks, and request lifetimes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import (
    AbstractAsyncContextManager,
    AbstractContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from inspect import isawaitable
from typing import TYPE_CHECKING, Any

from chirp.config import AppConfig
from chirp.errors import ConfigurationError, MethodNotAllowed, NotFound
from chirp.http.request import Request
from chirp.http.response import Response
from chirp.middleware.protocol import AnyResponse, Next
from chirp.routing.router import Router, parse_path

if TYPE_CHECKING:
    from chirp.app import App
    from chirp.data.database import Database
    from chirp.middleware.auth import AuthConfig


@dataclass(frozen=True, slots=True)
class Tenant:
    """Canonical tenant authorized by the application's membership resolver."""

    id: str


@dataclass(frozen=True, slots=True)
class RequestResource:
    """A typed service acquired once per authorized request, released after send."""

    annotation: type
    open: Callable[
        [Request, Tenant], AbstractContextManager[Any] | AbstractAsyncContextManager[Any]
    ]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProductionProfile:
    """Build one root App with tenant authorization and private routes by default.

    resolve_tenant must authorize request.user for the requested tenant and
    return its canonical ID, or None to deny access. public_routes contains
    exact (method, path) pairs that skip tenant authorization and resources.
    They still pass through sessions, authentication, CSRF and headers.

    guest_routes accepts anonymous readers and recognizes signed-in users.
    stateless_routes always sees an anonymous reader and skips session cookies.
    Both name registered GET/HEAD route patterns and still require the resolver.
    Use auth=None only for a wholly stateless read-only application.

    The built app enables per-request CSP nonces for framework scripts.
    db, migrations, startup and shutdown use the App lifespan. Each resource
    factory receives (request, tenant) and returns a context manager. Entered
    resources are injectable by annotation until the response finishes.
    """

    config: AppConfig
    auth: AuthConfig | None = field(repr=False)
    resolve_tenant: Callable[[Request], str | None | Awaitable[str | None]]
    public_routes: frozenset[tuple[str, str]] = frozenset()
    guest_routes: frozenset[tuple[str, str]] = frozenset()
    stateless_routes: frozenset[tuple[str, str]] = frozenset()
    db: Database | str | None = field(default=None, repr=False)
    migrations: str | None = None
    resources: tuple[RequestResource, ...] = ()
    startup: tuple[Callable[..., Any], ...] = ()
    shutdown: tuple[Callable[..., Any], ...] = ()

    def __post_init__(self) -> None:
        # Snapshot caller-owned collections before they become runtime policy.
        object.__setattr__(self, "public_routes", frozenset(self.public_routes))
        object.__setattr__(self, "guest_routes", frozenset(self.guest_routes))
        object.__setattr__(self, "stateless_routes", frozenset(self.stateless_routes))
        object.__setattr__(self, "resources", tuple(self.resources))
        object.__setattr__(self, "startup", tuple(self.startup))
        object.__setattr__(self, "shutdown", tuple(self.shutdown))

    def _validate(self) -> None:
        config = self.config
        if config.env not in ("production", "staging") or config.debug:
            raise ConfigurationError("Production requires staging or production with debug off.")
        if not config.secret_key.strip() or not config.autoescape:
            raise ConfigurationError(
                "Production requires a nonempty secret_key and enabled template autoescape."
            )
        if not config.allowed_hosts or any(
            not host.strip() or "*" in host for host in config.allowed_hosts
        ):
            raise ConfigurationError(
                "Production requires explicit allowed_hosts without wildcard or empty entries."
            )
        if config.cache_middleware_enabled:
            raise ConfigurationError(
                "Site-wide caching cannot isolate tenant responses. Disable it for production profiles."
            )
        reads = self.guest_routes | self.stateless_routes
        if reads & self.public_routes or self.guest_routes & self.stateless_routes:
            raise ConfigurationError("A route cannot have conflicting production access policies.")
        if any(method not in {"GET", "HEAD"} for method, _ in reads):
            raise ConfigurationError("Guest and stateless routes must be GET or HEAD.")
        if self.auth is None:
            if not self.stateless_routes or self.public_routes or self.guest_routes:
                raise ConfigurationError(
                    "Setting auth=None requires an application with only stateless routes."
                )
        elif not (callable(self.auth.load_user) or callable(self.auth.verify_token)):
            raise ConfigurationError(
                "AuthConfig requires a load_user or verify_token callback for this profile."
            )
        elif self.auth.exclude_paths:
            raise ConfigurationError(
                "Declare public_routes on the production profile and remove AuthConfig.exclude_paths."
            )
        if not callable(self.resolve_tenant):
            raise ConfigurationError("A production profile requires a callable tenant resolver.")
        if self.migrations is not None and self.db is None:
            raise ConfigurationError(
                "Production migrations require a database. Set db on the profile."
            )
        reserved: set[type] = {Tenant, Request}
        for resource in self.resources:
            if not isinstance(resource.annotation, type) or resource.annotation in reserved:
                raise ConfigurationError(
                    f"Duplicate or reserved resource {resource.annotation!r}. Choose a unique service type."
                )
            if not callable(resource.open):
                raise ConfigurationError(
                    "Each request resource requires a callable context manager factory."
                )
            reserved.add(resource.annotation)

    def build(self) -> App:
        """Build a normal Chirp app before registration. Freeze checks the final graph."""
        from chirp.app import App
        from chirp.app.compiler import _automatic_hsts
        from chirp.middleware.security_headers import SecurityHeadersConfig

        self._validate()
        # The default safe-target and SSE scripts require a live nonce.
        # Fold automatic TLS policy into the profile's single header writer.
        config = replace(
            self.config,
            csp_nonce_enabled=True,
            strict_transport_security=_automatic_hsts(self.config)
            or self.config.strict_transport_security,
        )
        headers = SecurityHeadersConfig(
            content_security_policy=None,
            strict_transport_security=config.strict_transport_security,
        )
        app = App(config, db=self.db, migrations=self.migrations)
        if self.auth is None:
            from chirp.middleware.security_headers import SecurityHeadersMiddleware

            stack = [SecurityHeadersMiddleware(headers)]
        else:
            try:
                from chirp.middleware.stack import secure_stack
            except ModuleNotFoundError as exc:
                if exc.name != "itsdangerous":
                    raise
                raise ConfigurationError(
                    "ProductionProfile needs signed sessions. Install 'bengal-chirp[sessions]' before building this app."
                ) from exc

            stack = secure_stack(config, auth=self.auth, headers=headers)
        gate = TenantMiddleware(self, config, tuple(stack))
        app._mutable_state.production = gate
        for middleware in (*stack, gate):
            app.add_middleware(middleware)
        for annotation, provider in gate.providers.items():
            app.provide(annotation, provider)
        for hook in self.startup:
            app.on_startup(hook)
        for hook in self.shutdown:
            app.on_shutdown(hook)
        return app


@dataclass(slots=True)
class _Scope:
    cleanup: AsyncExitStack
    pinned_target: tuple[str, str] | None = None
    values: dict[type, Any] = field(default_factory=dict)


class TenantMiddleware:
    """Per-app middleware and providers sharing only the current ASGI request."""

    def __init__(self, profile: ProductionProfile, config: AppConfig, stack: tuple[Any, ...]):
        self.profile = profile
        self.config = config
        self.stack = stack
        self.scope: ContextVar[_Scope] = ContextVar("chirp_production_scope")
        self.providers = {
            key: self._provider(key) for key in (Tenant, *(r.annotation for r in profile.resources))
        }

    def _provider(self, key: type) -> Callable[[], Any]:
        def provide() -> Any:
            scope = self.scope.get(None)
            if scope is None or key not in scope.values:
                raise RuntimeError(
                    f"The {key.__name__} provider requires an authorized tenant request."
                )
            return scope.values[key]

        return provide

    @asynccontextmanager
    async def request_scope(self, db: Database | None) -> AsyncIterator[None]:
        scope = _Scope(AsyncExitStack())
        with self.scope.set(scope):
            try:
                async with scope.cleanup:
                    # ASGI lifespan and HTTP requests can run in sibling tasks.
                    if db is not None:
                        from chirp.data.database import bind_database

                        scope.cleanup.enter_context(bind_database(db))
                    yield
            finally:
                # Invalidate copies captured by tasks that outlive the response.
                scope.values.clear()

    def compile_chain(
        self,
        router: Router,
        middleware: tuple[Callable[..., Any], ...],
        dispatch: Next,
        *,
        tool_path: str | None,
    ) -> Next:
        """Select the access policy using the same compiled router as dispatch."""
        from chirp.middleware.anonymous import anonymous_context
        from chirp.server.handler import compile_middleware_chain

        async def checked_dispatch(request: Request) -> AnyResponse:
            # A middleware rewrite may not carry guest access to a different
            # handler or change the tenant selected by a path parameter.
            target = self.scope.get().pinned_target
            if target is not None and target != (request.method, request.path):
                return Response("Forbidden", status=403, content_type="text/plain")
            return await dispatch(request)

        if not (self.profile.guest_routes or self.profile.stateless_routes):
            return compile_middleware_chain(middleware, checked_dispatch)

        # The validated prefix starts with AllowedHosts. Both paths share the
        # headers, tenant gate, app middleware and framework integrations.
        first = middleware.index(self.stack[0])
        headers = middleware.index(self.stack[-1])
        regular = compile_middleware_chain(middleware[first:], checked_dispatch)
        stateless = compile_middleware_chain(middleware[headers:], checked_dispatch)

        async def select(request: Request) -> AnyResponse:
            if request.path == tool_path:
                return await regular(request)
            try:
                match = router.match(request.method, request.path)
            except MethodNotAllowed, NotFound:
                # Preserve normal auth, static files and the router's 404/405.
                return await regular(request)
            request = replace(request, path_params=match.path_params)
            method = request.method
            if method == "HEAD" and "HEAD" not in match.route.methods:
                method = "GET"
            key = (method, match.route.path)
            scope = self.scope.get()
            if key in self.profile.stateless_routes:
                scope.pinned_target = (request.method, request.path)
                scope.cleanup.enter_context(anonymous_context())
                return await stateless(request)
            if key in self.profile.guest_routes:
                scope.pinned_target = (request.method, request.path)
            return await regular(request)

        return compile_middleware_chain(middleware[:first], select)

    async def __call__(self, request: Request, next: Next) -> AnyResponse:
        scope = self.scope.get()
        if (request.method, request.path) in self.profile.public_routes:
            scope.pinned_target = (request.method, request.path)
            return await next(request)
        if scope.pinned_target is None and (
            self.profile.auth is None or not request.user.is_authenticated
        ):
            return Response("Unauthorized", status=401, content_type="text/plain")
        tenant_id = self.profile.resolve_tenant(request)
        if isawaitable(tenant_id):
            tenant_id = await tenant_id
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            return Response("Forbidden", status=403, content_type="text/plain")

        tenant = Tenant(tenant_id)
        scope.values[Tenant] = tenant
        for resource in self.profile.resources:
            manager = resource.open(request, tenant)
            if isinstance(manager, AbstractAsyncContextManager):
                value = await scope.cleanup.enter_async_context(manager)
            else:
                value = scope.cleanup.enter_context(manager)
            scope.values[resource.annotation] = value
        return await next(request)

    def validate(
        self,
        middleware: list,
        providers: dict[type, Callable[..., Any]],
        router: Router,
    ) -> None:
        """Validate actual registrations, including those hoisted from child apps."""
        from chirp.cache.middleware import CacheMiddleware
        from chirp.middleware.csp_nonce import CSPNonceMiddleware

        # AllowedHosts is prepended by the compiler. Nothing user-supplied may
        # short-circuit authentication or tenant resolution ahead of this prefix.
        for index, owner in enumerate((*self.stack, self), start=1):
            if middleware[index] is not owner:
                raise ConfigurationError(
                    "Custom middleware cannot precede the production profile. Register it with default priority."
                )
            if sum(isinstance(item, type(owner)) for item in middleware) != 1:
                raise ConfigurationError(
                    f"Duplicate production middleware. Remove the extra {type(owner).__name__} registration."
                )
        if sum(isinstance(item, CSPNonceMiddleware) for item in middleware) != 1:
            raise ConfigurationError(
                "The production profile already provides CSP nonces for each request."
            )
        if self.profile.auth is None:
            from chirp.middleware.anonymous import identity_middleware_types

            identity_types = identity_middleware_types()
            if any(isinstance(item, identity_types) for item in middleware):
                raise ConfigurationError(
                    "A stateless profile cannot install session or auth middleware."
                )
        if any(isinstance(item, CacheMiddleware) for item in middleware):
            raise ConfigurationError(
                "Site-wide caching cannot isolate tenant responses. Disable it for production profiles."
            )
        for key, provider in self.providers.items():
            if providers.get(key) is not provider:
                raise ConfigurationError(
                    f"Cannot replace production provider {key.__name__} after building the profile."
                )

        self._validate_routes(router)

    def _validate_routes(self, router: Router) -> None:
        from chirp.server.fragment_dispatch import FRAGMENT_ROUTE_PATH

        missing = set(self.profile.public_routes)
        reads = set(self.profile.guest_routes | self.profile.stateless_routes)
        for route in router.routes:
            keys = {(method, route.path) for method in route.methods}
            if route.path != FRAGMENT_ROUTE_PATH:
                reads.difference_update(keys)
                if self.profile.auth is None and not keys <= self.profile.stateless_routes:
                    raise ConfigurationError(
                        f"Route {route.path} requires auth or a stateless read policy."
                    )
            public = keys & self.profile.public_routes
            if public:
                if any(segment.is_param for segment in parse_path(route.path)):
                    raise ConfigurationError(
                        "Public routes require literal paths without any route parameters."
                    )
                missing.difference_update(public)
            if route.invoke_plan is None:
                continue
            for param in route.invoke_plan.params:
                if param.annotation in self.providers and (public or param.source != "provider"):
                    raise ConfigurationError(
                        f"Parameter {param.name} on {route.path} must be injected on a protected route."
                    )
        if reads:
            raise ConfigurationError(
                f"Unregistered tenant read routes {sorted(reads)}. Check the method and mounted path."
            )
        if missing:
            raise ConfigurationError(
                f"Unregistered public routes {sorted(missing)}. Check the method and literal path."
            )
