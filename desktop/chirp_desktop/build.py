"""Plan a macOS .app, and build it when the host is Darwin.

``plan_bundle`` imports an ``app`` project and reads its routes, templates, and
static directory through ``chirp.packaging``. Chirp's own PyInstaller hook
collects the framework. Kida and Pounce contribute their hooks when those
packages ship one. A missing hook becomes a marked fallback, not a handwritten
list of that layer's modules. Linux CI asserts the plan. ``build_bundle``
writes the entry and runs PyInstaller only on macOS.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import os
import shutil
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from chirp.packaging import IDENTITY, collect_bundle
from chirp_desktop.cli import Project
from chirp_desktop.offline import bundled_assets_mode

# The frozen app imports these desktop modules directly. They are this
# package, not Chirp, Kida, or Pounce internals. An editable install still
# needs them named because PyInstaller does not follow a PEP 660 finder.
_DESKTOP_HIDDEN_IMPORTS = (
    "chirp_desktop.bridge",
    "chirp_desktop.offline",
    "chirp_desktop.headless",
    "chirp_desktop.host",
    "chirp_desktop.native",
    "chirp_desktop.plume_app",
    "chirp_desktop.session",
)
_DESKTOP_EXCLUDES = (
    "chirp_desktop.build",
    "chirp_desktop.cli",
    "chirp_desktop.smoke",
)
# FALLBACK: Kida and Pounce ship PyInstaller hooks in their own repositories.
# Until a hook is installed, collect the whole package. Do not list their modules.
_LAYER_PACKAGES = (
    ("kida", "kida-templates"),
    ("pounce", "bengal-pounce"),
)


@dataclass(frozen=True, slots=True)
class LayerHook:
    """One framework layer, either its hook directory or a marked fallback."""

    package: str
    distribution: str
    hook_dir: Path | None

    @property
    def fallback(self) -> bool:
        return self.hook_dir is None


@dataclass(frozen=True, slots=True)
class DerivedApp:
    """What ``plan_bundle`` read from the project."""

    kind: Literal["app", "entry"]
    routes: tuple[tuple[str, str], ...]
    template_dirs: tuple[Path, ...]
    static_dirs: tuple[Path, ...]
    managed_assets: str
    desktop_managed_assets: str
    entry_called: bool
    resource_dirs: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class BundlePlan:
    """One PyInstaller invocation that would produce ``output`` on a Mac."""

    output: Path
    work: Path
    entry_source: str
    args: tuple[str, ...]
    smoke: Path | None
    derived: DerivedApp
    layers: tuple[LayerHook, ...]
    icon_source: Path | None = None
    icon: Path | None = None
    icon_file: str | None = None

    def format(self) -> str:
        lines = [
            f"{IDENTITY.command} dry-run",
            f"host: {sys.platform}",
            "bundle: macOS .app via PyInstaller --windowed --onedir; built only on Darwin",
            f"output: {self.output}",
            f"script: {self.work / 'desktop_main.py'}",
            *_derived_lines(self.derived),
            "layers:",
            *(_layer_line(layer) for layer in self.layers),
        ]
        if self.icon_source is not None:
            lines.append(f"icon source: {self.icon_source}")
        if self.icon_file is not None:
            # PyInstaller copies the .icns and records this Info.plist key.
            lines.append(f"CFBundleIconFile: {self.icon_file}")
        lines.extend(
            [
                "pyinstaller:",
                *(f"  {arg}" for arg in self.args),
                "entry:",
                self.entry_source.rstrip(),
                "",
            ]
        )
        return "\n".join(lines)


def plan_bundle(project: Project, smoke: Path | None = None) -> BundlePlan:
    """Return the macOS bundle plan. Does not write a bundle.

    An ``app`` project is imported so the plan can list its routes and asset
    directories. An ``entry`` project is not called.
    """
    if smoke is not None and project.kind == "entry":
        raise ValueError(
            "This project supplies its own entry point, so it owns --smoke-test. "
            "Omit --smoke. Launch the built app with --smoke-test instead."
        )
    if smoke is not None:
        _require_verify(smoke)

    derived, extra = _derive(project)
    layers = layer_hooks()
    work = project.root / "build" / IDENTITY.command / str(sysconfig.get_config_var("SOABI"))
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
        "--paths",
        str(_desktop_package_root()),
        "--osx-bundle-identifier",
        project.bundle_id,
    ]
    for layer in layers:
        if layer.hook_dir is not None:
            args.extend(["--additional-hooks-dir", str(layer.hook_dir)])
        else:
            # FALLBACK: the layer has no hook. Collect the package; do not name its modules.
            args.extend(["--copy-metadata", layer.distribution])
            args.extend(["--collect-data", layer.package])
            args.extend(["--collect-submodules", layer.package])
    # uv's editable install is invisible to PyInstaller's graph. Search the
    # real source trees and collect chirp_desktop so ``--service`` can import it.
    planned = {args[k + 1] for k, item in enumerate(args[:-1]) if item == "--paths"}
    for root in _analysis_paths():
        if str(root) not in planned:
            args.extend(["--paths", str(root)])
    args.extend(["--collect-submodules", IDENTITY.import_name])
    args.extend(["--collect-data", IDENTITY.import_name])
    for module in _DESKTOP_HIDDEN_IMPORTS:
        args.extend(["--hidden-import", module])
    # The frozen app serves pages. It does not rebuild itself, and collecting
    # the builder pulls PyInstaller and setuptools into the bundle.
    for module in _DESKTOP_EXCLUDES:
        args.extend(["--exclude-module", module])
    icon_path, icon_file = _planned_icon(project, work)
    if icon_path is not None:
        args.extend(["--icon", str(icon_path)])
    # The markdown extra resolves syntax lexers by import name at render time.
    if importlib.util.find_spec("rosettes") is not None:
        for package in ("rosettes.lexers", "rosettes.formatters"):
            args.extend(["--collect-submodules", package])
    for resource in (*project.resources, *extra):
        args.extend(["--add-data", f"{resource.source}:{resource.dest}"])
    return BundlePlan(
        output=output,
        work=work,
        entry_source=_entry_source(project, smoke is not None),
        args=tuple(args),
        smoke=smoke,
        derived=derived,
        layers=layers,
        icon_source=project.icon,
        icon=icon_path,
        icon_file=icon_file,
    )


def layer_hooks() -> tuple[LayerHook, ...]:
    """Chirp's hook, then Kida and Pounce when they ship one."""
    chirp_hook = _package_dir("chirp") / "__pyinstaller"
    if not (chirp_hook / "hook-chirp.py").is_file():
        raise ValueError(
            "Chirp's PyInstaller hook is missing. Reinstall bengal-chirp from this checkout."
        )
    layers = [LayerHook("chirp", "bengal-chirp", chirp_hook)]
    for package, distribution in _LAYER_PACKAGES:
        layers.append(LayerHook(package, distribution, _installed_hook_dir(package, distribution)))
    return tuple(layers)


