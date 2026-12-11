"""Pytest plugin: fail unapproved or expired dependency migration warnings.

Loaded from the repo-root ``conftest.py`` so the default test lane and the
specialized capability lanes share one budget. Compatibility allowances are
removed from the summary outside their own lane. Framework warnings are left
on pytest's normal reporting path.
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from scripts.dependency_warning_budget import (
    CAPABILITY_LANE_ENV,
    REPO_ROOT,
    Allowance,
    ObservedWarning,
    budget_path,
    evaluate,
    is_dependency_warning,
    load_budget,
    observed_from_warning,
    resolve_active_profile,
)


class _BudgetPlugin:
    """Session collector for dependency warnings under the active profile."""

    def __init__(self, allowances: tuple[Allowance, ...], profile: str, today: date) -> None:
        self.allowances = allowances
        self.profile = profile
        self.today = today
        self.seen: list[ObservedWarning] = []

    def pytest_warning_recorded(
        self,
        warning_message: object,
        when: str,
        nodeid: str,
        location: tuple[str, int, str] | None,
    ) -> None:
        where = nodeid or when
        if not where and location is not None:
            where = f"{location[0]}:{location[1]}"
        observed = observed_from_warning(warning_message, nodeid=where)
        if is_dependency_warning(observed, repo_root=REPO_ROOT):
            self.seen.append(observed)

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        del exitstatus
        result = evaluate(self.allowances, self.seen, profile=self.profile, today=self.today)
        _hide_from_summary(session, result.hidden)
        if not result.errors:
            return
        writer = session.config.get_terminal_writer()
        writer.line("")
        writer.sep("!", f"dependency-warning budget (profile {self.profile})")
        for error in result.errors:
            writer.line(error)
        if session.exitstatus == 0:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _hide_from_summary(session: pytest.Session, hidden: tuple[tuple[str, str], ...]) -> None:
    """Drop compatibility warnings from the terminal summary without a global filter."""
    if not hidden:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is None:
        return
    reports = list(reporter.stats.get("warnings", []))
    if not reports:
        return
    kept = []
    for report in reports:
        text = str(getattr(report, "message", ""))
        if any(message in text and filename in text for message, filename in hidden):
            continue
        kept.append(report)
    if kept:
        reporter.stats["warnings"] = kept
    else:
        reporter.stats.pop("warnings", None)


def pytest_configure(config: pytest.Config) -> None:
    """Reject an expired or incomplete budget before tests run."""
    if config.pluginmanager.has_plugin("chirp_dependency_warning_budget"):
        return
    path = budget_path()
    allowances, errors = load_budget(path)
    today = date.today()
    profile = resolve_active_profile(os.environ.get(CAPABILITY_LANE_ENV))
    static = evaluate(allowances, (), profile=profile, today=today, structural_errors=errors)
    if static.errors:
        raise pytest.UsageError("dependency-warning budget:\n" + "\n".join(static.errors))
    config.pluginmanager.register(
        _BudgetPlugin(allowances, profile, today),
        "chirp_dependency_warning_budget",
    )
