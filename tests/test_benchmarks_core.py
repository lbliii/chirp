"""Smoke tests for the core benchmark harness."""

import importlib.util
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_CORE_PATH = _ROOT / "benchmarks" / "core.py"
_RUN_PATH = _ROOT / "benchmarks" / "run.py"
_WORKLOADS_PATH = _ROOT / "benchmarks" / "apps" / "workloads.py"
_BASELINE_PATH = (
    _ROOT / "benchmarks" / "results" / "networked-2026-07-08-cpython-3.14t-macos-arm64.json"
)
# FastHTML 0.14.11 moved fastlite (→ apswutils → APSW) to its [dev] extra.
_FASTHTML_FLOOR_WITHOUT_APSW = "python-fasthtml>=0.14.11"
_YANKED_APSW = "3.53.3.0"
_SPEC = importlib.util.spec_from_file_location("benchmarks.core", _CORE_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
_CORE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_CORE)
_RUN_SPEC = importlib.util.spec_from_file_location("benchmarks.run", _RUN_PATH)
assert _RUN_SPEC is not None
assert _RUN_SPEC.loader is not None
_RUN = importlib.util.module_from_spec(_RUN_SPEC)
_RUN_SPEC.loader.exec_module(_RUN)
_WORKLOADS_SPEC = importlib.util.spec_from_file_location(
    "benchmarks.apps.workloads",
    _WORKLOADS_PATH,
)
assert _WORKLOADS_SPEC is not None
assert _WORKLOADS_SPEC.loader is not None
_WORKLOADS = importlib.util.module_from_spec(_WORKLOADS_SPEC)
_WORKLOADS_SPEC.loader.exec_module(_WORKLOADS)


