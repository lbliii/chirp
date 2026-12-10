"""``chirp inspect --agent-context`` — schema ``chirp.agent-context/1``.

One redacted document for coding agents: installed versions, the Kida dialect,
the app's template roots, and the component catalog. Issue #880 has not landed
the broader inspection profile (#657 still blocks it), so this command is the
fallback named in ``docs/design/agent-context.md`` on PR #1114. The schema name
is the contract. Route and check summaries stay in the #878 profile.

``import`` and ``call`` are copied when the installed Kida catalog exposes
them (Kida 0.13.1+). Older Kida builds, including the 0.12.0 floor this package
still allows, leave those fields null and set ``snippets`` to ``unavailable``.
``dialect_digest`` stays null until Kida publishes ``kida syntax --json``.
This module does not hash a digest and does not import Kida's private ``_cli``.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from chirp.cli._inspection import InspectionResult, resolution_error
from chirp.cli._resolve import resolve_app
from chirp.cli._version import version_report, versions_block

AGENT_CONTEXT_SCHEMA = "chirp.agent-context/1"
COMPONENT_LIMIT = 500
SNIPPETS_UNAVAILABLE = "unavailable"
SNIPPETS_KIDA = "kida"
_EXTERNAL_PATH = "<external>"
_REDACTED = "<redacted>"
_ROOT_ID = re.compile(r"^[A-Za-z0-9_-]+$")
_SECRET_NAME = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|DSN|(^|_)KEY($|_))",
    re.IGNORECASE,
)
_SNIPPET_MODULES = ("kida.components", "kida.catalog", "kida.inspection")
_SNIPPET_LOCK = threading.Lock()
_SNIPPET_CACHE: list[bool | None] = [None]

_PARAM_KEYS = ("name", "annotation", "has_default", "required")


@dataclass(frozen=True, slots=True)
class _Root:
    """One template root. ``path`` is the directory to scan, never serialized."""

    id: str
    display: str
    path: Path | None = None
    package: str | None = None
    package_path: str | None = None


def _secret_env_values() -> list[str]:
    values: list[str] = []
    for name, value in os.environ.items():
        if len(value) < 12 or not _SECRET_NAME.search(name):
            continue
        values.append(value)
    return values


def _looks_absolute(value: str) -> bool:
    if value.startswith("<"):
        return False
    if value.startswith(("/", "\\")):
        return True
    return len(value) > 2 and value[1] == ":" and value[0].isalpha()


def _scrub_text(value: str) -> str:
    home = str(Path.home())
    if home and home in value:
        value = value.replace(home, _REDACTED)
    for secret in _secret_env_values():
        if secret in value:
            value = value.replace(secret, _REDACTED)
    if _looks_absolute(value):
        return _REDACTED
    return value


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return _scrub_text(value)
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _scrub(item) for key, item in value.items()}
    return value


def _display_path(path: Path, bases: list[Path]) -> str:
    """Return a relative display path. Absolute paths become ``<external>``."""
    if not path.is_absolute():
        return path.as_posix()
    resolved = path.resolve()
    candidates: list[str] = []
    for base in bases:
        try:
            relative = resolved.relative_to(base.resolve())
        except ValueError:  # silent: a base that does not contain this path is not a display root
            continue
        candidates.append(relative.as_posix() or ".")
    if not candidates:
        return _EXTERNAL_PATH
    shortest = candidates[0]
    for candidate in candidates[1:]:
        if len(candidate) < len(shortest):
            shortest = candidate
    return shortest


def _app_bases(app_import: str) -> list[Path]:
    module_name = app_import.partition(":")[0]
    module = sys.modules.get(module_name)
    bases: list[Path] = []
    file = getattr(module, "__file__", None) if module is not None else None
    if isinstance(file, str) and file:
        bases.append(Path(file).resolve().parent)
    bases.append(Path.cwd())
    return bases


def _root_id(value: str, *, fallback: str) -> str:
    if _ROOT_ID.fullmatch(value):
        return value
    return fallback


def _package_root_id(package: str) -> str:
    if package == "chirp_ui":
        return "chirp-ui"
    cleaned = package.replace(".", "-").replace("/", "-")
    return _root_id(cleaned, fallback="plugin")


def _string_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _params(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    params: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        raw = cast(dict[str, Any], item)
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            continue
        annotation = raw.get("annotation")
        required = raw.get("required", True)
        params.append(
            {
                "name": name,
                "annotation": annotation if isinstance(annotation, str) else None,
                "has_default": bool(raw.get("has_default")),
                "required": bool(required),
            }
        )
    return params


def _safe_template_name(template: str, directory: Path | None) -> str:
    if _looks_absolute(template):
        if directory is not None:
            try:
                return Path(template).resolve().relative_to(directory.resolve()).as_posix()
            except ValueError:
                return _REDACTED
        return _REDACTED
    return Path(template).as_posix()


def _project_row(
    raw: dict[str, Any],
    *,
    root_id: str,
    directory: Path | None,
) -> dict[str, Any] | None:
    name = raw.get("name")
    template = raw.get("template")
    if not isinstance(name, str) or not name or not isinstance(template, str) or not template:
        return None
    exposed = "import" in raw or "call" in raw
    import_snippet = raw.get("import") if exposed else None
    call_snippet = raw.get("call") if exposed else None
    lineno = raw.get("lineno")
    vararg = raw.get("vararg")
    kwarg = raw.get("kwarg")
    row: dict[str, Any] = {
        "name": name,
        "template": _safe_template_name(template, directory),
        "lineno": lineno if isinstance(lineno, int) else 0,
        "params": _params(raw.get("params")),
        "slots": _string_list(raw.get("slots")),
        "has_default_slot": bool(raw.get("has_default_slot")),
        "depends_on": sorted(_string_list(raw.get("depends_on"))),
        "vararg": vararg if isinstance(vararg, str) else None,
        "kwarg": kwarg if isinstance(kwarg, str) else None,
        "import": import_snippet if isinstance(import_snippet, str) else None,
        "call": call_snippet if isinstance(call_snippet, str) else None,
        "root": root_id,
    }
    if not exposed:
        row["snippets"] = SNIPPETS_UNAVAILABLE
    return row


def _parse_catalog_stdout(stdout: str) -> list[dict[str, Any]] | None:
    if not stdout.strip():
        return []
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return None
    rows: object
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict) and isinstance(data.get("components"), list):
        rows = data["components"]
    else:
        return None
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict)]


def _catalog_rows_from_cli(directory: Path) -> list[dict[str, Any]] | None:
    """Read ``kida components --json`` without importing Kida's private CLI."""
    try:
        completed = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "kida", "components", str(directory), "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if not completed.stdout.strip():
        return [] if completed.returncode == 0 else None
    parsed = _parse_catalog_stdout(completed.stdout)
    if parsed is None:
        return None
    if completed.returncode not in {0, 1, 2}:
        return None
    return parsed


