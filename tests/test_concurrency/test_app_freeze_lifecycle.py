"""Concurrency tests for app freeze lifecycle publication."""

import threading

import pytest

from chirp import App

from .conftest import STRESS_TIMEOUT, ThreadStressResult, run_threads_synchronized


class _CountingDomain:
    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def register(self, app: App) -> None:
        with self._lock:
            self.calls += 1


class TestAppFreezeLifecycle:
    def test_concurrent_freeze_publishes_runtime_once(self) -> None:
        app = App()
        domain = _CountingDomain()
        app.register_domain(domain)

        @app.route("/", name="home")
        def home():
            return "ok"

        def worker(_idx: int, barrier: threading.Barrier, result: ThreadStressResult) -> None:
            barrier.wait()
            try:
                app.freeze()
                result.record(app.url_for("home"))
            except Exception as exc:
                result.record_error(exc)

        result = run_threads_synchronized(40, worker, timeout=STRESS_TIMEOUT)

        assert not result.errors
        assert result.results == ["/"] * 40
        assert domain.calls == 1

    @pytest.mark.issue(509)
    def test_concurrent_freeze_publishes_one_immutable_program(self) -> None:
        app = App()

        @app.route("/", name="home")
        def home():
            return "ok"

        def worker(_idx: int, barrier: threading.Barrier, result: ThreadStressResult) -> None:
            barrier.wait()
            try:
                app.freeze()
                program = app._runtime_state.hypermedia_program
                result.record(id(program))
            except Exception as exc:
                result.record_error(exc)

        result = run_threads_synchronized(40, worker, timeout=STRESS_TIMEOUT)

        assert not result.errors
        assert len(set(result.results)) == 1
        assert app._runtime_state.hypermedia_program is not None

    def test_freeze_setup_apis_reject_threaded_post_freeze_mutation(self) -> None:
        app = App()
        app.freeze()

        def worker(idx: int, barrier: threading.Barrier, result: ThreadStressResult) -> None:
            barrier.wait()
            try:
                if idx % 2 == 0:
                    app.freeze_exclude(f"/late/{idx}")
                else:

                    @app.freeze_params(f"/late/{idx}/{{id}}")
                    def params():
                        return [{"id": "1"}]
            except RuntimeError as exc:
                result.record(str(exc))
            except Exception as exc:
                result.record_error(exc)

        result = run_threads_synchronized(20, worker, timeout=STRESS_TIMEOUT)

        assert not result.errors
        assert len(result.results) == 20
        assert all("Cannot modify the app" in message for message in result.results)
        assert not app._mutable_state.freeze_exclude
        assert not app._mutable_state.freeze_param_providers


@pytest.mark.parametrize("failing", [False, True])
def test_first_request_and_concurrent_freeze_wait_for_debug_validation(tmp_path, failing):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from chirp import AppConfig
    from chirp.contracts import ContractIssue, Severity
    from chirp.testing import TestClient

    app = App(AppConfig(template_dir=str(tmp_path), debug=True))
    checking = threading.Event()
    finish = threading.Event()
    entering = threading.Barrier(3, timeout=STRESS_TIMEOUT)
    calls = []

    @app.route("/", name="home")
    def home():
        calls.append("handler")
        return "ok"

    @app.register_contract_check
    def check(snapshot, result):
        assert app.url_for("home") == "/"
        calls.append("check")
        checking.set()
        assert finish.wait(STRESS_TIMEOUT)
        if failing:
            result.issues.append(ContractIssue(Severity.ERROR, "setup", "fixture failed"))

    def competing_freeze():
        entering.wait()
        app.freeze()

    def first_request():
        entering.wait()
        return asyncio.run(TestClient(app).get("/")).text

    with ThreadPoolExecutor(max_workers=3) as workers:
        owner = workers.submit(app.freeze)
        try:
            assert checking.wait(STRESS_TIMEOUT)
            contender = workers.submit(competing_freeze)
            request = workers.submit(first_request)
            entering.wait()
            with pytest.raises(TimeoutError):
                request.result(timeout=0.05)
            assert not contender.done()
            assert calls == ["check"]
        finally:
            finish.set()
        if failing:
            for future in (owner, contender, request):
                with pytest.raises(SystemExit) as error:
                    future.result(timeout=STRESS_TIMEOUT)
                assert error.value.code == 1
            assert calls == ["check"]
            with pytest.raises(SystemExit) as retry:
                app.freeze()
            assert retry.value.code == 1
        else:
            owner.result(timeout=STRESS_TIMEOUT)
            contender.result(timeout=STRESS_TIMEOUT)
            assert request.result(timeout=STRESS_TIMEOUT).startswith("ok")
            assert calls == ["check", "handler"]
