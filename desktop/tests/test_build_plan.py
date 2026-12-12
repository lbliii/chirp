"""The macOS bundle plan is checkable without PyInstaller or Darwin."""

from __future__ import annotations

import ast
import struct
import sys
import warnings
import zlib
from itertools import pairwise
from pathlib import Path

import chirp_desktop
import pytest
from chirp_desktop.build import build_bundle, plan_bundle
from chirp_desktop.cli import main, read_project

REPO = Path(__file__).resolve().parents[2]
OLLAMA = REPO / "examples" / "standalone" / "ollama"
INSPECTOR = REPO / "prototypes" / "csv_inspector"
FIXTURE = REPO / "prototypes" / "desktop_fixture"
SMOKE = REPO / "desktop" / "checks" / "ollama_window.py"
HOOK = REPO / "src" / "chirp" / "__pyinstaller" / "hook-chirp.py"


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
    assert "bundle_id='dev.chirp.ollama-chat'" in plan.entry_source
    assert "single_instance=True" in plan.entry_source
    assert "--smoke-test" in plan.entry_source
    assert "--service" in plan.entry_source
    assert "serve_headless" in plan.entry_source
    ast.parse(plan.entry_source)
    assert plan.derived.routes
    assert ("GET", "/") in plan.derived.routes
    assert any(path.name == "templates" for path in plan.derived.template_dirs)
    assert plan.derived.desktop_managed_assets == "bundle"
    assert "chirp_desktop.headless" in plan.args
    assert not _layer_module_hidden_imports(plan.args)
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


def test_csv_inspector_plan_uses_its_own_entry_and_chirp_assets() -> None:
    project = read_project(INSPECTOR)
    assert project.kind == "entry"
    assert (project.module, project.attribute) == ("main", "main")
    plan = plan_bundle(project)
    assert plan.output.name == "Chirp CSV Inspector.app"
    assert "from main import main" in plan.entry_source
    assert "run_app" not in plan.entry_source
    assert "serve_headless" not in plan.entry_source
    destinations = {resource.dest for resource in project.resources}
    assert {"templates", "static", "."} <= destinations
    assert "vendor/htmx-4.0.2" not in destinations
    assert plan.derived.entry_called is False
    assert "entry escape hatch" in plan.format()
    assert ("--collect-data", "chirp") not in list(zip(plan.args, plan.args[1:], strict=False))
    assert not _layer_module_hidden_imports(plan.args)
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
    assert "chirp.realtime.sse" not in plan.args
    assert 'collect_submodules("chirp"' in HOOK.read_text(encoding="utf-8")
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


def _layer_module_hidden_imports(args: tuple[str, ...]) -> list[tuple[str, str]]:
    """Hidden imports of Chirp, Kida, or Pounce modules. The plan must not name them."""
    found = []
    for flag, value in pairwise(args):
        if flag != "--hidden-import":
            continue
        if value in {"chirp", "kida", "pounce"} or value.startswith(("chirp.", "kida.", "pounce.")):
            found.append((flag, value))
    return found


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


def test_single_instance_defaults_on_and_can_be_disabled(tmp_path: Path) -> None:
    from chirp_desktop.build import _run_app_call

    (tmp_path / "pyproject.toml").write_text(
        """
[tool.perch]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
single-instance = false
""".strip(),
        encoding="utf-8",
    )
    project = read_project(tmp_path)
    assert project.single_instance is False
    assert "single_instance=False" in _run_app_call(project, ready=False)
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.perch]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
single-instance = "no"
""".strip(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="single-instance"):
        read_project(tmp_path)


def test_icon_must_be_a_1024_png_inside_the_project(tmp_path: Path) -> None:
    tiny = tmp_path / "icon.png"
    tiny.write_bytes(_png(16, 16))
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.perch]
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
[tool.perch]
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
[tool.perch]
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
[tool.perch]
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
[tool.perch]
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


@pytest.mark.issue(1104)
def test_dry_run_uses_layer_hooks_and_marks_a_missing_hook() -> None:
    """Kida does not ship a hook. Pounce does. Chirp's hook is in this repo."""
    plan = plan_bundle(read_project(OLLAMA))
    rendered = plan.format()
    hook = HOOK.read_text(encoding="utf-8")
    assert 'collect_data_files("chirp")' in hook
    assert 'copy_metadata("bengal-chirp")' in hook
    assert "chirp.templating.returns" not in hook
    assert "chirp.app" not in hook
    kida = next(layer for layer in plan.layers if layer.package == "kida")
    pounce = next(layer for layer in plan.layers if layer.package == "pounce")
    chirp_layer = next(layer for layer in plan.layers if layer.package == "chirp")
    assert kida.fallback
    assert not pounce.fallback
    assert chirp_layer.hook_dir == HOOK.parent
    assert "kida-templates: FALLBACK" in rendered
    assert f"bengal-pounce: hook {pounce.hook_dir}" in rendered
    assert f"bengal-chirp: hook {chirp_layer.hook_dir}" in rendered
    pairs = list(zip(plan.args, plan.args[1:], strict=False))
    assert ("--copy-metadata", "kida-templates") in pairs
    assert ("--collect-data", "kida") in pairs
    assert ("--collect-submodules", "kida") in pairs
    assert ("--additional-hooks-dir", str(pounce.hook_dir)) in pairs
    assert ("--additional-hooks-dir", str(chirp_layer.hook_dir)) in pairs
    assert ("--copy-metadata", "bengal-chirp") not in pairs
    assert ("--copy-metadata", "bengal-pounce") not in pairs