def _collect_in_process(directory: Path) -> list[dict[str, Any]]:
    """List defs through Kida's public template API when the CLI is unavailable."""
    from kida import Environment, FileSystemLoader
    from kida.exceptions import TemplateSyntaxError

    env = Environment(loader=FileSystemLoader(str(directory)), validate_calls=False)
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.rglob("*.html")):
        relative = path.relative_to(directory).as_posix()
        try:
            template = env.get_template(relative)
        # silent: skip templates Kida cannot compile; other files still catalog
        except TemplateSyntaxError:
            continue
        for metadata in template.def_metadata().values():
            params = [
                {
                    "name": param.name,
                    "annotation": param.annotation,
                    "has_default": param.has_default,
                    "required": param.is_required,
                }
                for param in metadata.params
            ]
            rows.append(
                {
                    "name": metadata.name,
                    "template": relative,
                    "lineno": metadata.lineno,
                    "params": params,
                    "slots": list(metadata.slots),
                    "has_default_slot": metadata.has_default_slot,
                    "depends_on": sorted(metadata.depends_on),
                    "vararg": metadata.vararg,
                    "kwarg": metadata.kwarg,
                }
            )
    return rows


def load_catalog_rows(directory: Path) -> list[dict[str, Any]]:
    """Return Kida catalog rows for one directory.

    Structural fields come from ``kida components --json`` when that command
    succeeds. ``import`` and ``call`` are present only when that Kida version
    emits them. Tests replace this function to supply rows that already include
    the snippet fields.
    """
    if not directory.is_dir():
        return []
    cli_rows = _catalog_rows_from_cli(directory)
    if cli_rows is not None:
        return cli_rows
    return _collect_in_process(directory)


