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


@pytest.mark.timeout(10)
async def test_debug_validation_can_probe_the_compiled_app_from_another_thread(
    tmp_path, monkeypatch, capsys
):
    import sys
    from types import ModuleType, SimpleNamespace

    # This optional check exercises an actual lifespan + GET through TestClient.
    # Keep the assertion independent of the installed chirp-ui package and assets.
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
    app = App(AppConfig(debug=True, template_dir=str(tmp_path)))
    app.set_contract_check_data("chirpui_components", ("menu",))
    seen = []

    @app.route("/")
    def index():
        seen.append("probe")
        return "interactive"

    with pytest.raises(SystemExit) as error:
        app.freeze()
    assert error.value.code == 1
    assert seen == ["probe"]
    assert "missing registration script for: menu" in capsys.readouterr().err