def _installed_hook_dir(package: str, distribution: str) -> Path | None:
    """Return a layer's hook directory, or None when that layer has not shipped one."""
    spec = importlib.util.find_spec(package)
    origin = None if spec is None else spec.origin
    if origin:
        package_dir = Path(origin).resolve().parent
        for folder in ("__pyinstaller", "_pyinstaller"):
            hook_dir = package_dir / folder
            if hook_dir.is_dir() and any(hook_dir.glob("hook-*.py")):
                return hook_dir
    try:
        from importlib.metadata import entry_points

        found = entry_points(group="pyinstaller40")
    except ImportError, TypeError:
        return None
    target = distribution.lower()
    for entry in found:
        dist = getattr(entry, "dist", None)
        dist_name = "" if dist is None else str(getattr(dist, "name", "")).lower()
        if dist_name != target:
            continue
        try:
            loaded = entry.load()
            candidate = Path(loaded() if callable(loaded) else loaded)
        except AttributeError, OSError, RuntimeError, TypeError, ValueError:
            continue
        if candidate.is_dir() and any(candidate.glob("hook-*.py")):
            return candidate
    return None


def _derive(project: Project) -> tuple[DerivedApp, tuple]:
    """Read an app project. Leave an entry project uncalled."""
    from chirp_desktop.cli import Resource

    if project.kind == "entry":
        derived = DerivedApp(
            kind="entry",
            routes=(),
            template_dirs=(),
            static_dirs=(),
            managed_assets="owned by the entry point",
            desktop_managed_assets="owned by the entry point",
            entry_called=False,
        )
        return derived, ()
    app = _load_app(project)
    bundle = collect_bundle(app)
    template_dirs = tuple(
        _resolve_project_path(project.root, path) for path in bundle.template_dirs
    )
    static_dirs = ()
    if bundle.static_dir is not None:
        static = _resolve_project_path(project.root, bundle.static_dir)
        if static.exists():
            static_dirs = (static,)
    resource_dirs = tuple(
        path
        for path in (_resolve_project_path(project.root, item) for item in bundle.resource_dirs)
        if path.is_dir()
    )
    derived = DerivedApp(
        kind="app",
        routes=tuple((",".join(route.methods), route.path) for route in bundle.routes),
        template_dirs=tuple(path for path in template_dirs if path.exists()),
        static_dirs=static_dirs,
        managed_assets=bundle.managed_assets,
        desktop_managed_assets=bundled_assets_mode(app),
        entry_called=False,
        resource_dirs=resource_dirs,
    )
    return derived, _extra_resources(project, derived, Resource)