def _public_snippet_builders() -> tuple[Any, Any] | None:
    """Return public ``component_import_snippet`` / ``component_call_snippet``."""
    for module_name in _SNIPPET_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ImportError:  # silent: snippet builders are optional until Kida publishes them
            continue
        importer = getattr(module, "component_import_snippet", None)
        caller = getattr(module, "component_call_snippet", None)
        if callable(importer) and callable(caller):
            return importer, caller
    return None


def _fill_snippets(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    builders = _public_snippet_builders()
    if builders is None:
        return rows
    importer, caller = builders
    filled: list[dict[str, Any]] = []
    for row in rows:
        if "import" in row or "call" in row:
            filled.append(row)
            continue
        updated = dict(row)
        params = updated.get("params")
        slots = updated.get("slots")
        try:
            updated["import"] = importer(
                str(updated.get("template", "")),
                str(updated.get("name", "")),
            )
            updated["call"] = caller(
                str(updated.get("name", "")),
                params if isinstance(params, list) else [],
                slots if isinstance(slots, list) else [],
                has_default_slot=bool(updated.get("has_default_slot")),
                vararg=updated.get("vararg") if isinstance(updated.get("vararg"), str) else None,
                kwarg=updated.get("kwarg") if isinstance(updated.get("kwarg"), str) else None,
            )
        except TypeError:
            # The public callables are not the catalog snippet API we know.
            return rows
        filled.append(updated)
    return filled


def _probe_cli_snippets() -> bool:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="chirp-agent-context-") as tmp:
        root = Path(tmp)
        (root / "probe.html").write_text("{% def probe() %}ok{% end %}\n", encoding="utf-8")
        rows = _catalog_rows_from_cli(root)
    if not rows:
        return False
    return any("import" in row or "call" in row for row in rows)


def catalog_exposes_snippets() -> bool:
    """True when this Kida install's component catalog includes snippet fields."""
    with _SNIPPET_LOCK:
        cached = _SNIPPET_CACHE[0]
        if cached is not None:
            return cached
        exposed = _public_snippet_builders() is not None or _probe_cli_snippets()
        _SNIPPET_CACHE[0] = exposed
        return exposed


def _rows_for_package(package: str, package_path: str) -> tuple[list[dict[str, Any]], Path | None]:
    import importlib.resources as resources
    from importlib.resources import as_file

    root = resources.files(package)
    for part in package_path.split("/"):
        if part:
            root = root.joinpath(part)
    with as_file(root) as extracted:
        directory = Path(extracted)
        if not directory.is_dir():
            return [], None
        return load_catalog_rows(directory), directory


def _path_root(root_id: str, path: Path, bases: list[Path]) -> _Root:
    return _Root(id=root_id, display=_display_path(path, bases), path=path)


def _roots_from_loader(loader: object, bases: list[Path]) -> list[_Root]:
    from kida import ChoiceLoader, FileSystemLoader, PackageLoader

    nested = getattr(loader, "_loaders", None)
    if isinstance(loader, ChoiceLoader) and isinstance(nested, list):
        roots: list[_Root] = []
        for child in nested:
            roots.extend(_roots_from_loader(child, bases))
        return roots
    if isinstance(loader, FileSystemLoader):
        paths = getattr(loader, "_paths", ())
        return [_path_root(_filesystem_loader_id(path), Path(path), bases) for path in paths]
    if isinstance(loader, PackageLoader):
        package = getattr(loader, "_package_name", None)
        package_path = getattr(loader, "_package_path", "templates")
        if not isinstance(package, str) or not package:
            return []
        if not isinstance(package_path, str) or not package_path:
            package_path = "templates"
        display = f"{package}/{package_path}".strip("/")
        return [
            _Root(
                id=_package_root_id(package),
                display=display,
                package=package,
                package_path=package_path,
            )
        ]
    return []


def _filesystem_loader_id(path: Path) -> str:
    name = path.name.replace(".", "-")
    return _root_id(name, fallback="plugin")


