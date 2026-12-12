"""``perch run``, ``perch build``, and ``perch smoke`` for one local project."""

from __future__ import annotations

import argparse
import importlib
import keyword
import re
import struct
import sys
import tomllib
import warnings
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from chirp.packaging import IDENTITY

_PACKAGE_RESOURCE = "package:"
_CONFIG_KEYS = frozenset(
    {"app", "entry", "name", "bundle-id", "resources", "icon", "single-instance"}
)
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, slots=True)
class Resource:
    """One file or directory copied into the bundle."""

    source: Path
    dest: str


@dataclass(frozen=True, slots=True)
class Project:
    """The documented ``[tool.perch]`` table for one app."""

    root: Path
    kind: Literal["app", "entry"]
    module: str
    attribute: str
    name: str
    bundle_id: str
    resources: tuple[Resource, ...]
    icon: Path | None = None
    single_instance: bool = True


def read_project(directory: Path) -> Project:
    """Load and validate the desktop table from ``directory/pyproject.toml``."""
    root = directory.resolve()
    manifest = root / "pyproject.toml"
    try:
        with manifest.open("rb") as stream:
            document = tomllib.load(stream)
    except FileNotFoundError as exc:
        raise ValueError(f"Add {IDENTITY.config_table} to {manifest}.") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{manifest} is not valid TOML.") from exc
    config = _desktop_table(document, manifest)
    unknown = set(config) - _CONFIG_KEYS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown desktop setting in {manifest}: {names}.")

    has_app = "app" in config
    has_entry = "entry" in config
    if has_app == has_entry:
        raise ValueError(
            "Set exactly one of app or entry. "
            "app = 'module:attribute' opens that Chirp app in the desktop window. "
            "entry = 'module:callable' packages an app that already owns its window, "
            "for example a native save dialog."
        )
    kind: Literal["app", "entry"] = "app" if has_app else "entry"
    module, attribute = _target(str(config["app" if has_app else "entry"]))
    name = config.get("name", "")
    if not isinstance(name, str) or not name.strip() or name != name.strip() or name in {".", ".."}:
        raise ValueError("Set name to the display name of the app, without path separators.")
    if any(char in name for char in "/\\:"):
        raise ValueError("Set name to the display name of the app, without path separators.")
    bundle_id = config.get("bundle-id", "")
    if not isinstance(bundle_id, str) or not re.fullmatch(
        r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", bundle_id
    ):
        raise ValueError(
            "Set bundle-id to a reverse-domain identifier, for example com.example.notes."
        )
    resources = _resources(root, config.get("resources", []), manifest)
    icon = _icon_from_config(root, config.get("icon"), manifest)
    single_instance = config.get("single-instance", True)
    if type(single_instance) is not bool:
        raise ValueError("Set single-instance to true or false.")
    return Project(
        root,
        kind,
        module,
        attribute,
        name,
        bundle_id,
        resources,
        icon,
        single_instance=single_instance,
    )


def _warn_deprecated(message: str) -> None:
    """Warn once on stderr. ``DeprecationWarning`` is hidden for this module."""
    warnings.warn(message, DeprecationWarning, stacklevel=2)
    sys.stderr.write(f"warning: {message}\n")


def _config_candidates(tool: dict[str, Any]) -> list[tuple[str, Any]]:
    found: list[tuple[str, Any]] = []
    current = tool.get(IDENTITY.config_key)
    if current is not None:
        found.append((IDENTITY.config_table, current))
    parent = tool.get(IDENTITY.config_parent)
    interim = parent.get(IDENTITY.config_child) if isinstance(parent, dict) else None
    if interim is not None:
        found.append((IDENTITY.interim_config_table, interim))
    legacy = tool.get(IDENTITY.legacy_config_key)
    if legacy is not None:
        found.append((IDENTITY.legacy_config_table, legacy))
    return found


def _desktop_table(document: dict[str, Any], manifest: Path) -> dict[str, Any]:
    """Read ``[tool.perch]``, or a deprecated table with a warning."""
    tool = document.get("tool", {})
    if not isinstance(tool, dict):
        raise TypeError(f"[tool] must be a TOML table in {manifest}.")
    found = _config_candidates(tool)
    if len(found) > 1:
        names = " or ".join(table for table, _value in found)
        raise ValueError(f"Set only one of {names} in {manifest}.")
    if not found:
        raise ValueError(f"Add {IDENTITY.config_table} to {manifest}.")
    table, config = found[0]
    if not isinstance(config, dict):
        raise TypeError(f"{table} must be a TOML table in {manifest}.")
    if table != IDENTITY.config_table:
        _warn_deprecated(
            f"{table} is deprecated and will be removed in the next minor release. "
            f"Use {IDENTITY.config_table}."
        )
    return config


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog=IDENTITY.command,
        description=f"Open and package a Chirp app as a macOS window ({IDENTITY.product}).",
    )
    subcommands = parser.add_subparsers(dest="action", required=True)
    run = subcommands.add_parser("run", help="Open the configured Chirp app in a local window.")
    build = subcommands.add_parser("build", help="Bundle the configured Chirp app as a macOS .app.")
    smoke = subcommands.add_parser(
        "smoke",
        help=(
            "Build a macOS arm64 .app and run the windowless frozen smoke. "
            "Records size and startup. Does not enforce budgets."
        ),
    )
    for command in (run, build, smoke):
        command.add_argument(
            "--project",
            type=Path,
            default=Path.cwd(),
            help="Project directory containing pyproject.toml.",
        )
    smoke.add_argument(
        "--output",
        type=Path,
        default=Path("desktop-smoke.json"),
        help="Where to write the chirp.desktop-smoke/1 report.",
    )
    build.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the macOS bundle plan without running PyInstaller.",
    )
    build.add_argument(
        "--smoke",
        type=Path,
        metavar="FILE",
        help="Embed a module that defines verify(window), used when the app is launched with --smoke-test.",
    )
    build.add_argument(
        "--icon",
        type=Path,
        help="1024x1024 PNG or .icns for the bundle. Overrides icon in pyproject.toml.",
    )
    args = parser.parse_args(argv)
    try:
        project = read_project(args.project)
        if args.action == "build" and args.icon is not None:
            project = replace(project, icon=validate_icon(args.icon))
        if args.action == "build":
            from chirp_desktop.build import build_bundle, plan_bundle

            if args.dry_run:
                sys.stdout.write(plan_bundle(project, args.smoke).format())
                return
            bundle = build_bundle(project, args.smoke)
            sys.stdout.write(f"{bundle}\n")
            return
        if args.action == "smoke":
            from chirp_desktop.smoke import SmokeError, note_failure, run_frozen_smoke

            try:
                run_frozen_smoke(project, args.output)
            except SmokeError as exc:
                note_failure(exc)
                parser.exit(1, f"{IDENTITY.command}: {exc}\n")
            return
        _run(project)
    except (OSError, ValueError, TypeError, ImportError, AttributeError) as exc:
        parser.exit(1, f"{IDENTITY.command}: {exc}\n")


