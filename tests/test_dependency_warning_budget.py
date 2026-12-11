"""Acceptance tests for the expiring dependency-warning budget (#918)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from datetime import date
from pathlib import Path

import pytest

from scripts.dependency_warning_budget import (
    COMPAT_PROFILES,
    DEFAULT_BUDGET,
    REPO_ROOT,
    ObservedWarning,
    evaluate,
    is_dependency_warning,
    is_framework_filename,
    load_budget,
    main,
    parse_budget,
    resolve_active_profile,
)

pytestmark = pytest.mark.issue(918)

_ROOT = REPO_ROOT
_TODAY = date(2026, 12, 11)
_CI = _ROOT / ".github" / "workflows" / "ci.yml"


def _allowance_toml(
    *,
    message: str = "old api",
    profile: str = "core",
    expiry: str = "2027-06-01",
    source: str = "kida.environment.exceptions",
    category: str = "DeprecationWarning",
    owner: str = "lbliii",
    rationale: str = "Upstream still emits this during the 0.13 window.",
    module: str = "",
) -> str:
    lines = [
        "schema_version = 1",
        "[[allowance]]",
        f'source = "{source}"',
        f'category = "{category}"',
        f'message = "{message}"',
        f'profile = "{profile}"',
        f'rationale = "{rationale}"',
        f'owner = "{owner}"',
        f"expiry = {expiry}",
    ]
    if module:
        lines.append(f'module = "{module}"')
    return "\n".join(lines) + "\n"


def _warning(
    message: str,
    *,
    filename: str = "/opt/site-packages/kida/environment/exceptions.py",
    category: str = "DeprecationWarning",
    category_module: str = "builtins",
    names: tuple[str, ...] = ("DeprecationWarning", "Warning"),
) -> ObservedWarning:
    return ObservedWarning(
        category=category,
        message=message,
        filename=filename,
        lineno=12,
        category_names=names,
        category_module=category_module,
    )


def _write_budget(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_expired_entry_fails(tmp_path: Path) -> None:
    budget = _write_budget(tmp_path / "budget.toml", _allowance_toml(expiry="2026-12-11"))
    assert main(["--budget", str(budget), "--today", _TODAY.isoformat()]) == 1
    allowances, errors = load_budget(budget)
    result = evaluate(allowances, (), profile="core", today=_TODAY, structural_errors=errors)
    assert any("expired" in error for error in result.errors)


def test_unknown_warning_fails(tmp_path: Path) -> None:
    budget = _write_budget(tmp_path / "budget.toml", "schema_version = 1\n")
    observed = tmp_path / "observed.json"
    warning = _warning("brand new dependency shim")
    observed.write_text(
        json.dumps(
            [
                {
                    "category": warning.category,
                    "message": warning.message,
                    "filename": warning.filename,
                    "lineno": warning.lineno,
                    "category_names": list(warning.names()),
                    "category_module": warning.category_module,
                }
            ]
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--budget",
                str(budget),
                "--today",
                _TODAY.isoformat(),
                "--profile",
                "core",
                "--observed",
                str(observed),
            ]
        )
        == 1
    )


def test_allowed_warning_passes(tmp_path: Path) -> None:
    budget = _write_budget(
        tmp_path / "budget.toml",
        _allowance_toml(message="old api", expiry="2026-12-12"),
    )
    observed = tmp_path / "observed.json"
    observed.write_text(
        json.dumps(
            [
                {
                    "category": "DeprecationWarning",
                    "message": "old api",
                    "filename": "/opt/site-packages/kida/environment/exceptions.py",
                    "lineno": 4,
                    "category_names": ["DeprecationWarning", "Warning"],
                }
            ]
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "--budget",
                str(budget),
                "--today",
                _TODAY.isoformat(),
                "--profile",
                "dev",
                "--observed",
                str(observed),
            ]
        )
        == 0
    )


def test_optional_compat_warning_stays_out_of_the_core_summary() -> None:
    allowances, errors = parse_budget(
        _allowance_toml(
            message="chirp-ui compat shim",
            profile="chirp-ui-compat",
            source="chirp_ui.filters.deprecate_param",
        )
    )
    warning = _warning(
        "chirp-ui compat shim",
        filename="/opt/site-packages/chirp_ui/filters.py",
        category="ChirpUIDeprecationWarning",
        category_module="chirp_ui.validation",
        names=(
            "ChirpUIDeprecationWarning",
            "ChirpUIWarning",
            "UserWarning",
            "DeprecationWarning",
            "Warning",
        ),
    )
    core = evaluate(allowances, [warning], profile="core", today=_TODAY, structural_errors=errors)
    assert core.errors == ()
    assert core.hidden == ((warning.message, warning.filename),)

    compat = evaluate(
        allowances,
        [warning],
        profile="chirp-ui-compat",
        today=_TODAY,
        structural_errors=errors,
    )
    assert compat.errors == ()
    assert compat.hidden == ()
    assert resolve_active_profile("chirp-ui-compat-shells") == "chirp-ui-compat"
    assert "chirp-ui-compat" in COMPAT_PROFILES


def test_framework_warnings_are_not_budget_warnings(tmp_path: Path) -> None:
    framework = tmp_path / "src" / "chirp" / "http" / "request.py"
    installed = tmp_path / ".venv" / "lib" / "site-packages" / "chirp" / "http" / "request.py"
    test_file = tmp_path / "tests" / "test_request.py"
    dependency = tmp_path / ".venv" / "lib" / "site-packages" / "kida" / "mod.py"
    for path in (framework, installed, test_file, dependency):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# probe\n", encoding="utf-8")

    own = _warning("request.is_fragment is ambiguous", filename=str(framework))
    installed_own = _warning("request.is_fragment is ambiguous", filename=str(installed))
    attributed_to_test = _warning("request.is_fragment is ambiguous", filename=str(test_file))
    third_party = _warning("Please use python_multipart", filename=str(dependency))
    compat_class = _warning(
        "chirp-ui: attrs is deprecated",
        filename=str(test_file),
        category="ChirpUIDeprecationWarning",
        category_module="chirp_ui.validation",
        names=("ChirpUIDeprecationWarning", "DeprecationWarning", "Warning"),
    )

    assert is_framework_filename(str(framework))
    assert is_framework_filename(str(installed))
    assert not is_dependency_warning(own, repo_root=tmp_path)
    assert not is_dependency_warning(installed_own, repo_root=tmp_path)
    assert not is_dependency_warning(attributed_to_test, repo_root=tmp_path)
    assert is_dependency_warning(third_party, repo_root=tmp_path)
    assert is_dependency_warning(compat_class, repo_root=tmp_path)


def test_checked_in_budget_is_complete_and_unexpired() -> None:
    assert main(["--budget", str(DEFAULT_BUDGET), "--today", date.today().isoformat()]) == 0
    allowances, errors = load_budget(DEFAULT_BUDGET)
    assert errors == ()
    assert allowances
    for allowance in allowances:
        assert allowance.source
        assert allowance.rationale
        assert allowance.owner == "lbliii"
        assert allowance.expiry > date.today()


def test_checked_in_budget_splits_kida_template_warnings() -> None:
    allowances, errors = load_budget(DEFAULT_BUDGET)
    names = ("MigrationWarning", "KidaWarning", "UserWarning", "Warning")
    filename = "/opt/site-packages/kida/environment/core.py"
    chirpui = _warning(
        "[K-WARN-002] {% set %} assigns to 'href' inside a Jinja2 {% if %} scope. (chirpui/dropdown_menu.html:43)",
        filename=filename,
        category="MigrationWarning",
        category_module="kida.exceptions",
        names=names,
    )
    example = _warning(
        "[K-WARN-002] {% set %} assigns to 'index_url' inside a Jinja2 {% if %} scope. (pokedex.html:336)",
        filename=filename,
        category="MigrationWarning",
        category_module="kida.exceptions",
        names=names,
    )
    fresh = _warning(
        "[K-WARN-002] {% set %} assigns to 'title' inside a Jinja2 {% if %} scope. (fresh.html:1)",
        filename=filename,
        category="MigrationWarning",
        category_module="kida.exceptions",
        names=names,
    )
    core = evaluate(
        allowances, [chirpui, example], profile="core", today=_TODAY, structural_errors=errors
    )
    assert core.errors == ()
    assert core.hidden == ((chirpui.message, chirpui.filename),)
    compat = evaluate(
        allowances, [chirpui], profile="chirp-ui-compat", today=_TODAY, structural_errors=errors
    )
    assert compat.errors == ()
    assert compat.hidden == ()
    rejected = evaluate(allowances, [fresh], profile="core", today=_TODAY, structural_errors=errors)
    assert any("unapproved" in error for error in rejected.errors)


def test_query_interop_allowances_do_not_cover_the_default_lane() -> None:
    allowances, errors = load_budget(DEFAULT_BUDGET)
    pounce = _warning(
        "Pass monotonic time to `now` for correct timer/RTT behavior. Default now=0.0 will be removed in v1.0.",
        filename="/opt/site-packages/pounce/_h3_handler.py",
    )
    uvicorn = _warning(
        "'asyncio.iscoroutinefunction' is deprecated and slated for removal in Python 3.16; use inspect.iscoroutinefunction() instead",
        filename="/opt/site-packages/uvicorn/config.py",
    )
    core = evaluate(
        allowances, [pounce, uvicorn], profile="core", today=_TODAY, structural_errors=errors
    )
    assert len(core.errors) == 2
    lane = evaluate(
        allowances,
        [pounce, uvicorn],
        profile="query-interop",
        today=_TODAY,
        structural_errors=errors,
    )
    assert lane.errors == ()
    assert lane.hidden == ()


def test_pytest_config_does_not_hide_warnings_globally() -> None:
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    filters = project["tool"]["pytest"]["ini_options"].get("filterwarnings", [])
    for entry in filters:
        parts = entry.split(":")
        while len(parts) < 5:
            parts.append("")
        action, message, category, module, _lineno = (part.strip() for part in parts[:5])
        assert not (
            action in {"ignore", "error"}
            and not message
            and not module
            and category
            in {
                "",
                "Warning",
                "UserWarning",
                "DeprecationWarning",
                "PendingDeprecationWarning",
                "FutureWarning",
            }
        ), entry


def test_ci_and_conftest_wire_the_budget() -> None:
    workflow = _CI.read_text(encoding="utf-8")
    assert "scripts/dependency_warning_budget.py" in workflow
    conftest = (_ROOT / "conftest.py").read_text(encoding="utf-8")
    assert "tests.dependency_warning_plugin" in conftest


def _run_plugin(
    probe: Path, budget: Path, *, lane: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CHIRP_DEPENDENCY_WARNING_BUDGET"] = str(budget)
    env.pop("CHIRP_CAPABILITY_LANE", None)
    if lane:
        env["CHIRP_CAPABILITY_LANE"] = lane
    env["PYTHONPATH"] = str(_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(probe),
            "--rootdir",
            str(_ROOT),
            "--noconftest",
            "-o",
            "addopts=",
            "-p",
            "tests.dependency_warning_plugin",
            "-p",
            "no:xdist",
            "-p",
            "no:cacheprovider",
            "-q",
            "--tb=line",
        ],
        cwd=_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _probe(directory: Path, message: str | None) -> Path:
    body = "import warnings\n\n\ndef test_probe() -> None:\n"
    if message is None:
        body += "    assert True\n"
    else:
        body += f"    warnings.warn({message!r}, DeprecationWarning)\n"
    path = directory / "test_probe.py"
    path.write_text(body, encoding="utf-8")
    return path


def test_plugin_fails_expired_budget(tmp_path: Path) -> None:
    budget = _write_budget(tmp_path / "budget.toml", _allowance_toml(expiry="2020-01-01"))
    result = _run_plugin(_probe(tmp_path, None), budget)
    combined = result.stdout + result.stderr
    assert result.returncode != 0
    assert "expired" in combined


def test_plugin_fails_unknown_warning_and_shows_it(tmp_path: Path) -> None:
    budget = _write_budget(tmp_path / "budget.toml", "schema_version = 1\n")
    message = "unapproved-dependency-warning-918"
    result = _run_plugin(_probe(tmp_path, message), budget)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert message in combined
    assert "unapproved" in combined


def test_plugin_allows_owned_warning_without_a_global_filter(tmp_path: Path) -> None:
    message = "owned-dependency-warning-918"
    budget = _write_budget(tmp_path / "budget.toml", _allowance_toml(message=message))
    result = _run_plugin(_probe(tmp_path, message), budget)
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert message in combined


def test_plugin_omits_optional_compat_warning_from_core_output(tmp_path: Path) -> None:
    message = "compat-only-dependency-warning-918"
    budget = _write_budget(
        tmp_path / "budget.toml",
        _allowance_toml(message=message, profile="chirp-ui-compat", source="chirp_ui.filters"),
    )
    core = _run_plugin(_probe(tmp_path, message), budget)
    core_out = core.stdout + core.stderr
    assert core.returncode == 0, core_out
    assert message not in core_out

    compat = _run_plugin(_probe(tmp_path, message), budget, lane="chirp-ui-compat")
    compat_out = compat.stdout + compat.stderr
    assert compat.returncode == 0, compat_out
    assert message in compat_out