@pytest.mark.issue(1104)
def test_entry_escape_hatch_is_not_called(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text(
        "def main():\n    raise RuntimeError('planning must not call the entry point')\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.perch]
entry = "main:main"
name = "Notes"
bundle-id = "com.example.notes"
""".strip(),
        encoding="utf-8",
    )
    project = read_project(tmp_path)
    assert project.kind == "entry"
    plan = plan_bundle(project)
    assert plan.derived.entry_called is False
    assert "from main import main" in plan.entry_source
    assert "entry escape hatch" in plan.format()
    assert "RuntimeError" not in plan.format()


def _notes_table(table: str) -> str:
    return f"""
{table}
entry = "main:main"
name = "Notes"
bundle-id = "com.example.notes"
""".strip()


@pytest.mark.issue(1127)
def test_perch_config_table_does_not_warn(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(_notes_table("[tool.perch]"), encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        project = read_project(tmp_path)
    assert project.kind == "entry"
    assert project.name == "Notes"


@pytest.mark.issue(1127)
@pytest.mark.parametrize(
    "table",
    ["[tool.chirp-desktop]", "[tool.chirp.desktop]"],
)
def test_deprecated_config_tables_warn(
    tmp_path: Path, table: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(_notes_table(table), encoding="utf-8")
    with pytest.warns(DeprecationWarning, match="is deprecated") as recorded:
        project = read_project(tmp_path)
    message = str(recorded[0].message)
    assert table in message
    assert "[tool.perch]" in message
    assert table in capsys.readouterr().err
    assert project.kind == "entry"
    assert project.name == "Notes"


def test_legacy_config_table_still_loads(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        _notes_table("[tool.chirp-desktop]"),
        encoding="utf-8",
    )
    with pytest.warns(DeprecationWarning, match=r"\[tool\.chirp-desktop\]"):
        project = read_project(tmp_path)
    assert project.kind == "entry"
    assert project.name == "Notes"
    both = """
[tool.perch]
entry = "main:main"
name = "Notes"
bundle-id = "com.example.notes"

[tool.chirp-desktop]
app = "app:app"
name = "Other"
bundle-id = "com.example.other"
"""
    (tmp_path / "pyproject.toml").write_text(both.strip(), encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        with pytest.raises(ValueError, match="only one"):
            read_project(tmp_path)


def test_app_plan_adds_template_and_static_dirs_from_the_app(tmp_path: Path) -> None:
    templates = tmp_path / "templates"
    static = tmp_path / "static"
    templates.mkdir()
    static.mkdir()
    (tmp_path / "app.py").write_text(
        "from chirp import App, AppConfig\n"
        "app = App(AppConfig(template_dir='templates', static_dir='static', htmx=False))\n"
        "@app.route('/')\n"
        "def index():\n"
        "    return 'ok'\n"
        "@app.route('/save', methods=['POST'])\n"
        "def save():\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.perch]
app = "app:app"
name = "Notes"
bundle-id = "com.example.notes"
""".strip(),
        encoding="utf-8",
    )
    plan = plan_bundle(read_project(tmp_path))
    assert ("GET", "/") in plan.derived.routes
    assert ("POST", "/save") in plan.derived.routes
    rendered = " ".join(plan.args)
    assert f"{templates.resolve()}:templates" in rendered
    assert f"{static.resolve()}:static" in rendered
    assert "desktop managed_assets: bundle" in plan.format()


def test_plan_carries_folders_that_plugin_loaders_read(tmp_path: Path) -> None:
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "player.plume").write_text("@plume 1\n", encoding="utf-8")
    (pages / "albums.json").write_text("[]", encoding="utf-8")
    (tmp_path / "templates").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        '[tool.perch]\napp = "loader_app:app"\nname = "Loader App"\nbundle-id = "dev.chirp.loader-app"\n',
        encoding="utf-8",
    )
    (tmp_path / "loader_app.py").write_text(
        "from pathlib import Path\n"
        "from chirp import App, AppConfig\n"
        "HERE = Path(__file__).parent\n"
        "class PagesLoader:\n"
        "    def get_source(self, name):\n"
        "        raise LookupError(name)\n"
        "    def list_templates(self):\n"
        "        return []\n"
        "    def bundle_dirs(self):\n"
        "        return (HERE / 'pages',)\n"
        "class Plain:\n"
        "    def get_source(self, name):\n"
        "        raise LookupError(name)\n"
        "    def list_templates(self):\n"
        "        return []\n"
        "app = App(AppConfig(template_dir=HERE / 'templates', static_dir=None))\n"
        "app.add_loader(PagesLoader())\n"
        "app.add_loader(Plain())\n"
        "@app.route('/')\n"
        "def index():\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    plan = plan_bundle(read_project(tmp_path))
    assert plan.derived.resource_dirs == (pages,)
    assert f"{pages.resolve()}:pages" in plan.args
    assert sum(arg.startswith(f"{pages.resolve()}:") for arg in plan.args) == 1
    assert "loader resources:" in plan.format()
