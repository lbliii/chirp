"""The macOS bundle plan is checkable without PyInstaller or Darwin."""

from __future__ import annotations

import ast
import struct
import sys
import zlib
from pathlib import Path

import chirp_desktop
import pytest
from chirp_desktop.build import build_bundle, plan_bundle
from chirp_desktop.cli import main, read_project

REPO = Path(__file__).resolve().parents[3]
OLLAMA = REPO / "examples" / "standalone" / "ollama"
INSPECTOR = REPO / "prototypes" / "csv_inspector"
FIXTURE = REPO / "prototypes" / "desktop_fixture"
SMOKE = REPO / "prototypes" / "chirp_desktop" / "checks" / "ollama_window.py"


def test_ollama_plan_packages_the_example_and_local_assets() -> None:
    project = read_project(OLLAMA)
    assert project.kind == "app"
    assert (project.module, project.attribute) == ("app", "app")
    assert project.name == "Chirp Ollama Chat"
    assert project.bundle_id == "dev.chirp.ollama-chat"
    plan = plan_bundle(project, SMOKE)
    assert plan.output == OLLAMA / "dist" / "Chirp Ollama Chat.app"
    assert "from app import app as application" in plan.entry_source
    assert "on_ready=verify" in plan.entry_source
    assert "--smoke-test" in plan.entry_source
    assert "--service" in plan.entry_source
    assert "serve_headless" in plan.entry_source
    ast.parse(plan.entry_source)
    assert "chirp_desktop.headless" in plan.args
    assert "--collect-submodules" in plan.args
    assert "--windowed" in plan.args
    assert "--osx-bundle-identifier" in plan.args
    assert "dev.chirp.ollama-chat" in plan.args
    assert "--collect-data" in plan.args
    assert "chirp_desktop" in plan.args
    rendered = plan.format()
    assert "dry-run" in rendered
    assert "built only on Darwin" in rendered
    template = next(item for item in project.resources if item.dest == "templates")
    assert template.source == (OLLAMA / "templates").resolve()
    assert f"{template.source}:templates" in plan.args


def test_csv_inspector_plan_uses_its_own_entry_and_vendored_htmx() -> None:
    project = read_project(INSPECTOR)
    assert project.kind == "entry"
    assert (project.module, project.attribute) == ("main", "main")
    plan = plan_bundle(project)
    assert plan.output.name == "Chirp CSV Inspector.app"
    assert "from main import main" in plan.entry_source
    assert "run_app" not in plan.entry_source
    assert "serve_headless" not in plan.entry_source
    destinations = {resource.dest for resource in project.resources}
    assert {"templates", "static", ".", "vendor/htmx-4.0.2"} <= destinations
    vendor = next(item for item in project.resources if item.dest == "vendor/htmx-4.0.2")
    assert (vendor.source / "dist" / "htmx.min.js").is_file()
    assert f"{vendor.source}:vendor/htmx-4.0.2" in plan.args
    with pytest.raises(ValueError, match="owns --smoke-test"):
        plan_bundle(project, SMOKE)


def test_fixture_plan_launches_a_windowless_service() -> None:
    project = read_project(FIXTURE)
    assert project.kind == "app"
    assert project.name == "Chirp Desktop Smoke"
    plan = plan_bundle(project)
    assert plan.output.name == "Chirp Desktop Smoke.app"
    assert "--service" in plan.entry_source
    assert "serve_headless" in plan.entry_source
    assert "--smoke-test" not in plan.entry_source
    ast.parse(plan.entry_source)
    assert "chirp.realtime.sse" in plan.args
    assert "chirp_desktop.build" in plan.args
    assert "--exclude-module" in plan.args
    template = next(item for item in project.resources if item.dest == "templates")
    assert template.source == (FIXTURE / "templates").resolve()
    assert f"{template.source}:templates" in plan.args


def test_build_on_this_host_refuses_to_pretend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    project = read_project(OLLAMA)
    with pytest.raises(ValueError, match="requires Darwin"):
        build_bundle(project)


def _arg_follows(rendered: str, flag: str, value: str) -> bool:
    lines = [line.strip() for line in rendered.splitlines()]
    return any(item == flag and lines[index + 1] == value for index, item in enumerate(lines[:-1]))


def test_dry_run_collects_the_editable_package_and_icon(
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = str(Path(chirp_desktop.__file__).resolve().parent.parent)
    for project in (OLLAMA, INSPECTOR):
        capsys.readouterr()
        main(["build", "--project", str(project), "--dry-run"])
        rendered = capsys.readouterr().out
        assert _arg_follows(rendered, "--paths", source)
        assert _arg_follows(rendered, "--collect-submodules", "chirp_desktop")
        assert _arg_follows(rendered, "--hidden-import", "chirp_desktop.host")
        assert _arg_follows(rendered, "--hidden-import", "chirp_desktop.session")
        assert _arg_follows(rendered, "--collect-data", "chirp_desktop")
        assert "CFBundleIconFile: AppIcon.icns" in rendered
        assert f"icon source: {(project / 'icon.png').resolve()}" in rendered
        assert "--icon" in rendered
        assert rendered.endswith("\n") or "AppIcon.icns" in rendered
        assert "AppIcon.icns" in rendered


def test_dry_run_icon_override_replaces_the_project_icon(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    icon = tmp_path / "Custom.icns"
    icon.write_bytes(b"icns" + b"\x00" * 4)
    main(["build", "--project", str(OLLAMA), "--dry-run", "--icon", str(icon)])
    rendered = capsys.readouterr().out
    assert f"icon source: {icon.resolve()}" in rendered
    assert "CFBundleIconFile: Custom.icns" in rendered
    assert _arg_follows(rendered, "--icon", str(icon.resolve()))


def test_icon_must_be_a_1024_png_inside_the_project(tmp_path: Path) -> None:
    tiny = tmp_path / "icon.png"
    tiny.write_bytes(_png(16, 16))
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.chirp-desktop]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
icon = "icon.png"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="1024x1024"):
        read_project(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.chirp-desktop]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
icon = "../icon.png"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="inside the project"):
        read_project(tmp_path)


def _png(width: int, height: int) -> bytes:
    raw = b"".join(b"\x00" + bytes((0, 0, 0, 255)) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def test_dry_run_prints_the_plan_without_pyinstaller(capsys: pytest.CaptureFixture[str]) -> None:
    main(["build", "--project", str(OLLAMA), "--dry-run"])
    captured = capsys.readouterr()
    assert "Chirp Ollama Chat.app" in captured.out
    assert "pyinstaller" in captured.out
    assert captured.err == ""


def test_rejects_a_project_that_escapes_its_directory(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.chirp-desktop]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
resources = ["../secrets"]
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Resource must stay inside"):
        read_project(tmp_path)


def test_rejects_both_targets_and_a_bad_bundle_id(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.chirp-desktop]
app = "app:app"
entry = "main:main"
name = "Notes"
bundle-id = "not a bundle"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exactly one of app or entry"):
        read_project(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.chirp-desktop]
app = "app:app"
name = "Notes"
bundle-id = "notes"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bundle-id"):
        read_project(tmp_path)


def test_missing_verify_is_rejected(tmp_path: Path) -> None:
    script = tmp_path / "check.py"
    script.write_text("def other(window):\n    return window\n", encoding="utf-8")
    project = read_project(OLLAMA)
    with pytest.raises(ValueError, match="verify\\(window\\)"):
        plan_bundle(project, script)