def _configured_roots(app: Any, bases: list[Path]) -> list[_Root]:
    config = app.config
    roots: list[_Root] = []
    template_dir = getattr(config, "template_dir", None)
    if template_dir:
        roots.append(_path_root("app", Path(template_dir), bases))
    roots.extend(
        _path_root("app", Path(extra), bases)
        for extra in getattr(config, "component_dirs", ()) or ()
        if extra
    )
    loaders: list[object] = list(getattr(config, "extra_loaders", ()) or ())
    state = getattr(app, "_mutable_state", None)
    loaders.extend(getattr(state, "plugin_loaders", ()) or ())
    for loader in loaders:
        roots.extend(_roots_from_loader(loader, bases))
    unique: list[_Root] = []
    seen: set[tuple[str, str]] = set()
    for root in roots:
        key = (root.id, root.display)
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return sorted(unique, key=lambda root: (root.id, root.display))


def _scan_root(root: _Root) -> tuple[list[dict[str, Any]], Path | None]:
    if root.package is not None:
        try:
            return _rows_for_package(root.package, root.package_path or "templates")
        except ModuleNotFoundError, FileNotFoundError:
            return [], None
    if root.path is None:
        return [], None
    return load_catalog_rows(root.path), root.path


def _component_sort_key(row: dict[str, Any]) -> tuple[str, str, str, int]:
    lineno = row.get("lineno")
    return (
        str(row.get("root", "")),
        str(row.get("template", "")),
        str(row.get("name", "")),
        lineno if isinstance(lineno, int) else 0,
    )


def _snippets_status(groups: list[list[dict[str, Any]]]) -> str:
    rows = [row for group in groups for row in group]
    if any("import" in row or "call" in row for row in rows):
        return SNIPPETS_KIDA
    if not rows and (_public_snippet_builders() is not None or catalog_exposes_snippets()):
        return SNIPPETS_KIDA
    return SNIPPETS_UNAVAILABLE


def build_agent_context(app: Any, app_import: str) -> dict[str, Any]:
    """Build the ``chirp.agent-context/1`` document for a resolved app."""
    bases = _app_bases(app_import)
    roots = _configured_roots(app, bases)
    raw_groups: list[list[dict[str, Any]]] = []
    projected: list[dict[str, Any]] = []
    for root in roots:
        raw_rows, directory = _scan_root(root)
        prepared = _fill_snippets(raw_rows)
        raw_groups.append(prepared)
        for raw in prepared:
            row = _project_row(raw, root_id=root.id, directory=directory)
            if row is not None:
                projected.append(row)
    projected.sort(key=_component_sort_key)
    truncated = len(projected) > COMPONENT_LIMIT
    if truncated:
        projected = projected[:COMPONENT_LIMIT]
    document: dict[str, Any] = {
        "schema": AGENT_CONTEXT_SCHEMA,
        "versions": versions_block(),
        "template_roots": [{"id": root.id, "path": root.display} for root in roots],
        "components": projected,
        "component_snippets": _snippets_status(raw_groups),
        "truncated": truncated,
    }
    scrubbed = _scrub(document)
    if not isinstance(scrubbed, dict):
        return document
    return scrubbed


def _human_text(document: dict[str, Any]) -> str:
    lines = [version_report(), "", "template roots:"]
    roots = document.get("template_roots")
    if isinstance(roots, list) and roots:
        lines.extend(
            f"  {root.get('id')}: {root.get('path')}" for root in roots if isinstance(root, dict)
        )
    else:
        lines.append("  (none)")
    components = document.get("components")
    count = len(components) if isinstance(components, list) else 0
    snippets = document.get("component_snippets")
    truncated = document.get("truncated")
    lines.append(
        f"{count} component(s); snippets {snippets}; truncated {str(bool(truncated)).lower()}."
    )
    if snippets == SNIPPETS_UNAVAILABLE:
        lines.append(
            "import/call need Kida 0.13.1+; dialect_digest stays null until kida syntax --json."
        )
    return "\n".join(lines)


def collect_agent_context(app_import: str, *, json_output: bool) -> InspectionResult:
    """Resolve ``app_import`` and return the agent-context inspection result."""
    try:
        app = resolve_app(app_import)
    except (ModuleNotFoundError, AttributeError, TypeError) as exc:
        return resolution_error(app_import, exc)
    document = build_agent_context(app, app_import)
    if json_output:
        text = _scrub_text(json.dumps(document, indent=2))
    else:
        text = _scrub_text(_human_text(document))
    return InspectionResult(document, terminal_text=text)
