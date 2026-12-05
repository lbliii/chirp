"""Tests for chirp.cli._diff — ``chirp diff`` subcommand."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from chirp.cli._diff import run_diff
from chirp.contracts.diff import diff_contract_dicts
from chirp.contracts.surface_diff import check_at_git_ref, find_git_root


@pytest.mark.issue(344)
def test_find_git_root() -> None:
    root = find_git_root(Path(__file__).resolve())
    assert (root / ".git").exists()


@pytest.mark.issue(344)
def test_check_at_git_ref_imports_src_packages_from_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    framework = src / "chirp"
    framework.mkdir(parents=True)
    framework_version = framework / "__init__.py"
    framework_version.write_text('revision = "baseline"\n')
    app = src / "sample_app.py"
    app.write_text('revision = "baseline"\n')
    (framework / "cli.py").write_text(
        "import json\n"
        "import sys\n"
        "from importlib import import_module\n"
        "from chirp import revision\n"
        "app = import_module(sys.argv[2].split(':')[0])\n"
        "print(json.dumps({'framework': revision, 'app': app.revision}))\n"
    )

    git = [
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.hooksPath=/dev/null",
    ]
    for args in (["init", "-q"], ["add", "src"], ["commit", "-qm", "baseline"]):
        subprocess.run([*git, *args], cwd=tmp_path, check=True)

    framework_version.write_text('revision = "candidate"\n')
    app.write_text('revision = "candidate"\n')
    monkeypatch.setenv("PYTHONPATH", str(src))
    payload = check_at_git_ref("sample_app:app", "HEAD", repo_root=tmp_path)
    assert payload == {"framework": "baseline", "app": "baseline"}


@pytest.mark.issue(344)
def test_check_at_git_ref_matches_current_head() -> None:
    pytest.importorskip("chirp_ui")
    repo_root = find_git_root()
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],  # noqa: S607
        cwd=repo_root,
        text=True,
    ).strip()
    payload = check_at_git_ref(
        "examples.chirpui.forum_shell.app:app",
        head,
        repo_root=repo_root,
        include_coverage=True,
    )
    assert "issues" in payload
    assert "routes_checked" in payload
    assert "coverage" in payload


@pytest.mark.issue(344)
def test_diff_self_has_no_changes(capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("chirp_ui")
    repo_root = find_git_root()
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],  # noqa: S607
        cwd=repo_root,
        text=True,
    ).strip()
    baseline = check_at_git_ref(
        "examples.chirpui.forum_shell.app:app",
        head,
        repo_root=repo_root,
        include_coverage=True,
    )
    current = check_at_git_ref(
        "examples.chirpui.forum_shell.app:app",
        head,
        repo_root=repo_root,
        include_coverage=True,
    )
    diff = diff_contract_dicts(baseline, current)
    assert not diff.has_changes

    args = type(
        "Args",
        (),
        {
            "app": "examples.chirpui.forum_shell.app:app",
            "base": head,
            "json": False,
            "deploy": False,
            "warnings_as_errors": False,
            "include_info": False,
        },
    )()
    with patch("chirp.contracts.surface_diff.check_at_git_ref", return_value=baseline):
        run_diff(args)
    out = capsys.readouterr().out
    assert "no issue changes" in out


@pytest.mark.issue(344)
def test_diff_json_output(capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("chirp_ui")
    repo_root = find_git_root()
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],  # noqa: S607
        cwd=repo_root,
        text=True,
    ).strip()
    baseline = check_at_git_ref(
        "examples.chirpui.forum_shell.app:app",
        head,
        repo_root=repo_root,
        include_coverage=True,
    )

    args = type(
        "Args",
        (),
        {
            "app": "examples.chirpui.forum_shell.app:app",
            "base": head,
            "json": True,
            "deploy": False,
            "warnings_as_errors": False,
            "include_info": False,
        },
    )()
    with patch("chirp.contracts.surface_diff.check_at_git_ref", return_value=baseline):
        run_diff(args)
    payload = json.loads(capsys.readouterr().out)
    assert payload["base_ref"] == head
    assert not payload["diff"]["added"]
    assert not payload["diff"]["removed"]
    assert not payload["diff"]["coverage"]
