"""Tests for chirp.app — App lifecycle, registration, and ASGI entry."""

import pytest

from chirp import App
from chirp.config import AppConfig


class TestAppFreeze:
    def test_freeze_compiles_router(self) -> None:
        app = App()

        @app.route("/")
        def index():
            return "hello"

        app._ensure_frozen()
        assert app._frozen is True
        assert app._router is not None

    def test_freeze_marks_contracts_ready(self) -> None:
        app = App()

        @app.route("/")
        def index():
            return "ok"

        app._ensure_frozen()
        assert app._runtime_state.contracts_ready is True

    def test_debug_checks_run_after_runtime_published(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from chirp.contracts.types import CheckResult
        from chirp.templating.fragment_target_registry import FragmentTargetRegistry

        app = App(config=AppConfig(debug=True))

        @app.route("/")
        def index():
            return "ok"

        seen = {"called": False}

        def fake_check(app_obj: App, **_: object) -> tuple[CheckResult, FragmentTargetRegistry]:
            seen["called"] = True
            assert app_obj._router is not None
            assert app_obj._runtime_state.contracts_ready is True
            return CheckResult(), FragmentTargetRegistry()

        monkeypatch.setattr("chirp.contracts.checker.check_with_fragment_targets", fake_check)
        app._ensure_frozen()
        assert seen["called"] is True

    def test_debug_fail_fast_still_exits(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from chirp.contracts.types import CheckResult, ContractIssue, Severity
        from chirp.templating.fragment_target_registry import FragmentTargetRegistry

        app = App(config=AppConfig(debug=True))

        @app.route("/")
        def index():
            return "ok"

        def fake_check(_: App, **__: object) -> tuple[CheckResult, FragmentTargetRegistry]:
            return CheckResult(
                issues=[
                    ContractIssue(
                        severity=Severity.ERROR,
                        category="setup",
                        message="boom",
                    )
                ]
            ), FragmentTargetRegistry()

        monkeypatch.setattr("chirp.contracts.checker.check_with_fragment_targets", fake_check)
        with pytest.raises(SystemExit):
            app._ensure_frozen()

    def test_cannot_add_routes_after_freeze(self) -> None:
        app = App()
        app._ensure_frozen()

        with pytest.raises(RuntimeError, match="Cannot modify"):

            @app.route("/")
            def index():
                return "hello"

    def test_cannot_add_middleware_after_freeze(self) -> None:
        app = App()
        app._ensure_frozen()

        async def mw(request, next):
            return await next(request)

        with pytest.raises(RuntimeError, match="Cannot modify"):
            app.add_middleware(mw)

    def test_double_freeze_is_safe(self) -> None:
        app = App()
        app._ensure_frozen()
        app._ensure_frozen()  # Should not raise
        assert app._frozen is True


async def test_failed_debug_freeze_excludes_all_startup_and_ingress(tmp_path):
    from pounce.sync_protocol import RawRequest

    from chirp.contracts import ContractIssue, Severity
    from chirp.testing import TestClient

    app = App(AppConfig(debug=True, template_dir=str(tmp_path)))
    calls = []

    @app.register_contract_check
    def fail(snapshot, result):
        result.issues.append(ContractIssue(Severity.ERROR, "setup", "fixture failed"))

    @app.route("/")
    def home():
        calls.append("http")
        return "ok"

    app.on_startup(lambda: calls.append("startup"))
    app.on_worker_startup(lambda: calls.append("worker"))
    app.on_worker_shutdown(lambda: calls.append("shutdown"))

    errors = []
    for _ in range(2):
        with pytest.raises(SystemExit) as error:
            app.freeze()
        errors.append(error.value)
    assert errors[0].code == errors[1].code == 1
    assert errors[0] is not errors[1]

    async def receive():
        return {"type": "lifespan.startup"}

    async def send(message):
        calls.append(message["type"])

    for kind in ("lifespan", "pounce.worker.startup"):
        with pytest.raises(SystemExit):
            await app({"type": kind}, receive, send)
    with pytest.raises(SystemExit):
        await TestClient(app).get("/")
    raw = RawRequest(b"GET", b"/", b"", (), b"", ("localhost", 80), ("localhost", 80), b"1.1")
    with pytest.raises(SystemExit):
        app.handle_sync(raw)
    assert calls == []
    await app({"type": "pounce.worker.shutdown"}, receive, send)
    assert calls == ["shutdown"]


@pytest.fixture
def alpine_without_runtime(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    ui = ModuleType("chirp_ui")
    monkeypatch.setattr(
        ui,
        "check_alpine_runtime",
        lambda html: (
            SimpleNamespace(factories_used=("menu",), ok=False, problems=(), missing=("menu",))
            if html.startswith("interactive")
            else SimpleNamespace(factories_used=())
        ),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "chirp_ui", ui)


@pytest.mark.timeout(10)
async def test_debug_probe_uses_one_bounded_lifespan_before_rejecting_ingress(
    tmp_path, alpine_without_runtime, capsys
):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import ContextVar, copy_context

    from chirp import Response
    from chirp.testing import TestClient

    page = ContextVar("validation_page", default="offline")

    completed_scopes = []

    class WrappedApp(App):
        async def __call__(self, scope, receive, send):
            protected = scope["type"] == "pounce.worker.startup" or scope.get("path") == "/"
            if protected:
                with pytest.raises(RuntimeError, match="Cannot re-enter"):
                    await asyncio.create_task(super().__call__(dict(scope), receive, send))
                changed_target = (
                    {"worker_id": 1}
                    if scope["type"] == "pounce.worker.startup"
                    else {"path": "/other", "raw_path": b"/other"}
                )
                with pytest.raises(RuntimeError, match="Cannot re-enter"):
                    await super().__call__({**scope, **changed_target}, receive, send)
            with page.set("interactive"):
                await super().__call__(dict(scope), receive, send)
            if protected:
                with pytest.raises(RuntimeError, match="Cannot re-enter"):
                    await super().__call__(dict(scope), receive, send)
            completed_scopes.append(scope["type"])

    app = WrappedApp(AppConfig(debug=True, template_dir=str(tmp_path)))
    app.set_contract_check_data("chirpui_components", ("menu",))
    calls = []
    resources = set()
    copied = []
    checking = threading.Event()
    entering = threading.Event()

    def start(resource):
        calls.append("start " + resource)
        resources.add(resource)

    def close(resource):
        calls.append("close " + resource)
        resources.remove(resource)

    app.on_startup(lambda: start("app"))
    app.on_worker_startup(lambda: start("worker"))
    app.on_worker_shutdown(lambda: close("worker"))
    app.on_shutdown(lambda: close("app"))

    @app.route("/", name="home")
    async def index():
        calls.append("probe")
        if resources != {"app", "worker"}:
            return Response(status=503)
        assert app.url_for("home") == "/"
        assert not app._mutable_state.ready
        checking.set()
        assert entering.wait(2)
        copied.append(copy_context())
        with pytest.raises(RuntimeError, match="Cannot re-enter"):
            await TestClient(app).get("/other")
        with pytest.raises(RuntimeError, match="Cannot re-enter"):
            await asyncio.create_task(TestClient(app).get("/other"))
        with pytest.raises(RuntimeError, match="Cannot re-enter"):
            await asyncio.to_thread(app.freeze)
        with pytest.raises(RuntimeError, match="Cannot re-enter"):
            await app._handle_worker_startup()
        return page.get()

    @app.route("/other")
    def other():
        calls.append("other")
        return "outside"

    def competing_client():
        assert checking.wait(2)
        entering.set()

        async def visit():
            async with TestClient(app) as client:
                await client.get("/other")

        asyncio.run(visit())

    with ThreadPoolExecutor(max_workers=1) as workers:
        contender = workers.submit(competing_client)
        with pytest.raises(SystemExit) as error:
            app.freeze()
        assert error.value.code == 1
        with pytest.raises(SystemExit) as blocked:
            contender.result(timeout=2)
        assert blocked.value.code == 1
    with pytest.raises(SystemExit):
        copied[0].run(app.freeze)

    async def rejected_get():
        with pytest.raises(SystemExit):
            await TestClient(app).get("/other")

    await asyncio.create_task(rejected_get(), context=copied[0])
    assert calls == ["start app", "start worker", "probe", "close worker", "close app"]
    assert completed_scopes == ["pounce.worker.startup", "http", "pounce.worker.shutdown"]
    assert not resources
    assert not app._mutable_state.ready
    assert "missing registration script for: menu" in capsys.readouterr().err


async def test_check_of_started_app_preserves_its_resources_and_readiness(
    tmp_path, alpine_without_runtime, capsys
):
    from contextvars import ContextVar

    from chirp.testing import TestClient

    app = App(AppConfig(debug=True, skip_contract_checks=True, template_dir=str(tmp_path)))
    app.set_contract_check_data("chirpui_components", ("menu",))
    calls = []
    resource = ContextVar("page_contents", default="offline")
    app.on_startup(lambda: calls.append("start"))
    app.on_worker_startup(lambda: resource.set("interactive"))
    app.on_shutdown(lambda: calls.append("close"))

    @app.route("/")
    def index():
        calls.append("probe")
        return resource.get()

    async with TestClient(app):
        with pytest.raises(SystemExit):
            app.check()
        assert app._mutable_state.ready
        assert calls == ["start", "probe"]
    assert calls == ["start", "probe", "close"]
    assert "missing registration script for: menu" in capsys.readouterr().out


async def test_explicit_check_of_published_app_probes_with_normal_worker_readiness(
    tmp_path, alpine_without_runtime, capsys
):
    from chirp.testing import TestClient

    app = App(AppConfig(debug=True, skip_contract_checks=True, template_dir=str(tmp_path)))
    app.set_contract_check_data("chirpui_components", ("menu",))
    calls = []
    app.on_startup(lambda: calls.append("start"))
    app.on_shutdown(lambda: calls.append("close"))

    @app.route("/")
    async def index():
        status = (await TestClient(app).get("/ready")).status
        calls.append(status)
        return "interactive" if status == 200 else "offline"

    with pytest.raises(SystemExit):
        app.check()
    assert calls == ["start", 200, "close"]
    assert not app._mutable_state.ready
    assert "missing registration script for: menu" in capsys.readouterr().out
