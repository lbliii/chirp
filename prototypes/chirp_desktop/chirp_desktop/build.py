"""Plan a macOS .app, and build it when the host is Darwin.

``plan_bundle`` is pure: it checks the project and returns the PyInstaller
arguments and the generated entry script. Linux CI asserts that plan.
``build_bundle`` writes the entry and runs PyInstaller only on macOS.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import shutil
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

from chirp_desktop.cli import Project


@dataclass(frozen=True, slots=True)
class BundlePlan:
    """One PyInstaller invocation that would produce ``output`` on a Mac."""

    output: Path
    work: Path
    entry_source: str
    args: tuple[str, ...]
    smoke: Path | None

    def format(self) -> str:
        lines = [
            "chirp-desktop dry-run",
            f"host: {sys.platform}",
            "bundle: macOS .app via PyInstaller --windowed --onedir; built only on Darwin",
            f"output: {self.output}",
            f"script: {self.work / 'desktop_main.py'}",
            "pyinstaller:",
            *(f"  {arg}" for arg in self.args),
            "entry:",
            self.entry_source.rstrip(),
            "",
        ]
        return "\n".join(lines)


def plan_bundle(project: Project, smoke: Path | None = None) -> BundlePlan:
    """Return the macOS bundle plan. Does not write files or import the app."""
    if smoke is not None and project.kind == "entry":
        raise ValueError(
            "This project supplies its own entry point, so it owns --smoke-test. "
            "Omit --smoke. Launch the built app with --smoke-test instead."
        )
    if smoke is not None:
        _require_verify(smoke)

    work = project.root / "build" / "chirp-desktop" / str(sysconfig.get_config_var("SOABI"))
    output = project.root / "dist" / f"{project.name}.app"
    args = [
        "--name",
        project.name,
        "--windowed",
        "--onedir",
        "--noconfirm",
        "--distpath",
        str(project.root / "dist"),
        "--workpath",
        str(work),
        "--specpath",
        str(work),
        "--paths",
        str(project.root),
        "--osx-bundle-identifier",
        project.bundle_id,
        # Chirp's public names are lazy. Kida and Pounce read their metadata.
        "--hidden-import",
        "chirp.app",
        "--hidden-import",
        "chirp.templating.returns",
        "--copy-metadata",
        "bengal-chirp",
        "--copy-metadata",
        "bengal-pounce",
        "--copy-metadata",
        "kida-templates",
    ]
    for package in ("chirp", "pounce", "chirp_desktop"):
        args.extend(["--collect-data", package])
    # The markdown extra resolves syntax lexers by import name at render time.
    if importlib.util.find_spec("rosettes") is not None:
        for package in ("rosettes.lexers", "rosettes.formatters"):
            args.extend(["--collect-submodules", package])
    for resource in project.resources:
        args.extend(["--add-data", f"{resource.source}:{resource.dest}"])
    return BundlePlan(
        output=output,
        work=work,
        entry_source=_entry_source(project, smoke is not None),
        args=tuple(args),
        smoke=smoke,
    )


def build_bundle(project: Project, smoke: Path | None = None, *, dry_run: bool = False) -> Path:
    """Build ``dist/<name>.app`` on macOS. ``dry_run`` returns the planned path."""
    plan = plan_bundle(project, smoke)
    if dry_run:
        return plan.output
    if sys.platform != "darwin":
        raise ValueError(
            "Building a macOS .app requires Darwin. "
            f"This host is {sys.platform}. Run `chirp-desktop build --dry-run` "
            "to inspect the plan, then run the build on a Mac."
        )
    try:
        from PyInstaller.__main__ import run
    except ModuleNotFoundError as exc:
        raise ValueError(
            "Install pyinstaller==6.22.3 in the app environment (bengal-chirp-desktop[build])."
        ) from exc

    plan.work.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(plan.work / "cache"))
    if plan.smoke is not None:
        shutil.copyfile(plan.smoke, plan.work / "_desktop_verify.py")
    entry = plan.work / "desktop_main.py"
    entry.write_text(plan.entry_source, encoding="utf-8")
    run([*plan.args, str(entry)])
    return plan.output


def _require_verify(path: Path) -> None:
    if not path.is_file() or path.suffix != ".py":
        raise ValueError(f"--smoke must be a Python file that defines verify(window): {path}")
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        raise ValueError(f"--smoke file is not valid Python: {path}") from exc
    found = any(isinstance(node, ast.FunctionDef) and node.name == "verify" for node in tree.body)
    if not found:
        raise ValueError(f"{path} must define a top-level verify(window) function.")


def _entry_source(project: Project, smoke: bool) -> str:
    if project.kind == "entry":
        return "\n".join(
            (
                "from multiprocessing import freeze_support",
                "freeze_support()",
                f"from {project.module} import {project.attribute}",
                f"{project.attribute}()",
                "",
            )
        )
    lines = [
        "from multiprocessing import freeze_support",
        "freeze_support()",
        f"from {project.module} import {project.attribute} as application",
        "from chirp_desktop.host import run_app",
    ]
    if smoke:
        lines.extend(
            [
                "import json",
                "import sys",
                "from _desktop_verify import verify",
                "",
                'if "--smoke-test" in sys.argv:',
                f"    result = run_app(application, title={project.name!r}, on_ready=verify)",
                '    sys.stdout.write(json.dumps(result) + "\\n")',
                "else:",
                f"    run_app(application, title={project.name!r})",
            ]
        )
    else:
        lines.append(f"run_app(application, title={project.name!r})")
    lines.append("")
    return "\n".join(lines)
