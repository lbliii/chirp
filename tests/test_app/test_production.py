"""Production assembly through the real ASGI dispatcher and app lifespan."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from contextvars import Context
from dataclasses import dataclass, replace

import pytest

from chirp import App, AppConfig
from chirp.data.database import Database, get_db
from chirp.errors import ConfigurationError
from chirp.middleware.auth import AuthConfig
from chirp.middleware.security_headers import SecurityHeadersMiddleware
from chirp.production import ProductionProfile, RequestResource, Tenant
from chirp.realtime.events import EventStream
from chirp.testing import TestClient

HOST = {"host": "app.example"}
ALICE = {**HOST, "authorization": "Bearer alice"}


@dataclass(frozen=True)
class User:
    id: str
    is_authenticated: bool = True


async def verify(token):
    return User(token) if token in {"alice", "bob", "outsider"} else None


async def membership(request):
    return {"alice": "east", "bob": "west"}.get(request.user.id)


def profile(**kwargs):
    return ProductionProfile(
        config=AppConfig(
            env="production", secret_key="test-only-secret", allowed_hosts=("app.example",)
        ),
        auth=AuthConfig(verify_token=verify),
        resolve_tenant=membership,
        **kwargs,
    )


@dataclass
class Store:
    tenant: Tenant
    closed: bool = False


async def test_protected_by_default_with_exact_public_exceptions():
    opened = []

    @contextmanager
    def store(request, tenant):
        opened.append(tenant)
        yield Store(tenant)

    app = profile(
        resources=(RequestResource(Store, store),),
        public_routes=frozenset({("GET", "/login")}),
    ).build()

    @app.route("/login")
    def login():
        return "login"

    @app.route("/login", methods=["POST"])
    def submit():
        return "accepted"

    @app.route("/account")
    def account(tenant: Tenant, store: Store, again: Store):
        assert store is again
        assert store.tenant is tenant
        return tenant.id

    async with TestClient(app) as client:
        assert (await client.get("/login", headers=HOST)).text == "login"
        assert (await client.post("/login", headers=HOST)).status == 403
        assert (await client.get("/account", headers={"host": "other.example"})).status == 400
        assert (await client.get("/account", headers=HOST)).status == 401
        denied = await client.get("/account", headers={**HOST, "authorization": "Bearer outsider"})
        assert denied.status == 403
        assert not opened
        result = await client.get("/account", headers={**ALICE, "x-tenant": "west"})
        assert result.text == "east"
        assert opened == [Tenant("east")]


async def test_concurrent_streams_keep_distinct_live_resources():
    barrier = asyncio.Barrier(2)
    stores = []

    @asynccontextmanager
    async def store(request, tenant):
        current = Store(tenant)
        stores.append(current)
        try:
            yield current
        finally:
            current.closed = True

    app = profile(resources=(RequestResource(Store, store),)).build()

    @app.route("/stream")
    async def stream(tenant: Tenant, store: Store):
        async def chunks():
            yield tenant.id
            await asyncio.wait_for(barrier.wait(), timeout=3)
            assert not store.closed
            yield store.tenant.id

        return EventStream(chunks())

    async with TestClient(app) as client:
        alice, bob = await asyncio.gather(
            client.sse("/stream", headers=ALICE),
            client.sse("/stream", headers={**HOST, "authorization": "Bearer bob"}),
        )
        assert [event.data for event in alice.events] == ["east", "east"]
        assert [event.data for event in bob.events] == ["west", "west"]
        assert len(stores) == 2
        assert all(store.closed for store in stores)


@pytest.mark.parametrize("cancel", [False, True])
async def test_cleanup_after_last_send_or_cancellation(cancel):
    events = []

    @asynccontextmanager
    async def store(request, tenant):
        events.append("open")
        try:
            yield Store(tenant)
        finally:
            await asyncio.sleep(0)
            events.append("close")

    app = profile(resources=(RequestResource(Store, store),)).build()

    @app.route("/")
    def home(store: Store):
        return store.tenant.id

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(message):
        if message["type"] == "http.response.body":
            events.append("send")
            if cancel:
                raise asyncio.CancelledError

    scope = {
        "type": "http",
        "path": "/",
        "method": "GET",
        "headers": [(k.encode(), v.encode()) for k, v in ALICE.items()],
    }
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await app(scope, receive, send)
    else:
        await app(scope, receive, send)
    assert events == ["open", "send", "close"]


@pytest.mark.parametrize("fail_open", [False, True])
async def test_cleanup_after_partial_acquisition_or_handler_error(fail_open):
    events = []

    @contextmanager
    def store(request, tenant):
        try:
            yield Store(tenant)
        finally:
            events.append("store")

    @asynccontextmanager
    async def audit(request, tenant):
        if fail_open:
            raise RuntimeError("audit unavailable")
        try:
            yield []
        finally:
            events.append("audit")

    app = profile(resources=(RequestResource(Store, store), RequestResource(list, audit))).build()

    @app.route("/")
    def broken():
        raise RuntimeError("route unavailable")

    async with TestClient(app) as client:
        assert (await client.get("/", headers=ALICE)).status == 500
    assert events == (["store"] if fail_open else ["audit", "store"])


async def test_database_and_shutdown_hooks_share_the_app_lifecycle():
    events = []
    db = Database("sqlite:///:memory:")

    async def startup():
        await get_db().execute("CREATE TABLE items (id INTEGER)")
        events.append("started")

    async def shutdown():
        events.append(await get_db().fetch_val("SELECT count(*) FROM items"))

    app = profile(db=db, startup=(startup,), shutdown=(shutdown,)).build()

    @app.route("/")
    async def home():
        await get_db().execute("INSERT INTO items VALUES (1)")
        return "added"

    async with TestClient(app) as client:
        assert events == ["started"]
        # A real ASGI server can run lifespan and requests in sibling tasks.
        result = await asyncio.create_task(client.get("/", headers=ALICE), context=Context())
        assert result.text == "added"
    assert events == ["started", 1]


@pytest.mark.parametrize(
    "changes",
    [
        {"env": "development"},
        {"debug": True},
        {"allowed_hosts": ("*",)},
        {"allowed_hosts": ()},
        {"autoescape": False},
        {"cache_middleware_enabled": True},
    ],
)
def test_unsafe_config_rejected(changes):
    base = profile()
    with pytest.raises(ConfigurationError):
        replace(base, config=replace(base.config, **changes)).build()


def test_invalid_assembly_rejected_before_serving():
    with pytest.raises(ConfigurationError, match="migrations"):
        profile(migrations="migrations").build()
    with pytest.raises(ConfigurationError, match="verify_token"):
        replace(profile(), auth=AuthConfig()).build()
    with pytest.raises(ConfigurationError, match="reserved"):
        profile(resources=(RequestResource(Tenant, Store),)).build()
    with pytest.raises(ConfigurationError, match="Unregistered"):
        profile(public_routes=frozenset({("GET", "/typo")})).build().freeze()
    app = profile().build()
    app.add_middleware(SecurityHeadersMiddleware())
    with pytest.raises(ConfigurationError, match="Duplicate"):
        app.freeze()
    app = profile().build()
    app.provide(Tenant, lambda: Tenant("other"))
    with pytest.raises(ConfigurationError, match="replace"):
        app.freeze()
    with pytest.raises(ConfigurationError, match="production profile"):
        App().mount_app("/child", profile().build())


@pytest.mark.parametrize("path", ["/{tenant}", "/login"])
def test_tenant_must_be_injected_on_protected_route(path):
    public = frozenset({("GET", path)}) if path == "/login" else frozenset()
    app = profile(public_routes=public).build()

    @app.route(path)
    def home(tenant: Tenant):
        return tenant.id

    with pytest.raises(ConfigurationError, match="protected route"):
        app.freeze()


@pytest.mark.parametrize("nonce", [True, False])
async def test_single_csp_and_hsts_owner_with_tls(nonce):
    base = profile()
    config = replace(
        base.config,
        ssl_certfile="server.pem",
        ssl_keyfile="key.pem",
        csp_nonce_enabled=nonce,
    )
    app = replace(base, config=config).build()

    @app.route("/")
    def home():
        return "<p>private</p>"

    async with TestClient(app) as client:
        result = await client.get("/", headers=ALICE)
    policies = [v for k, v in result.headers if k.lower() == "content-security-policy"]
    assert len(policies) == 1
    assert "'nonce-" in policies[0]
    assert app.config.csp_nonce_enabled
    assert config.csp_nonce_enabled is nonce
    assert [v for k, v in result.headers if k.lower() == "strict-transport-security"] == [
        "max-age=63072000; includeSubDomains"
    ]


async def test_signed_browser_session_public_post_still_requires_csrf():
    from chirp.middleware.auth import login
    from chirp.middleware.csrf import get_csrf_token

    base = profile(public_routes=frozenset({("GET", "/login"), ("POST", "/login")}))
    app = replace(base, auth=AuthConfig(load_user=verify)).build()

    @app.route("/login")
    def form():
        return get_csrf_token()

    @app.route("/login", methods=["POST"])
    async def sign_in():
        login(User("alice"))
        return "signed in"

    @app.route("/account")
    def account(tenant: Tenant):
        return tenant.id

    def cookie(response):
        value = next(v for k, v in response.headers if k.lower() == "set-cookie")
        assert "secure" in value.lower()
        return value.split(";", 1)[0]

    async with TestClient(app) as client:
        form_result = await client.get("/login", headers=HOST)
        headers = {**HOST, "cookie": cookie(form_result)}
        assert (await client.post("/login", headers=headers)).status == 403
        signed_in = await client.post(
            "/login", headers={**headers, "x-csrf-token": form_result.text}
        )
        assert signed_in.status == 200
        account_result = await client.get("/account", headers={**HOST, "cookie": cookie(signed_in)})
        assert account_result.text == "east"


@pytest.mark.integration
def test_pounce_migrates_serves_tenant_data_and_drains(tmp_path):
    import threading

    import httpx
    from pounce.config import ServerConfig
    from pounce.server import Server

    (tmp_path / "001_items.sql").write_text("CREATE TABLE items (tenant TEXT, label TEXT);")
    events = []

    async def seed():
        await get_db().execute("INSERT INTO items VALUES ('east', 'apple'), ('west', 'pear')")
        events.append("seed")

    async def shutdown():
        events.append(await get_db().fetch_val("SELECT count(*) FROM items"))

    class Catalog:
        def __init__(self, tenant):
            self.tenant = tenant

        async def item(self):
            return await get_db().fetch_val(
                "SELECT label FROM items WHERE tenant = ?", self.tenant.id
            )

    @asynccontextmanager
    async def catalog(request, tenant):
        try:
            yield Catalog(tenant)
        finally:
            events.append(tenant.id)

    db = Database("sqlite:///:memory:")
    app = profile(
        db=db,
        migrations=str(tmp_path),
        startup=(seed,),
        shutdown=(shutdown,),
        resources=(RequestResource(Catalog, catalog),),
    ).build()
    child = App()

    @child.route("/item")
    async def item(catalog: Catalog):
        return await catalog.item()

    app.mount_app("/shop", child)
    app.freeze()
    server = Server(
        ServerConfig(
            host="127.0.0.1",
            port=0,
            workers=1,
            worker_mode="async",
            health_check_path=None,
            metrics_enabled=False,
        ),
        app,
        sync_app=app,
        quiet=True,
        install_signal_handlers=False,
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        assert server._started_event.wait(5)
        host, port = server.bound_addr
        with httpx.Client(base_url=f"http://{host}:{port}", trust_env=False, timeout=5) as client:
            assert client.get("/shop/item", headers=HOST).status_code == 401
            assert client.get("/shop/item", headers=ALICE).text == "apple"
            bob = {**HOST, "authorization": "Bearer bob", "x-tenant": "east"}
            assert client.get("/shop/item", headers=bob).text == "pear"
    finally:
        server.shutdown()
        thread.join(5)
    assert not thread.is_alive()
    assert events == ["seed", "east", "west", 2]
    assert not db._initialized


async def test_public_exceptions_cannot_change_after_freeze():
    exceptions = set()
    app = profile(public_routes=exceptions).build()

    @app.route("/private")
    def home():
        return "private"

    app.freeze()
    exceptions.add(("GET", "/private"))
    with pytest.raises(ConfigurationError, match="Rebuild"):
        app.bind_config(replace(app.config, debug=True))
    async with TestClient(app) as client:
        assert (await client.get("/private", headers=HOST)).status == 401


def test_reject_middleware_that_can_bypass_profile():
    app = profile().build()
    app.add_middleware(SecurityHeadersMiddleware(), priority=-1)
    with pytest.raises(ConfigurationError, match="precede"):
        app.freeze()


@pytest.mark.parametrize("phase", ["startup", "shutdown"])
async def test_database_released_on_hook_failure(phase):
    db = Database("sqlite:///:memory:")

    async def broken():
        assert get_db() is db
        raise RuntimeError(f"failed {phase}")

    app = profile(db=db, **{phase: (broken,)}).build()
    with pytest.raises(RuntimeError, match=f"failed {phase}"):
        async with TestClient(app):
            assert phase == "shutdown"
    assert not db._initialized
    assert not app._mutable_state.ready


async def test_disconnected_event_stream_releases_resource():
    events = []

    @asynccontextmanager
    async def store(request, tenant):
        try:
            yield Store(tenant)
        finally:
            await asyncio.sleep(0)
            events.append("released")

    app = profile(resources=(RequestResource(Store, store),)).build()

    @app.route("/stream")
    async def stream(store: Store):
        async def chunks():
            try:
                yield store.tenant.id
                await asyncio.Event().wait()
            finally:
                events.append("disconnected")

        return EventStream(chunks())

    async with TestClient(app) as client:
        result = await client.sse("/stream", headers=ALICE, max_events=1, timeout=2)
        assert result.events[0].data == "east"
        assert events == ["disconnected", "released"]


def test_profile_passes_deploy_checks_and_identifies_the_tenant_gate(capsys):
    from secrets import token_urlsafe

    base = profile()
    app = replace(base, config=replace(base.config, secret_key=token_urlsafe(40))).build()

    @app.route("/items", methods=["GET", "POST"])
    def items(tenant: Tenant):
        return {"tenant": tenant.id}

    # HSTS behind a proxy and optional password hashing are deployment choices.
    app.check(deploy=True)
    captured = capsys.readouterr()
    assert "TenantMiddleware" in captured.out + captured.err


async def test_drain_releases_only_retiring_streams_and_allows_reconnect():
    closed = []
    released = []

    @asynccontextmanager
    async def store(request, tenant):
        try:
            yield Store(tenant)
        finally:
            released.append(tenant.id)

    base = profile(resources=(RequestResource(Store, store),))
    app = replace(base, config=replace(base.config, sse_close_event="complete")).build()

    @app.route("/events")
    async def events(store: Store):
        async def chunks():
            try:
                yield store.tenant.id
                await asyncio.Event().wait()
            finally:
                closed.append(store.tenant.id)

        return EventStream(chunks())

    async def receive():
        await asyncio.Event().wait()

    async def lifecycle(event, generation):
        async def unexpected(message):
            pytest.fail(f"Unexpected lifecycle output {message}")

        await app(
            {"type": "pounce.worker." + event, "worker_id": 0, "generation": generation},
            receive,
            unexpected,
        )

    async def open_stream(generation, token, *, backpressure=False):
        ready = asyncio.Event()
        frames = []

        async def send(message):
            if message["type"] == "http.response.body":
                frames.append(message)
                ready.set()
                if backpressure and message.get("more_body"):
                    await asyncio.Event().wait()

        scope = {
            "type": "http",
            "path": "/events",
            "method": "GET",
            "headers": [(b"host", b"app.example"), (b"authorization", b"Bearer " + token)],
            "extensions": {"pounce.worker": {"worker_id": 0, "generation": generation}},
        }
        task = asyncio.create_task(app(scope, receive, send))
        await asyncio.wait_for(ready.wait(), 2)
        return task, frames

    await lifecycle("startup", 1)
    await lifecycle("startup", 2)
    # A cancelled client must not cancel the shared drain signal for its peers.
    cancelled, _ = await open_stream(1, b"bob")
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    assert closed == released == ["west"]
    closed.clear()
    released.clear()

    first, outgoing = await open_stream(1, b"alice")
    slow, blocked = await open_stream(1, b"alice", backpressure=True)
    second, incoming = await open_stream(2, b"bob")
    try:
        await lifecycle("draining", 1)
        await lifecycle("draining", 1)
        await asyncio.wait_for(asyncio.gather(first, slow), 1)
        assert not second.done()
        assert closed == released == ["east", "east"]
        assert blocked[-1]["more_body"] is False
        assert b"east" in outgoing[0]["body"]
        assert b"west" in incoming[0]["body"]
        assert outgoing[-1]["more_body"] is False
        assert not any(b"event: complete" in frame["body"] for frame in outgoing)
        await lifecycle("shutdown", 1)
        await lifecycle("draining", 2)
        await asyncio.wait_for(second, 1)
        await lifecycle("shutdown", 2)
        assert closed == released == ["east", "east", "west"]
    finally:
        first.cancel()
        slow.cancel()
        second.cancel()
        await asyncio.gather(first, slow, second, return_exceptions=True)