def _load_app(project: Project):
    from chirp import App

    with _imported_project(project) as module:
        try:
            app = getattr(module, project.attribute)
        except AttributeError as exc:
            raise ValueError(
                f"{project.module}:{project.attribute} is not an attribute of the module."
            ) from exc
    if not isinstance(app, App):
        raise TypeError(
            f"{project.module}:{project.attribute} must be a chirp App. "
            "Use entry when the project owns the window."
        )
    return app


@contextmanager
def _imported_project(project: Project):
    """Import the project's module without keeping a different project's module cached."""
    root = str(project.root)
    inserted = root not in sys.path
    if inserted:
        sys.path.insert(0, root)
    top = project.module.split(".", 1)[0]
    saved = {
        name: sys.modules.pop(name)
        for name in list(sys.modules)
        if name == top or name.startswith(top + ".")
    }
    try:
        yield importlib.import_module(project.module)
    finally:
        for name in list(sys.modules):
            if name == top or name.startswith(top + "."):
                sys.modules.pop(name, None)
        sys.modules.update(saved)
        if inserted and root in sys.path:
            sys.path.remove(root)


def _resolve_project_path(root: Path, path: Path) -> Path:
    if path.is_absolute():
        return path
    return root / path


def _extra_resources(project: Project, derived: DerivedApp, resource_type: type) -> tuple:
    existing = {resource.source.resolve() for resource in project.resources}
    extra = []
    for path in (*derived.template_dirs, *derived.static_dirs, *derived.resource_dirs):
        resolved = path.resolve()
        if resolved in existing or not resolved.exists():
            continue
        existing.add(resolved)
        try:
            dest = resolved.relative_to(project.root).as_posix()
        except ValueError:
            dest = resolved.name
        extra.append(resource_type(resolved, dest))
    return tuple(extra)


def _derived_lines(derived: DerivedApp) -> list[str]:
    lines = ["app:"]
    if derived.kind == "entry":
        lines.append("  entry escape hatch: the entry point was not called")
        lines.append("  routes: declared by the entry point")
        lines.append(f"  config: {IDENTITY.config_table}")
        return lines
    lines.append(f"  routes: {len(derived.routes)}")
    lines.extend(f"    {methods} {path}" for methods, path in derived.routes)
    if derived.template_dirs:
        lines.extend(f"  template: {path}" for path in derived.template_dirs)
    else:
        lines.append("  template: absent")
    if derived.static_dirs:
        lines.extend(f"  static: {path}" for path in derived.static_dirs)
    else:
        lines.append("  static: absent")
    lines.extend(f"  loader resources: {path}" for path in derived.resource_dirs)
    lines.append(f"  managed_assets: {derived.managed_assets}")
    lines.append(f"  desktop managed_assets: {derived.desktop_managed_assets}")
    return lines


def _layer_line(layer: LayerHook) -> str:
    if layer.hook_dir is not None:
        return f"  {layer.distribution}: hook {layer.hook_dir}"
    return (
        f"  {layer.distribution}: FALLBACK no PyInstaller hook installed; "
        "copy-metadata, collect-data, and collect-submodules only"
    )


def _package_dir(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    origin = None if spec is None else spec.origin
    if not origin:
        raise ValueError(f"Could not find the {name} package.")
    return Path(origin).resolve().parent


def build_bundle(project: Project, smoke: Path | None = None, *, dry_run: bool = False) -> Path:
    """Build ``dist/<name>.app`` on macOS. ``dry_run`` returns the planned path."""
    plan = plan_bundle(project, smoke)
    if dry_run:
        return plan.output
    if sys.platform != "darwin":
        raise ValueError(
            "Building a macOS .app requires Darwin. "
            f"This host is {sys.platform}. Run `{IDENTITY.command} build --dry-run` "
            "to inspect the plan, then run the build on a Mac."
        )
    try:
        from PyInstaller.__main__ import run
    except ModuleNotFoundError as exc:
        raise ValueError(
            f"Install pyinstaller==6.22.3 in the app environment ({IDENTITY.distribution}[build])."
        ) from exc

    plan.work.mkdir(parents=True, exist_ok=True)
    if project.icon is not None and project.icon.suffix.lower() == ".png":
        _render_icns(project.icon, plan.work / "AppIcon.icns")
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(plan.work / "cache"))
    if plan.smoke is not None:
        shutil.copyfile(plan.smoke, plan.work / "_desktop_verify.py")
    entry = plan.work / "desktop_main.py"
    entry.write_text(plan.entry_source, encoding="utf-8")
    run([*plan.args, str(entry)])
    if plan.icon is not None and plan.icon_file is not None:
        _assign_bundle_icon(plan.output, plan.icon, plan.icon_file)
    return plan.output