def deprecated_main(argv: list[str] | None = None) -> None:
    """Deprecated console script. Warns, then runs the supported command."""
    _warn_deprecated(
        f"{IDENTITY.deprecated_command} is deprecated and will be removed in the "
        f"next minor release. Use {IDENTITY.command}."
    )
    main(argv)


def _run(project: Project) -> None:
    sys.path.insert(0, str(project.root))
    target = getattr(importlib.import_module(project.module), project.attribute)
    if project.kind == "entry":
        target()
        return
    from chirp_desktop.host import run_app

    run_app(
        target,
        title=project.name,
        bundle_id=project.bundle_id,
        single_instance=project.single_instance,
    )


def _target(spec: str) -> tuple[str, str]:
    module, separator, attribute = spec.partition(":")
    parts = [*module.split("."), attribute] if separator else []
    if not parts or not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts):
        raise ValueError(
            "Set app or entry to an importable module:attribute, for example 'app:app'."
        )
    return module, attribute


def _resources(root: Path, raw: object, manifest: Path) -> tuple[Resource, ...]:
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        raise ValueError(
            f"Set resources in {manifest} to an array of project-relative paths or package: paths."
        )
    package_root = Path(__file__).resolve().parent
    collected: list[Resource] = []
    for item in raw:
        if item.startswith(_PACKAGE_RESOURCE):
            relative = Path(item.removeprefix(_PACKAGE_RESOURCE))
            source = package_root / relative
            dest = relative.as_posix()
        else:
            relative = Path(item)
            source = root / relative
            dest = relative.as_posix() if (root / relative).is_dir() else _file_dest(relative)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or not relative.parts
            or not source.resolve().is_relative_to(
                package_root if item.startswith(_PACKAGE_RESOURCE) else root
            )
        ):
            raise ValueError(
                f"Resource must stay inside its project or the desktop package: {item}"
            )
        if not source.exists():
            raise ValueError(f"Missing desktop resource {item}, expected at {source}.")
        collected.append(Resource(source.resolve(), dest))
    return tuple(collected)


def validate_icon(path: Path) -> Path:
    """Return a resolved 1024x1024 PNG or ``.icns`` file."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ValueError(f"Icon file not found: {path}.")
    _validate_icon_file(resolved)
    return resolved


def _icon_from_config(root: Path, raw: object, manifest: Path) -> Path | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        raise ValueError(
            f"Set icon in {manifest} to a project-relative 1024x1024 PNG or an .icns file."
        )
    relative = Path(raw)
    source = root / relative
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or not relative.parts
        or not source.resolve().is_relative_to(root)
    ):
        raise ValueError(f"Icon must stay inside the project: {raw}")
    if not source.is_file():
        raise ValueError(f"Missing desktop icon {raw}, expected at {source}.")
    return validate_icon(source)


def _validate_icon_file(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix == ".png":
        size = _png_size(path)
        if size is None:
            raise ValueError(f"{path} is not a PNG.")
        width, height = size
        if (width, height) != (1024, 1024):
            raise ValueError(f"{path} must be a 1024x1024 PNG, not {width}x{height}.")
        return
    if suffix == ".icns":
        try:
            magic = path.read_bytes()[:4]
        except OSError as exc:
            raise ValueError(f"Could not read icon {path}.") from exc
        if magic != b"icns":
            raise ValueError(f"{path} is not an .icns file.")
        return
    raise ValueError(f"Icon must be a 1024x1024 PNG or an .icns file: {path}")


def _png_size(path: Path) -> tuple[int, int] | None:
    try:
        header = path.read_bytes()[:24]
    except OSError:
        return None
    if len(header) < 24 or not header.startswith(_PNG_MAGIC) or header[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", header[16:24])


def _file_dest(relative: Path) -> str:
    parent = relative.parent.as_posix()
    return "." if parent in {"", "."} else parent
