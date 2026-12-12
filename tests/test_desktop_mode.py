"""Supported desktop mode: public imports, version, and ``chirp desktop``."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
import warnings
from pathlib import Path

import pytest

from chirp.cli._desktop import install_message, load_desktop_main
from chirp.cli._milo_handlers import desktop_build_command
from chirp.packaging import IDENTITY
from scripts.check_desktop_public_imports import check_desktop

_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.issue(1104)
def test_desktop_package_matches_chirp_version_and_identity() -> None:
    root = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    desktop = tomllib.loads((_ROOT / "desktop" / "pyproject.toml").read_text(encoding="utf-8"))
    assert desktop["project"]["version"] == root["project"]["version"]
    scripts = desktop["project"]["scripts"]
    assert desktop["project"]["name"] == IDENTITY.distribution
    assert scripts[IDENTITY.command] == f"{IDENTITY.import_name}.cli:main"
    assert scripts[IDENTITY.deprecated_command] == f"{IDENTITY.import_name}.cli:deprecated_main"
    assert IDENTITY.distribution in install_message()
    assert IDENTITY.command in install_message()


@pytest.mark.issue(1104)
def test_desktop_package_imports_only_public_chirp_modules() -> None:
    assert check_desktop() == []


@pytest.mark.issue(1104)
def test_chirp_desktop_build_dry_run_prints_the_app_plan(
    capsys: pytest.CaptureFixture[str],
) -> None:
    desktop_build_command(
        project=str(_ROOT / "examples" / "standalone" / "ollama"),
        dry_run=True,
    )
    rendered = capsys.readouterr().out
    assert "GET /" in rendered
    assert "desktop managed_assets: bundle" in rendered
    assert "FALLBACK" in rendered
    assert "hook-chirp.py" not in rendered or "bengal-chirp: hook" in rendered
    assert "--hidden-import\n  chirp." not in rendered


def test_desktop_commands_forward_project_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def record(argv: list[str]) -> None:
        seen.append(argv)

    monkeypatch.setattr("chirp.cli._desktop.load_desktop_main", lambda: record)
    from chirp.cli._desktop import desktop_build, desktop_run, desktop_smoke

    desktop_run("proj")
    desktop_build("proj", dry_run=True, smoke="check.py", icon="icon.png")
    desktop_smoke("proj", output="out.json")
    desktop_smoke("proj")
    assert seen == [
        ["run", "--project", "proj"],
        ["build", "--project", "proj", "--dry-run", "--smoke", "check.py", "--icon", "icon.png"],
        ["smoke", "--project", "proj", "--output", "out.json"],
        ["smoke", "--project", "proj"],
    ]


def test_missing_desktop_package_names_the_distribution(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def refuse(name: str, *args: object, **kwargs: object):
        if name == "chirp_desktop" or name.startswith("chirp_desktop."):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    monkeypatch.delitem(sys.modules, "chirp_desktop", raising=False)
    monkeypatch.delitem(sys.modules, "chirp_desktop.cli", raising=False)
    with pytest.raises(SystemExit, match=IDENTITY.distribution):
        load_desktop_main()


@pytest.mark.issue(1104)
def test_chirp_desktop_cli_dry_run_matches_the_package_command() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [str(_ROOT / "src"), str(_ROOT / "desktop"), env.get("PYTHONPATH", "")]
    )
    env["NO_COLOR"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "chirp.cli",
            "desktop",
            "build",
            "--project",
            str(_ROOT / "prototypes" / "csv_inspector"),
            "--dry-run",
        ],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "entry escape hatch" in result.stdout
    assert "Chirp CSV Inspector.app" in result.stdout
    assert not result.stdout.rstrip().endswith("None")
    assert result.stderr == ""


@pytest.mark.issue(1127)
def test_perch_dry_run_is_silent_and_chirp_desktop_alias_warns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from chirp_desktop.cli import deprecated_main, main

    argv = [
        "build",
        "--project",
        str(_ROOT / "examples" / "standalone" / "ollama"),
        "--dry-run",
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        main(argv)
    silent = capsys.readouterr()
    assert "GET /" in silent.out
    assert silent.err == ""

    with pytest.warns(DeprecationWarning, match="is deprecated") as recorded:
        deprecated_main(argv)
    warned = capsys.readouterr()
    assert "GET /" in warned.out
    message = str(recorded[0].message)
    assert IDENTITY.deprecated_command in message
    assert IDENTITY.command in message
    assert IDENTITY.deprecated_command in warned.err
    assert "is deprecated" in warned.err


@pytest.mark.issue(1127)
def test_release_tags_use_perch() -> None:
    for relative in (
        ".github/workflows/desktop-macos.yml",
        ".github/workflows/desktop-frozen-smoke.yml",
    ):
        text = (_ROOT / relative).read_text(encoding="utf-8")
        assert "perch-v*" in text
        assert "desktop-v" not in text
        assert ".venv-desktop/bin/perch " in text
    notes = (_ROOT / "desktop" / "RELEASING.md").read_text(encoding="utf-8")
    assert "git tag perch-v" in notes
    assert "perch-v*" in notes
    assert "ChirpDesktopHost" in notes


@pytest.mark.issue(1105)
def test_user_data_dir_follows_the_platform_and_does_not_create_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from chirp.packaging import user_data_dir

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)

    monkeypatch.setattr(sys, "platform", "darwin")
    mac = user_data_dir("com.example.notes")
    assert mac == home / "Library" / "Application Support" / "com.example.notes"
    assert not mac.exists()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert user_data_dir("com.example.notes") == mac

    monkeypatch.setattr(sys, "platform", "linux")
    assert user_data_dir("com.example.notes") == tmp_path / "xdg" / "com.example.notes"
    monkeypatch.delenv("XDG_DATA_HOME")
    assert user_data_dir("com.example.notes") == home / ".local" / "share" / "com.example.notes"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert user_data_dir("com.example.notes") == tmp_path / "local" / "com.example.notes"

    with pytest.raises(ValueError, match="bundle_id"):
        user_data_dir("../secrets")
    with pytest.raises(ValueError, match="bundle_id"):
        user_data_dir("notes")
