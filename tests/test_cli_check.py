"""Tests for chirp.cli._check — ``chirp check`` subcommand."""

import importlib.util
import json
import sys
import types
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from chirp import App, AppConfig
from chirp.cli import main
from chirp.contracts import CheckResult, ContractIssue, Severity
from chirp.templating.fragment_target_registry import (
    FragmentTargetRegistry,
    PageShellContract,
    PageShellTarget,
)


@pytest.fixture
def fake_check(monkeypatch: pytest.MonkeyPatch) -> tuple[MagicMock, CheckResult, App]:
    """Patch the structured contract collector and register a fake app."""
    result = CheckResult(routes_checked=1)
    app = App()
    mod = types.ModuleType("_check_test_app")
    mod.app = app  # type: ignore[attr-defined]
    monkeypatch.setitem(__import__("sys").modules, "_check_test_app", mod)

    mock_collect = MagicMock(return_value=(result, FragmentTargetRegistry()))
    monkeypatch.setattr("chirp.cli._check.collect_check_diagnostics", mock_collect)
    return mock_collect, result, app


class TestChirpCheck:
    @pytest.mark.parametrize(
        ("entry", "debug"),
        [("startup", True), ("app", True), ("cli", True), ("cli", False), ("json", False)],
    )
    def test_fragment_targets_come_from_one_snapshot(self, entry, debug, monkeypatch, capsys):
        app = App(AppConfig(debug=debug))
        app.register_fragment_target("live-only", fragment_block="live_block")
        if entry != "startup":
            app.freeze()
        capsys.readouterr()
        monkeypatch.setattr("chirp.cli._check.resolve_app", lambda _: app)

        targets = FragmentTargetRegistry()
        targets.register_contract(
            PageShellContract(
                "primary", (PageShellTarget("main", "page_root", omit_outer_layouts=True),)
            )
        )
        targets.register("loose", fragment_block="details", triggers_shell_update=False)
        targets.freeze()
        original = App._contract_check_snapshot

        def take_snapshot(app):
            return replace(original(app), fragment_target_registry=targets)

        with patch.object(
            App, "_contract_check_snapshot", autospec=True, side_effect=take_snapshot
        ) as take:
            if entry == "startup":
                app.freeze()
            elif entry == "app":
                app.check()
            elif entry == "json":
                main(["check", "example:app", "--json", "--coverage"])
            else:
                main(["check", "example:app"])
        take.assert_called_once_with(app)
        captured = capsys.readouterr()
        output = captured.err if entry == "startup" else captured.out
        if entry == "json":
            payload = json.loads(output)
            assert set(payload) == {
                "ok",
                "issues",
                "routes_checked",
                "templates_scanned",
                "coverage",
            }
            assert payload["coverage"]["fragment_targets_registered"] == 2
            assert payload["coverage"]["page_shell_contracts"] == 1
            return
        assert "2 fragment targets registered" in output
        assert "live-only" not in output
        if debug:
            lines = [" ".join(line.split()) for line in output.splitlines()]
            start = lines.index("Fragment targets")
            assert [line for line in lines[start + 1 :] if line][:4] == [
                "primary (1)",
                "#main → page_root shell:yes outer:skip required",
                "unscoped (1)",
                "#loose → details shell:no outer:keep optional",
            ]
        else:
            assert "Fragment targets" not in output

    def test_check_mounted_child_names_the_parent(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        child = App()

        @child.route("/status")
        def status() -> str:
            return "ok"

        parent = App()
        parent.mount_app("/tools", child)
        module = types.ModuleType("_mounted_check_app")
        vars(module).update(child=child, parent=parent)
        monkeypatch.setitem(sys.modules, module.__name__, module)

        with pytest.raises(SystemExit) as error:
            main(["check", "_mounted_check_app:child", "--json"])
        assert error.value.code == 1
        issues = json.loads(capsys.readouterr().out)["issues"]
        (setup,) = [issue for issue in issues if issue["category"] == "setup"]
        assert "parent" in setup["message"]
        assert "/tools" in setup["details"]

        main(["check", "_mounted_check_app:parent", "--json"])
        parent_result = json.loads(capsys.readouterr().out)
        assert parent_result["routes_checked"] >= 1
        assert all(issue["category"] != "setup" for issue in parent_result["issues"])

    def test_setup_failure_preserves_registered_targets_in_terminal_output(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        app = App(AppConfig(debug=True))
        app.register_fragment_target("registered", fragment_block="content")

        class RaisingDomain:
            def register(self, _app: App) -> None:
                raise RuntimeError("domain boom")

        app.register_domain(RaisingDomain())
        module = types.ModuleType("_early_setup_failure_app")
        module.app = app  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, module.__name__, module)

        with pytest.raises(SystemExit) as exc_info:
            main(["check", f"{module.__name__}:app"])

        assert exc_info.value.code == 1
        output = capsys.readouterr().out
        assert "No router available" in output
        assert "#registered" in output
        assert "→  content" in output

    def test_include_info_and_baseline_compare_real_payloads(
        self,
        fake_check: tuple[MagicMock, CheckResult, App],
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _, result, _ = fake_check
        result.issues.append(ContractIssue(Severity.INFO, "example", "informational finding"))
        app_import = "_check_test_app:app"
        baseline_path = tmp_path / "baseline.json"

        main(["check", app_import, "--json", "--include-info"])
        baseline_path.write_text(capsys.readouterr().out, encoding="utf-8")
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        assert baseline["ok"] is True
        assert [issue["severity"] for issue in baseline["issues"]] == ["info"]

        main(
            [
                "check",
                app_import,
                "--json",
                "--include-info",
                "--baseline",
                str(baseline_path),
            ]
        )
        compared = json.loads(capsys.readouterr().out)
        assert compared["diff"] == {"added": [], "removed": [], "coverage": []}

    def test_successful_check(self, fake_check: tuple[MagicMock, CheckResult, App]) -> None:
        """check exits cleanly when the structured result succeeds."""
        collector, _, app = fake_check
        main(["check", "_check_test_app:app"])
        collector.assert_called_once_with(app, deploy=False, profile=None)

    def test_failed_check_exits_one(self, fake_check: tuple[MagicMock, CheckResult, App]) -> None:
        """check exits 1 when the structured result contains an error."""
        _, result, _ = fake_check
        result.issues.append(ContractIssue(Severity.ERROR, "test", "broken"))
        with pytest.raises(SystemExit) as exc_info:
            main(["check", "_check_test_app:app"])
        assert exc_info.value.code == 1

    def test_warnings_as_errors_flag_changes_exit_policy(
        self, fake_check: tuple[MagicMock, CheckResult, App]
    ) -> None:
        """check applies strict warning policy to the structured result."""
        _, result, _ = fake_check
        result.issues.append(ContractIssue(Severity.WARNING, "test", "review me"))
        with pytest.raises(SystemExit) as exc_info:
            main(["check", "_check_test_app:app", "--warnings-as-errors"])
        assert exc_info.value.code == 1

    def test_coverage_flag_is_forwarded(
        self,
        fake_check: tuple[MagicMock, CheckResult, App],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """check requests coverage in the structured payload."""
        main(["check", "_check_test_app:app", "--coverage", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert "coverage" in payload

    def test_json_coverage_is_opt_in(
        self,
        fake_check: tuple[MagicMock, CheckResult, App],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        main(["check", "_check_test_app:app", "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert "coverage" not in payload

    def test_json_coverage_includes_webmcp_counters(
        self,
        fake_check: tuple[MagicMock, CheckResult, App],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        main(["check", "_check_test_app:app", "--json", "--coverage"])
        payload = json.loads(capsys.readouterr().out)
        assert payload["coverage"]["webmcp_projections_declared"] == 0
        assert payload["coverage"]["webmcp_projections_compiled"] == 0
        assert payload["coverage"]["webmcp_parameters_declared"] == 0

    def test_deploy_flag_is_forwarded(self, fake_check: tuple[MagicMock, CheckResult, App]) -> None:
        """check --deploy requests production posture."""
        collector, _, app = fake_check
        main(["check", "_check_test_app:app", "--deploy"])
        collector.assert_called_once_with(app, deploy=True, profile=None)

    def test_invalid_import_string(self, capsys: pytest.CaptureFixture[str]) -> None:
        """check exits 1 with error message for bad import string."""
        with pytest.raises(SystemExit) as exc_info:
            main(["check", "nonexistent_module_xyz:app"])
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert "Error:" in captured.err

    def test_hackernews_app_passes_check(self) -> None:
        """Hacker News example (boost layout + SSE) passes chirp check."""
        app_path = (
            Path(__file__).resolve().parent.parent
            / "examples"
            / "standalone"
            / "hackernews"
            / "app.py"
        )
        if not app_path.exists():
            pytest.skip("examples/standalone/hackernews not found")
        spec = importlib.util.spec_from_file_location("hackernews_app", app_path)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        app = module.app
        app.check()  # raises SystemExit(1) on failure

    def test_deploy_posture_escalates_dev_safe_app(self) -> None:
        """An app that passes in development fails under --deploy posture.

        Empty secret_key + permissive allowed_hosts + a mutating route with no
        security stack are silent/WARNING in development, so plain check()
        passes. Under deploy posture (production view) they escalate to ERROR
        and check(deploy=True) raises SystemExit(1) — without mutating the app.
        """
        config = AppConfig(
            env="development",
            secret_key="",
            allowed_hosts=("*",),
        )
        app = App(config)

        @app.route("/save", methods=["POST"])
        async def save() -> str:  # pragma: no cover - never invoked
            return "ok"

        app.freeze()

        # Development posture: passes (no ERROR; warnings tolerated).
        app.check()

        # Deploy posture: production-severity rules escalate to ERROR.
        with pytest.raises(SystemExit) as exc_info:
            app.check(deploy=True)
        assert exc_info.value.code == 1

        # The real config is never mutated by the posture view.
        assert app.config.env == "development"
        assert app.config.secret_key == ""
