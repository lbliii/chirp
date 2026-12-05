"""Reject private sibling-package imports and the deprecated Kida exception shim."""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path
from typing import NoReturn

FIRST_PARTY_PACKAGES = frozenset(
    {"bengal", "chirp_ui", "kida", "milo", "patitas", "pounce", "rosettes"}
)


def _literal_string_argument(call: ast.Call, position: int, name: str) -> str | None:
    value = (
        call.args[position]
        if len(call.args) > position
        else next((keyword.value for keyword in call.keywords if keyword.arg == name), None)
    )
    return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None


def _literal_module_name(call: ast.Call) -> str | None:
    """Recognize direct importlib.import_module calls with literal arguments."""
    match call.func:
        case ast.Attribute(value=ast.Name(id="importlib"), attr="import_module"):
            name = _literal_string_argument(call, 0, "name")
            if name is None or not name.startswith("."):
                return name
            if package := _literal_string_argument(call, 1, "package"):
                try:
                    return resolve_name(name, package)
                except ImportError:
                    return None  # Invalid relative names cannot resolve to a dependency module.
    return None


def _imports(tree: ast.AST) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=names):
                for name in names:
                    yield name.lineno, name.name
            case ast.ImportFrom(module=str() as module, level=0, names=names):
                for name in names:
                    yield name.lineno, f"{module}.{name.name}"
            case ast.Call() if (module := _literal_module_name(node)) is not None:
                yield node.lineno, module


def _is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _dependency_import_error(name: str) -> str | None:
    package, *parts = name.split(".")
    if package in FIRST_PARTY_PACKAGES and any(_is_private(part) for part in parts):
        return (
            f"private dependency import {name!r}. "
            "Use a documented public import or request a public API from the dependency."
        )
    if name == "kida.environment.exceptions" or name.startswith("kida.environment.exceptions."):
        return f"deprecated dependency import {name!r}. Use 'kida.exceptions' instead."
    return None


def _raise_walk_error(error: OSError) -> NoReturn:
    raise error


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("src/chirp"))
    source = parser.parse_args().source

    if not source.is_dir():
        print(f"{source}: source directory missing or not a directory.", file=sys.stderr)
        return 2
    try:
        paths = sorted(
            folder / name
            for folder, _, names in source.walk(on_error=_raise_walk_error)
            for name in names
            if name.endswith(".py")
        )
    except OSError as error:
        print(f"{source}: could not list Python sources: {error}", file=sys.stderr)
        return 2
    if not paths:
        print(f"{source}: no Python source files found.", file=sys.stderr)
        return 2

    status = 0
    for path in paths:
        filename = path.as_posix()
        try:
            tree = ast.parse(path.read_bytes(), filename=filename)
        except OSError as error:
            print(f"{filename}: could not read Python source: {error.strerror}", file=sys.stderr)
            return 2
        except SyntaxError as error:
            print(
                f"{filename}:{error.lineno}: could not parse Python source: {error.msg}",
                file=sys.stderr,
            )
            return 2
        for line, name in sorted(_imports(tree)):
            if error := _dependency_import_error(name):
                print(f"{filename}:{line}: {error}", file=sys.stderr)
                status = 1
    if status == 0:
        print(f"Checked {len(paths)} Python files for dependency import violations.")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
