"""Tests for contract check snapshot and CheckResult."""

import pytest

from chirp import App
from chirp.config import AppConfig
from chirp.contracts import (
    CheckResult,
    ContractIssue,
    Severity,
    check_hypermedia_surface,
)


class TestContractCheckSnapshot:
    def test_coverage_reads_the_compiled_route_table(self, monkeypatch):
        from chirp.contracts.checker import _build_coverage
        from chirp.routing.router import Router

        app = App(AppConfig(skip_contract_checks=True))

        @app.route("/notes", methods=["POST"])
        def add_note():
            return "ok"

        snapshot = app._contract_check_snapshot()
        # The legacy property allocates a caller-owned list on every read.
        monkeypatch.delattr(Router, "routes")
        assert _build_coverage(snapshot).post_routes == 1

    def test_checker_requires_the_app_owned_snapshot(self, monkeypatch):
        app = App(AppConfig(skip_contract_checks=True))
        app.freeze()
        monkeypatch.delattr(App, "_contract_check_snapshot")

        with pytest.raises(AttributeError, match="_contract_check_snapshot"):
            check_hypermedia_surface(app)

    def test_snapshot_exposes_stable_read_model(self, tmp_path):
        app = App(AppConfig(template_dir=str(tmp_path)))

        @app.route("/")
        def index():
            return "ok"

        app._ensure_frozen()
        snapshot = app._contract_check_snapshot()
        assert snapshot.router is not None
        assert snapshot.fragment_target_registry is not None
        assert snapshot.page_leaf_templates == set()
        assert snapshot.islands_contract_strict == app.config.islands_contract_strict
        assert snapshot._hypermedia_program is app._runtime_state.hypermedia_program


class TestCheckResult:
    """CheckResult aggregation and reporting."""

    def test_ok_when_no_errors(self):
        result = CheckResult()
        assert result.ok

    def test_not_ok_with_errors(self):
        result = CheckResult(
            issues=[
                ContractIssue(severity=Severity.ERROR, category="test", message="fail"),
            ]
        )
        assert not result.ok

    def test_ok_with_warnings_only(self):
        result = CheckResult(
            issues=[
                ContractIssue(severity=Severity.WARNING, category="test", message="warn"),
            ]
        )
        assert result.ok

    def test_summary_no_issues(self):
        result = CheckResult(routes_checked=5, templates_scanned=3, targets_found=10)
        summary = result.summary()
        assert "5 routes" in summary
        assert "3 templates" in summary
        assert "No issues found" in summary

    def test_summary_with_errors(self):
        result = CheckResult(
            routes_checked=1,
            templates_scanned=1,
            targets_found=1,
            issues=[
                ContractIssue(
                    severity=Severity.ERROR,
                    category="target",
                    message="'/missing' has no matching route.",
                    template="index.html",
                ),
            ],
        )
        summary = result.summary()
        assert "1 error" in summary
        assert "/missing" in summary


@pytest.mark.parametrize("registered", [True, False])
def test_plugins_and_severities_come_from_captured_registrations(tmp_path, monkeypatch, registered):
    (tmp_path / "unused.html").write_text("<p>Unused</p>")
    app = App(AppConfig(template_dir=tmp_path, skip_contract_checks=True))
    app.route("/")(lambda: "ok")
    seen_by_following = []

    def failing(snapshot, result):
        result.issues.append(ContractIssue(Severity.INFO, "plugin", "Before failure"))
        raise ValueError("private message")

    def following(snapshot, result):
        seen_by_following.extend(
            (issue.category, issue.severity)
            for issue in result.issues
            if issue.category in {"plugin", "plugin_check_error"}
        )
        result.issues.append(ContractIssue(Severity.INFO, "plugin", "After failure"))

    if registered:
        app.register_contract_check(failing)
        app.register_contract_check(following)
        app.override_contract_severity("plugin", Severity.WARNING)
        app.override_contract_severity("plugin_check_error", Severity.INFO)
        app.override_contract_severity("dead", Severity.ERROR)

    snapshot = app._contract_check_snapshot()
    state = app._mutable_state
    state.contract_checks[:] = [
        lambda s, r: r.issues.append(ContractIssue(Severity.ERROR, "late", "Late"))
    ]
    state.contract_severity_overrides.clear()
    state.contract_severity_overrides["dead"] = Severity.INFO
    monkeypatch.setattr(App, "_contract_check_snapshot", lambda self: snapshot)

    issues = check_hypermedia_surface(app).issues
    assert [(i.template, i.severity) for i in issues if i.category == "dead"] == [
        ("unused.html", Severity.ERROR if registered else Severity.WARNING)
    ]
    plugins = [i for i in issues if i.category in {"plugin", "plugin_check_error", "late"}]
    if registered:
        assert seen_by_following == [
            ("plugin", Severity.INFO),
            ("plugin_check_error", Severity.ERROR),
        ]
        assert [(i.category, i.severity) for i in plugins] == [
            ("plugin", Severity.WARNING),
            ("plugin_check_error", Severity.INFO),
            ("plugin", Severity.WARNING),
        ]
        assert [plugins[0].message, plugins[2].message] == ["Before failure", "After failure"]
        assert "private message" not in str(plugins[1])
    else:
        assert plugins == []