def _analysis_paths() -> tuple[Path, ...]:
    """Source roots PyInstaller should search for editable local packages."""
    roots: list[Path] = []
    for name in ("chirp", IDENTITY.import_name):
        spec = importlib.util.find_spec(name)
        origin = None if spec is None else spec.origin
        package_dir = Path(origin).resolve().parent if origin else None
        if (
            package_dir is None
            or package_dir.name != name
            or not (package_dir / "__init__.py").is_file()
        ):
            raise ValueError(
                f"{IDENTITY.command} could not find the {name} package source to pass "
                "to PyInstaller. Install the local checkout (an editable install is fine) "
                f"so {name}/__init__.py is a real file."
            )
        root = package_dir.parent
        if root not in roots:
            roots.append(root)
    return tuple(roots)


def _desktop_package_root() -> Path:
    """Directory PyInstaller should search so an editable install is collected.

    ``uv pip install -e`` is a PEP 660 editable install. Its finder is not
    visible to PyInstaller, so the frozen app misses ``chirp_desktop.host``
    and ``chirp_desktop.session``. ``--paths`` has to be the directory that
    contains the ``chirp_desktop`` package.
    """
    spec = importlib.util.find_spec(IDENTITY.import_name)
    origin = spec.origin if spec is not None else None
    if origin:
        package_dir = Path(origin).resolve().parent
        if package_dir.name == IDENTITY.import_name and (package_dir / "__init__.py").is_file():
            return package_dir.parent
    raise ValueError(
        f"{IDENTITY.command} could not find the {IDENTITY.import_name} package source to pass "
        f"to PyInstaller. Install {IDENTITY.distribution} from desktop/ "
        f"so {IDENTITY.import_name}/__init__.py is a real file. An editable install is fine."
    )


def _planned_icon(project: Project, work: Path) -> tuple[Path | None, str | None]:
    source = project.icon
    if source is None:
        return None, None
    if source.suffix.lower() == ".icns":
        return source, source.name
    return work / "AppIcon.icns", "AppIcon.icns"


_ICONSET_SIZES = (
    (16, "icon_16x16.png"),
    (32, "icon_16x16@2x.png"),
    (32, "icon_32x32.png"),
    (64, "icon_32x32@2x.png"),
    (128, "icon_128x128.png"),
    (256, "icon_128x128@2x.png"),
    (256, "icon_256x256.png"),
    (512, "icon_256x256@2x.png"),
    (512, "icon_512x512.png"),
    (1024, "icon_512x512@2x.png"),
)


def _render_icns(png: Path, dest: Path) -> None:
    """Build an .icns with sips and iconutil. macOS only."""
    if sys.platform != "darwin":
        raise ValueError("Generating an .icns from a PNG requires macOS (sips and iconutil).")
    if shutil.which("sips") is None or shutil.which("iconutil") is None:
        raise ValueError("Generating an .icns requires sips and iconutil, which ship with macOS.")
    iconset = dest.with_suffix(".iconset")
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)
    for size, name in _ICONSET_SIZES:
        _run(
            [
                "sips",
                "-z",
                str(size),
                str(size),
                str(png),
                "--out",
                str(iconset / name),
            ]
        )
    _run(["iconutil", "-c", "icns", str(iconset), "-o", str(dest)])


def _assign_bundle_icon(app: Path, icon: Path, icon_file: str) -> None:
    """Copy the .icns into the bundle and set ``CFBundleIconFile``."""
    resources = app / "Contents" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    target = resources / icon_file
    if not target.is_file():
        shutil.copyfile(icon, target)
    plist = app / "Contents" / "Info.plist"
    if not plist.is_file():
        raise ValueError(f"PyInstaller did not write {plist}.")
    probe = _run(["plutil", "-extract", "CFBundleIconFile", "raw", str(plist)], check=False)
    verb = "-replace" if probe.returncode == 0 else "-insert"
    _run(["plutil", verb, "CFBundleIconFile", "-string", icon_file, str(plist)])


def _run(argv: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, check=check, capture_output=True, text=True)  # noqa: S603
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        command = argv[0]
        raise ValueError(f"{command} failed. {detail}".strip()) from exc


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


def _run_app_call(project: Project, *, ready: bool) -> str:
    parts = [
        "application",
        f"title={project.name!r}",
        f"bundle_id={project.bundle_id!r}",
        f"single_instance={project.single_instance!r}",
    ]
    if ready:
        parts.append("on_ready=verify")
    return f"run_app({', '.join(parts)})"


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
                f"    result = {_run_app_call(project, ready=True)}",
                '    sys.stdout.write(json.dumps(result) + "\\n")',
                "else:",
                f"    {_run_app_call(project, ready=False)}",
            ]
        )
    else:
        lines.extend(["else:", f"    {_run_app_call(project, ready=False)}"])
    lines.append("")
    return "\n".join(lines)
