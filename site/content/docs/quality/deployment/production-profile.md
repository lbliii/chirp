---
title: Production profile
description: Apply a tenant policy to a Chirp app and its mounted routes
draft: false
weight: 19
lang: en
type: doc
tags: [deployment, auth, database]
category: guide
---

The provisional `chirp.production` module protects routes by default. A
single app can serve public documentation, recognize returning readers on
community pages and require membership for private pages. Existing `App()`
instances keep their current behavior.

| Route policy | Identity | Tenant and resources | Typical use |
| --- | --- | --- | --- |
| Default | Sign-in required | Required | Edit a post |
| `guest_routes` | Signed-in member or anonymous reader | Required | Browse a community |
| `stateless_routes` | Always anonymous | Required | Read published documentation |
| `public_routes` | Optional | Skipped | Log in |

Install `bengal-chirp[sessions]` for a profile that authenticates users.
An entirely stateless profile can run without that extra.

## Share a tenant with anonymous readers

Use the **registered route pattern**, including any mount prefix. The router
picks the handler first, so a more specific private route takes precedence
over a catch-all. A reader cannot choose a tenant just by changing a URL.
The application must authorize the selected tenant for the current reader.

```python
from chirp import AppConfig, AuthConfig, Request
from chirp.production import ProductionProfile, Tenant


def build_reader(config: AppConfig, load_user, find_community):
    async def resolve(request: Request) -> str | None:
        community = await find_community(request.path_params.get("community"))
        if community is None:
            return None
        if community.published and request.method in {"GET", "HEAD"}:
            return community.id
        user = request.user
        if user.is_authenticated and await community.has_member(user.id):
            return community.id
        return None

    app = ProductionProfile(
        config=config,
        auth=AuthConfig(load_user=load_user),
        resolve_tenant=resolve,
        guest_routes=frozenset({("GET", "/c/{community}/boards")}),
        stateless_routes=frozenset({("GET", "/docs/{community}/{slug:path}")}),
    ).build()

    @app.route("/c/{community}/boards")
    def boards(request: Request, tenant: Tenant):
        return {"community": tenant.id, "signed_in": request.user.is_authenticated}

    @app.route("/docs/{community}/{slug:path}")
    def docs(tenant: Tenant, slug: str):
        return {"community": tenant.id, "page": slug}

    app.freeze()
    return app
```

A guest route runs the regular session, authentication and CSRF middleware.
Treat its output as personalized when configuring caches. Stateless reads skip
those three middleware components. Chirp ignores session cookies and bearer
tokens for identity and emits no session cookie. Custom application code
still sees the HTTP headers. Serve only content approved for anonymous access.

Both policies run the tenant resolver and acquire the same typed resources
as private routes. Denying the tenant returns 403 before any resource opens.
Only GET and HEAD can opt in. HEAD inherits GET when the router uses its GET
fallback. An explicit HEAD handler needs its own policy. A POST to the same
URL still requires authentication, tenant approval and CSRF validation.

For a read-only site, pass `auth=None`, declare every app route in
`stateless_routes` and omit the guest and public lists. Freeze rejects any
undeclared route or additional session or authentication middleware. A
production `AppConfig` still needs a signing secret and explicit hosts.

## Authorize a tenant and scope its queries

This SQLite example expects `memberships(user_id, tenant_id)` and
`items(tenant_id, label)` tables. Pass your async bearer token verifier,
which returns a user with `id` and `is_authenticated`, or `None`.
The client can request a tenant. Only a matching membership authorizes it.

```python
from contextlib import contextmanager
from dataclasses import dataclass

from chirp import AppConfig, AuthConfig, Request
from chirp.data import get_db
from chirp.production import ProductionProfile, RequestResource, Tenant


async def membership(request: Request) -> str | None:
    requested = request.headers.get("x-tenant")
    if not requested:
        return None
    return await get_db().fetch_val(
        "SELECT tenant_id FROM memberships WHERE user_id = ? AND tenant_id = ?",
        request.user.id, requested,
    )


@dataclass(frozen=True)
class Catalog:
    tenant: Tenant

    async def labels(self):
        return await get_db().fetch_raw(
            "SELECT label FROM items WHERE tenant_id = ? ORDER BY label",
            self.tenant.id,
        )


@contextmanager
def open_catalog(request, tenant):
    yield Catalog(tenant)


def build_app(verify_token, secret_key, database_url):
    app = ProductionProfile(
        config=AppConfig(
            env="production",
            allowed_hosts=("app.example",),
            secret_key=secret_key,
        ),
        auth=AuthConfig(verify_token=verify_token),
        resolve_tenant=membership,
        db=database_url,
        resources=(RequestResource(Catalog, open_catalog),),
    ).build()

    @app.route("/items")
    async def items(catalog: Catalog):
        return {"items": await catalog.labels()}

    app.freeze()
    return app
```

Supply the signing secret from deployment configuration. Replace
`app.example` with the actual host. For browsers, use
`AuthConfig(load_user=...)` and declare login endpoints with
`public_routes=frozenset({("GET", "/login"), ("POST", "/login")})`.
Register those literal routes before freezing. All unsafe requests,
including login and bearer requests, still need a valid CSRF token.

## What the profile enforces

- The root app checks hosts, loads signed sessions, resolves the user,
  checks CSRF and applies security headers. It enables per-request CSP
  nonces for framework scripts on the built app. A protected GET returns 401
  without a user or 403 if the resolver denies membership. The resolver
  receives matched `request.path_params` when guest or stateless routes are
  configured. Declare policies against the router's paths before any custom
  middleware rewrites. A guest read cannot be rewritten to a different route.
- The resolver returns a canonical nonempty string or `None`. Chirp injects
  the resulting `Tenant` and each registered service by type. The app owns
  membership rules, SQL predicates, cache keys and tenant-specific event
  audiences. Chirp does not rewrite SQL or enforce row-level permissions.
- Public routes skip the tenant check and resource acquisition. They cannot
  declare tenant or resource parameters. Default operations probes retain
  their existing bypass. App routes that replace probes are protected.
  The gate also covers static assets behind the app. Serve any assets needed
  before login separately or register explicit public routes.
- Mount ordinary child apps on the profiled root before freezing. Freeze
  rejects duplicate policy middleware, middleware that precedes the profile,
  shared response caching, missing public routes, and provider overrides.
  Build a fresh profile to change configuration.

## Resource lifetime

Each resource factory returns a sync or async context manager. Chirp enters
it once per authorized request and releases resources in reverse order after
the last send, including streamed responses and disconnects. An SSE stream
holds its resources for the whole connection. Prefer a lightweight repository
that borrows connections per query. Open write transactions within the
handler, where the application can decide whether to commit. A handler error
can already have become an HTTP error response by the time cleanup runs.

Use `db` for the app database, `migrations` for its migration directory, and
`startup` and `shutdown` for tuples of zero-argument callbacks. Chirp connects
and runs configured migrations before startup hooks, subject to
`skip_migrations`. Readiness drops before shutdown hooks run. The database
remains available to those hooks and closes afterward.

See [[docs/quality/deployment/production|Production Deployment]] for
Pounce, TLS and graceful shutdown, and
[[docs/quality/deployment/auth-hardening|Auth Hardening]] for login policy.