def test_core_benchmark_imports_in_a_clean_process() -> None:
    """The release benchmark must not depend on pytest's import order."""
    subprocess.run(
        [sys.executable, "-c", "from chirp.server.negotiation import negotiate"],
        cwd=_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.issue(907)
def test_benchmark_extra_does_not_resolve_yanked_apsw() -> None:
    """Receipt: benchmark → fasthtml floor drops the yanked APSW chain (#907)."""
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    runtime = project["project"]["dependencies"]
    benchmark = project["project"]["optional-dependencies"]["benchmark"]
    fasthtml = next(dep for dep in benchmark if dep.startswith("python-fasthtml"))

    assert fasthtml == _FASTHTML_FLOOR_WITHOUT_APSW
    assert not any("apsw" in dep.lower() for dep in runtime)
    assert not any("apsw" in dep.lower() for dep in benchmark)
    assert _YANKED_APSW not in fasthtml

    readme = (_ROOT / "benchmarks" / "README.md").read_text(encoding="utf-8")
    assert "Dependency receipt (#907)" in readme
    assert "apsw==3.53.3.0" in readme
    assert "python-fasthtml>=0.14.11" in readme


@pytest.mark.asyncio
async def test_core_benchmarks_return_reproducible_json_shape(tmp_path: Path) -> None:
    report = await _CORE.run_core_benchmarks(iterations=2, route_count=2)

    assert report["schema_version"] == 1
    assert report["suite"] == "chirp-core"
    assert report["config"]["iterations"] == 2
    assert report["environment"]["python"]["version"]

    workloads = {item["name"]: item for item in report["workloads"]}
    assert set(workloads) == {
        "template_render",
        "fragment_render",
        "oob_serialization",
        "suspense_first_chunk",
        "sse_fanout",
        "filesystem_route_dispatch",
    }
    for workload in workloads.values():
        assert workload["iterations"] == 2
        assert workload["avg_us"] >= 0
        assert workload["p50_us"] >= 0
        assert workload["p99_us"] >= 0

    assert (
        workloads["sse_fanout"]["events_delivered"]
        == workloads["sse_fanout"]["expected_deliveries"]
    )

    output = tmp_path / "core.json"
    _CORE.write_report(report, output)
    assert output.read_text(encoding="utf-8").startswith("{\n")


def test_networked_benchmarks_include_full_workload_matrix() -> None:
    assert _RUN.NETWORKED_WORKLOADS == (
        ("json", "/json"),
        ("cpu", "/cpu"),
        ("db", "/db"),
        ("template", "/template"),
    )


def test_networked_benchmarks_include_full_framework_matrix() -> None:
    assert _RUN.DEFAULT_TARGETS == [
        "chirp",
        "fasthtml",
        "fastapi",
        "flask",
        "starlette",
        "litestar",
    ]
    assert set(_RUN.DEFAULT_TARGETS).issubset(_RUN.ALL_FRAMEWORKS)


@pytest.mark.issue(621)
def test_fasthtml_benchmark_uses_native_ft_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fasthtml")
    monkeypatch.syspath_prepend(str(_CORE_PATH.parents[1]))
    from starlette.testclient import TestClient

    from benchmarks.apps.fasthtml_app import app

    with TestClient(app) as client:
        json_response = client.get("/json")
        template_response = client.get("/template")

    assert json_response.json() == {"message": "hello", "count": 42}
    assert template_response.status_code == 200
    assert template_response.text.startswith("<main>")
    assert "Benchmark Items" in template_response.text
    assert template_response.text.count("<li>") == 20


def test_networked_benchmarks_record_python_gil_mode() -> None:
    metadata = _RUN.python_runtime_metadata()

    assert metadata["version"]
    assert metadata["implementation"]
    assert metadata["cache_tag"]
    assert isinstance(metadata["gil_enabled"], bool)
    assert metadata["free_threaded"] is (not metadata["gil_enabled"])
    assert "GIL" in _RUN.python_runtime_label()


@pytest.mark.issue(621)
def test_networked_report_is_versioned_and_preserves_failures(tmp_path: Path) -> None:
    results = [
        _RUN.BenchResult(
            framework="chirp",
            workload="json",
            ok=9,
            failed=1,
            total=10,
            req_per_sec=123.45,
            avg_ms=8.0,
            p50_ms=7.0,
            p99_ms=20.0,
            rounds=3,
        )
    ]

    report = _RUN.build_network_report(
        results,
        targets=["chirp"],
        concurrency=10,
        client_strategy="shared-limits",
    )
    output = tmp_path / "network.json"
    _RUN.write_network_report(report, output)
    written = json.loads(output.read_text(encoding="utf-8"))

    assert written["schema_version"] == 1
    assert written["suite"] == "chirp-networked-framework-comparison"
    assert written["config"]["concurrency"] == 10
    assert written["results"][0]["failed"] == 1
    assert written["environment"]["packages"]["bengal-chirp"]


@pytest.mark.issue(621)
def test_networked_readme_table_is_generated_from_report(tmp_path: Path) -> None:
    report = {
        "captured_at": "2026-07-08T00:00:00+00:00",
        "environment": {
            "machine": "test-machine",
            "python": {
                "implementation": "CPython",
                "version": "3.14.0",
                "free_threaded": True,
            },
        },
        "config": {
            "requests_per_round": 10,
            "rounds": 3,
            "concurrency": 2,
            "workers": 1,
            "client_strategy": "shared-limits",
            "targets": ["chirp"],
            "workloads": ["json", "cpu", "db", "template"],
        },
        "results": [
            {
                "framework": "chirp",
                "workload": workload,
                "failed": 1 if workload == "db" else 0,
                "req_per_sec": 100.0,
                "p50_ms": 5.0,
            }
            for workload in ("json", "cpu", "db", "template")
        ],
    }
    readme = tmp_path / "README.md"
    readme.write_text(
        f"before\n{_RUN.README_BASELINE_START}\nold\n{_RUN.README_BASELINE_END}\nafter\n",
        encoding="utf-8",
    )

    table = _RUN.render_baseline_table(report, artifact_link="results/network.json")
    _RUN.update_readme_baseline(readme, table)
    updated = readme.read_text(encoding="utf-8")

    assert "| chirp | 100.0 (5.0 ms)" in updated
    assert "| 1 |" in updated
    assert "[Full artifact](results/network.json)" in updated
    assert "old" not in updated


@pytest.mark.issue(621)
def test_committed_networked_baseline_is_complete_and_generates_readme() -> None:
    report = json.loads(_BASELINE_PATH.read_text(encoding="utf-8"))
    readme = (_BASELINE_PATH.parent.parent / "README.md").read_text(encoding="utf-8")
    artifact_link = f"results/{_BASELINE_PATH.name}"
    generated = _RUN.render_baseline_table(report, artifact_link=artifact_link)

    assert report["schema_version"] == 1
    assert report["source"]["dirty"] is False
    assert len(report["results"]) == 24
    assert {item["framework"] for item in report["results"]} == set(_RUN.DEFAULT_TARGETS)
    assert {item["workload"] for item in report["results"]} == {
        workload for workload, _path in _RUN.NETWORKED_WORKLOADS
    }
    assert all(item["ok"] + item["failed"] == item["total"] for item in report["results"])
    assert all(item["rounds"] == 3 for item in report["results"])
    assert f"{_RUN.README_BASELINE_START}\n{generated}\n{_RUN.README_BASELINE_END}" in readme


def test_networked_db_workload_returns_stable_rows() -> None:
    rows = _WORKLOADS.fetch_db_rows()

    assert len(rows) == _WORKLOADS.DB_QUERY_LIMIT
    assert rows[0] == {"id": 100, "name": "Row 100", "score": 700}
    assert rows[-1]["score"] < rows[0]["score"]


def _dispatch_from_worker(synthetic_fused: bool) -> tuple[int, str, str, int]:
    """Exercise one delivery in a child with its own App and invocation count."""
    import asyncio
    from unittest.mock import patch

    from pounce.sync_protocol import RawRequest

    from benchmarks.apps.chirp_app import ObservedApp
    from chirp import App, AppConfig
    from chirp.server.sync_handler import handle_sync
    from chirp.testing import TestClient

    app = ObservedApp(AppConfig(allowed_hosts=("testclient",)))
    calls = 0

    @app.route("/")
    def counted() -> str:
        nonlocal calls
        calls += 1
        return "counted"

    app.freeze()
    raw = RawRequest(
        method=b"GET",
        path=b"/",
        query_string=b"",
        headers=((b"host", b"testclient"),),
        body=b"",
        client=("127.0.0.1", 1),
        server=("testclient", 80),
        http_version="1.1",
    )
    if synthetic_fused:
        # A controlled, middleware-free router exercises a genuine raw response.
        # The configured benchmark app always retains its production middleware.
        def synthetic(self, raw):
            return handle_sync(raw, self._router, (), None)

        with patch.object(App, "handle_sync", synthetic):
            response = app.handle_sync(raw)
        return (
            response.status,
            dict(response.headers)[b"x-chirp-bench-path"].decode(),
            response.body.decode(),
            calls,
        )

    assert app.handle_sync(raw) is None
    assert calls == 0

    async def through_asgi():
        async with TestClient(app) as client:
            denied = await client.get("/", headers={"host": "other.test"})
            assert denied.status == 400
            assert calls == 0
            asset = await client.get("/_chirp/handoff.js", headers={"host": "testclient"})
            assert asset.status == 200
            assert calls == 0
            return await client.get("/", headers={"host": "testclient"})

    response = asyncio.run(through_asgi())
    return response.status, dict(response.headers)["x-chirp-bench-path"], response.text, calls


def test_benchmark_attributes_each_worker_response_and_calls_handler_once():
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    with ProcessPoolExecutor(2, mp_context=get_context("spawn")) as workers:
        results = list(workers.map(_dispatch_from_worker, (False, True)))
    assert results == [(200, "asgi", "counted", 1), (200, "fused", "counted", 1)]


@pytest.mark.parametrize("strategy", ["per-request", "shared-limits"])
def test_dispatch_counted_only_for_measured_attempts(strategy, monkeypatch):
    import httpx

    client_class = httpx.Client
    responses = iter(["asgi"] * 4 + ["fused", "asgi", None])

    def handle(request):
        path = next(responses)
        headers = {"x-chirp-bench-path": path} if path else {}
        return httpx.Response(200, headers=headers, text="ok")

    def make_client(**options):
        return client_class(transport=httpx.MockTransport(handle), **options)

    monkeypatch.setattr(httpx, "Client", make_client)
    monkeypatch.setattr(_RUN.time, "sleep", lambda _seconds: None)
    assert _RUN.wait_for_server("http://bench/json")
    _RUN.warmup_endpoint("http://bench/json", attempts=1)
    result = _RUN.run_load_test(
        "http://bench/json", 3, 1, client_strategy=strategy, observe_dispatch=True
    )
    assert result.ok == 3
    assert result.dispatch_rounds == ({"asgi": 1, "fused": 1, "unattributed": 1},)
    assert result.observed_dispatch == "asgi+fused+unattributed"
    result = _RUN.aggregate_rounds([result, result])
    assert len(result.dispatch_rounds) == result.rounds == 2


@pytest.mark.parametrize("strategy", ["per-request", "shared-limits"])
@pytest.mark.parametrize("delivered", [False, True])
def test_measured_request_latency_is_in_milliseconds(strategy, delivered, monkeypatch):
    from types import SimpleNamespace

    import httpx

    client_class = httpx.Client

    def handle(request):
        if delivered:
            return httpx.Response(200)
        raise httpx.ConnectError("benchmark failure control", request=request)

    times = iter([1.0, 2.0, 2.125, 3.0])
    monkeypatch.setattr(_RUN, "time", SimpleNamespace(perf_counter=lambda: next(times)))
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client_class(transport=httpx.MockTransport(handle), **kw)
    )
    result = _RUN.run_load_test("http://bench/json", 1, 1, client_strategy=strategy)
    assert result.avg_ms == result.p50_ms == result.p99_ms == 125
    assert result.ok == int(delivered)
