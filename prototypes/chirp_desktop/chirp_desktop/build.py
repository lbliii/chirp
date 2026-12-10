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

# ``from chirp import App`` is lazy, and an editable install does not put a
# normal file on PyInstaller's module graph. These names are what the
# windowless ``--service`` entry imports while the fixture renders.
_SERVICE_HIDDEN_IMPORTS = (
    "chirp.config",
    "chirp.http.request",
    "chirp.realtime.events",
    "chirp.realtime.sse",
    "chirp.templating.integration",
    "chirp_desktop.assets",
    "chirp_desktop.headless",
    "chirp_desktop.host",
    "chirp_desktop.session",
)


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
    # uv's editable install is invisible to PyInstaller's graph. Search the
    # real source trees and collect chirp_desktop so ``--service`` can import it.
    for root in _analysis_paths():
        args.extend(["--paths", str(root)])
    args.extend(["--collect-submodules", "chirp_desktop"])
    for module in _SERVICE_HIDDEN_IMPORTS:
        args.extend(["--hidden-import", module])
    # The frozen app serves pages. It does not rebuild itself, and collecting
    # the builder pulls PyInstaller and setuptools into the bundle.
    for module in ("chirp_desktop.build", "chirp_desktop.cli", "chirp_desktop.smoke"):
        args.extend(["--exclude-module", module])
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


def _analysis_paths() -> tuple[Path, ...]:
    """Source roots PyInstaller should search for editable local packages."""
    roots: list[Path] = []
    for name in ("chirp", "chirp_desktop"):
        spec = importlib.util.find_spec(name)
        origin = None if spec is None else spec.origin
        package_dir = Path(origin).resolve().parent if origin else None
        if (
            package_dir is None
            or package_dir.name != name
            or not (package_dir / "__init__.py").is_file()
        ):
            raise ValueError(
                f"chirp-desktop could not find the {name} package source to pass "
                "to PyInstaller. Install the local checkout (an editable install is fine) "
                f"so {name}/__init__.py is a real file."
            )
        root = package_dir.parent
        if root not in roots:
            roots.append(root)
    return tuple(roots)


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
        "import sys",
        "import time",
        "from multiprocessing import freeze_support",
        "",
        "_started = time.perf_counter()",
        "freeze_support()",
        f"from {project.module} import {project.attribute} as application",
        "from chirp_desktop.headless import serve_headless",
        "from chirp_desktop.host import run_app",
        "",
        'if "--service" in sys.argv:',
        "    serve_headless(application, started=_started)",
    ]
    if smoke:
        lines.extend(
            [
                'elif "--smoke-test" in sys.argv:',
                "    import json",
                "    from _desktop_verify import verify",
                f"    result = run_app(application, title={project.name!r}, on_ready=verify)",
                '    sys.stdout.write(json.dumps(result) + "\\n")',
                "else:",
                f"    run_app(application, title={project.name!r})",
            ]
        )
    else:
        lines.extend(["else:", f"    run_app(application, title={project.name!r})"])
    lines.append("")
    return "\n".join(lines)
