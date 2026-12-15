"""Tenant reads through Chirp's production profile, router and ASGI middleware."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

import pytest

from chirp import App, AppConfig, AuthConfig, ConfigurationError, EventStream, Template
from chirp.middleware.auth import get_user
from chirp.middleware.csrf import get_csrf_token
from chirp.middleware.sessions import get_session
from chirp.production import ProductionProfile, RequestResource, Tenant
from chirp.testing import TestClient

HOST = {"host": "app.example"}
MEMBER = {**HOST, "authorization": "Bearer member"}
THREAD = "/c/{community}/threads/{thread:int}"
PAGE = "/docs/{site}/{slug:path}"


@dataclass(frozen=True)
class Member:
    id: str
    is_authenticated: bool = True


async def verify(token):
    return Member(token) if token == "member" else None


async def access(request):
    params = request.path_params
    name = params.get("community") or params.get("site")
    if name == "open" or (name == "club" and request.user.is_authenticated):
        return f"tenant-{name}"
    return None


def profile(**kwargs):
    return ProductionProfile(
        config=AppConfig(
            env="production", secret_key="test-only-secret", allowed_hosts=("app.example",)
        ),
        auth=kwargs.pop("auth", AuthConfig(verify_token=verify)),
        resolve_tenant=kwargs.pop("resolve_tenant", access),
        **kwargs,
    )


async def test_forum_guest_and_member_use_same_mounted_route_with_different_access():
    app = profile(guest_routes={("GET", THREAD)}).build()
    forum = App()

    @forum.route("/threads/{thread:int}")
    def read(request, tenant: Tenant, thread: int):
        reader = request.user.id if request.user.is_authenticated else "guest"
        return f"{tenant.id}/{thread}/{reader}"

    @forum.route("/threads/{thread:int}", methods=["POST"])
    def reply():
        return "written"

    @forum.route("/settings")
    def settings(tenant: Tenant):
        return tenant.id

    app.mount_app("/c/{community}", forum)
    async with TestClient(app) as client:
        url = "/c/open/threads/7"
        guest, member = await asyncio.gather(
            client.get(url, headers=HOST), client.get(url, headers=MEMBER)
        )
        assert guest.text == "tenant-open/7/guest"
        assert guest.header("set-cookie")
        assert member.text == "tenant-open/7/member"
        assert (await client.get("/c/club/threads/7", headers=HOST)).status == 403
        assert (await client.get("/c/club/threads/7", headers=MEMBER)).status == 200
        assert (await client.get("/c/missing/threads/7", headers=MEMBER)).status == 403
        assert (await client.get("/c/open/settings", headers=HOST)).status == 401
        assert (await client.get("/c/open/settings", headers=MEMBER)).text == "tenant-open"
        assert (await client.post(url, headers=HOST)).status == 403
        assert (await client.post(url, headers=MEMBER)).status == 403


async def test_stateless_docs_keep_headers_and_tenant_without_session_or_auth(tmp_path):
    called = []

    async def track_token(token):
        called.append(token)
        return await verify(token)

    (tmp_path / "doc.html").write_text(
        "<html><body>{% block main %}{{ site }}/{{ slug }}{% end %}</body></html>"
    )
    base = profile(stateless_routes={("GET", PAGE)}, auth=AuthConfig(verify_token=track_token))
    app = replace(base, config=replace(base.config, template_dir=str(tmp_path))).build()

    @app.route(PAGE)
    def doc(request, tenant: Tenant, slug: str):
        assert not request.user.is_authenticated
        with pytest.raises(LookupError):
            get_session()
        with pytest.raises(LookupError):
            get_csrf_token()
        return Template("doc.html", site=tenant.id, slug=slug)

    @app.route("/docs/{site}/editor")
    def edit(tenant: Tenant):
        return tenant.id

    async with TestClient(app) as client:
        url = "/docs/open/guides/start"
        headers = {**MEMBER, "cookie": "chirp_session=unused"}
        response = await client.get(url, headers=headers)
        assert "tenant-open/guides/start" in response.text
        assert response.header("set-cookie") is None
        assert response.header("x-content-type-options") == "nosniff"
        assert "nonce-" in response.header("content-security-policy")
        assert (await client.get(url, headers={"host": "elsewhere.example"})).status == 400
        denied = await client.get("/docs/club/guide", headers=headers)
        assert denied.status == 403
        assert denied.header("set-cookie") is None
        fragment = await client.get(f"/_frag{url}?_b=main", headers=headers)
        assert fragment.text == "tenant-open/guides/start"
        assert fragment.header("set-cookie") is None
        assert (await client.post(f"/_frag{url}?_b=main", headers=HOST)).status == 405
        assert not called
        assert (await client.get("/docs/open/editor", headers=HOST)).status == 401
        assert (await client.get("/docs/open/editor", headers=MEMBER)).status == 200
        assert called == ["member"]


async def test_nested_stateless_request_does_not_inherit_member_session():
    app = profile(stateless_routes={("GET", PAGE)}).build()

    @app.route(PAGE)
    def page(tenant: Tenant):
        assert not get_user().is_authenticated
        with pytest.raises(LookupError):
            get_session()
        with pytest.raises(LookupError):
            get_csrf_token()
        return tenant.id

    @app.route("/c/{community}/preview")
    async def preview():
        session = get_session()
        token = get_csrf_token()
        result = await TestClient(app).get("/docs/open/view", headers=MEMBER)
        assert get_session() is session
        assert get_csrf_token() == token
        assert get_user().is_authenticated
        return result.text

    async with TestClient(app) as client:
        assert (await client.get("/c/club/preview", headers=MEMBER)).text == "tenant-open"


async def test_stateless_only_profile_supports_head_and_closes_stream_resources():
    events = []

    @asynccontextmanager
    async def open_store(request, tenant):
        events.append(("open", tenant.id))
        try:
            yield [tenant.id]
        finally:
            events.append(("close", tenant.id))

    app = profile(
        auth=None,
        stateless_routes={("GET", PAGE)},
        resources=(RequestResource(list, open_store),),
    ).build()

    @app.route(PAGE)
    def page(request, store: list):
        if request.method == "HEAD":
            return "ready"

        async def stream():
            assert not get_user().is_authenticated
            assert events[-1] == ("open", store[0])
            yield store[0]

        return EventStream(stream())

    async with TestClient(app) as client:
        url = "/docs/open/reader"
        head = await client.request("HEAD", url, headers=MEMBER)
        assert head.status == 200
        assert head.header("set-cookie") is None
        result = await client.sse(url, headers=MEMBER, timeout=2)
        assert [event.data for event in result.events] == ["tenant-open"]
        assert not result.headers.get("set-cookie")
        assert (await client.get("/docs/club/reader", headers=MEMBER)).status == 403
    assert events == [("open", "tenant-open"), ("close", "tenant-open")] * 2


async def test_explicit_head_and_rewrites_do_not_inherit_guest_access():
    app = profile(guest_routes={("GET", THREAD)}).build()

    @app.route(THREAD)
    def thread():
        return "read"

    @app.route(THREAD, methods=["HEAD"])
    def metadata():
        return "private metadata"

    @app.route("/admin")
    def admin():
        pytest.fail("guest handler must not be able to reach admin")

    async def redirect(request, next):
        return await next(replace(request, path="/admin"))

    app.add_middleware(redirect)
    async with TestClient(app) as client:
        url = "/c/open/threads/1"
        assert (await client.request("HEAD", url, headers=HOST)).status == 401
        assert (await client.get(url, headers=HOST)).status == 403


@pytest.mark.parametrize(
    "options",
    [
        {"guest_routes": {("POST", THREAD)}},
        {"stateless_routes": {("DELETE", PAGE)}},
        {"stateless_routes": {("GET", PAGE)}, "guest_routes": {("GET", PAGE)}},
        {"guest_routes": {("GET", "/")}, "public_routes": {("GET", "/")}},
        {"guest_routes": {("GET", "/missing")}},
        {"stateless_routes": {("GET", "/_frag/{path:path}")}},
        {"auth": None},
        {"auth": None, "stateless_routes": {("GET", PAGE)}},
    ],
)
def test_bad_read_policies_fail_before_serving(options):
    def build_and_freeze():
        app = profile(**options).build()
        app.route(PAGE)(lambda: "read")
        app.route("/private")(lambda: "private")
        app.freeze()

    with pytest.raises(ConfigurationError):
        build_and_freeze()


def test_stateless_only_profile_cannot_add_session_or_auth_middleware():
    from chirp.middleware.auth import AuthMiddleware
    from chirp.middleware.sessions import SessionConfig, SessionMiddleware

    for middleware in (
        AuthMiddleware(AuthConfig(verify_token=verify)),
        SessionMiddleware(SessionConfig(secret_key="test-session-key")),
    ):
        app = profile(auth=None, stateless_routes={("GET", PAGE)}).build()
        app.route(PAGE)(lambda: "read")
        app.add_middleware(middleware)
        with pytest.raises(ConfigurationError, match="stateless"):
            app.freeze()


async def test_write_on_guest_page_needs_both_csrf_and_authenticated_membership():
    app = profile(guest_routes={("GET", THREAD)}).build()
    writes = []

    @app.route(THREAD)
    def form():
        return get_csrf_token()

    @app.route(THREAD, methods=["POST"])
    def write(request, tenant: Tenant):
        writes.append((tenant.id, request.user.id))
        return "saved"

    async with TestClient(app) as client:
        url = "/c/open/threads/1"
        form_response = await client.get(url, headers=HOST)
        csrf = {
            "cookie": form_response.header("set-cookie").split(";", 1)[0],
            "x-csrf-token": form_response.text,
        }
        assert (await client.post(url, headers={**HOST, **csrf})).status == 401
        assert (await client.post(url, headers=MEMBER)).status == 403
        assert not writes
        assert (await client.post(url, headers={**MEMBER, **csrf})).text == "saved"
        assert writes == [("tenant-open", "member")]
