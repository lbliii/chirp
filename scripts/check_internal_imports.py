"""Fail when Chirp newly imports another subpackage's private names.

Imports inside one subpackage may use that subpackage's private modules. An import
whose target lives in a different top-level subpackage, and whose dotted name
contains a private segment, is internal reach. The owner is the second dotted
segment. Existing sites are listed in ``scripts/internal_import_baseline.json``.
A new site fails. A site that disappears fails until the baseline drops it.

This is the cheap check. It does not see private attribute reads such as
``template._optimized_ast``.
"""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from importlib.util import resolve_name
from pathlib import Path

PACKAGE = "chirp"
DEFAULT_SOURCE = Path("src") / PACKAGE
DEFAULT_BASELINE = Path("scripts/internal_import_baseline.json")
SCHEMA = 1


def _is_ours(name: str) -> bool:
    return name == PACKAGE or name.startswith(f"{PACKAGE}.")


def _module_and_package(source: Path, path: Path) -> tuple[str, str]:
    rel = path.relative_to(source).as_posix()
    if rel == "__init__.py":
        return PACKAGE, PACKAGE
    if rel.endswith("/__init__.py"):
        module = PACKAGE + "." + rel[: -len("/__init__.py")].replace("/", ".")
        return module, module
    module = PACKAGE + "." + rel[:-3].replace("/", ".")
    return module, module.rsplit(".", 1)[0]


def _owner(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 else parts[0]


def _private(part: str) -> bool:
    return part.startswith("_") and not (part.startswith("__") and part.endswith("__"))


def _is_private_symbol(symbol: str) -> bool:
    return any(_private(part) for part in symbol.split(".")[1:])


def _display(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _repo_root(source: Path) -> Path:
    if source.name == PACKAGE and source.parent.name == "src":
        return source.parent.parent
    return source


def _imported_symbols(tree: ast.AST, package: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names if _is_ours(alias.name))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                try:
                    resolved = resolve_name("." * node.level + module, package)
                except ImportError:
                    continue
            elif _is_ours(module):
                resolved = module
            else:
                continue
            for alias in node.names:
                symbol = resolved if alias.name == "*" else f"{resolved}.{alias.name}"
                found.append((alias.lineno or node.lineno, symbol))
        elif isinstance(node, ast.Call) and _is_import_module(node.func):
            name = _literal_module(node)
            if name is None:
                continue
            if name.startswith("."):
                package_arg = _literal_keyword(node, "package", 1)
                if package_arg is None:
                    continue
                try:
                    name = resolve_name(name, package_arg)
                except ImportError:
                    continue
            if _is_ours(name):
                found.append((node.lineno, name))
    return found


def _is_import_module(func: ast.expr) -> bool:
    return (isinstance(func, ast.Name) and func.id == "import_module") or (
        isinstance(func, ast.Attribute) and func.attr == "import_module"
    )


def _literal_keyword(call: ast.Call, name: str, position: int) -> str | None:
    if len(call.args) > position and isinstance(call.args[position], ast.Constant):
        value = call.args[position].value
        return value if isinstance(value, str) else None
    for keyword in call.keywords:
        if keyword.arg == name and isinstance(keyword.value, ast.Constant):
            value = keyword.value.value
            return value if isinstance(value, str) else None
    return None


def _literal_module(call: ast.Call) -> str | None:
    return _literal_keyword(call, "name", 0)


def scan(source: Path) -> tuple[Counter[tuple[str, str]], dict[tuple[str, str], int]]:
    root = _repo_root(source)
    counts: Counter[tuple[str, str]] = Counter()
    lines: dict[tuple[str, str], int] = {}
    for path in sorted(source.rglob("*.py")):
        module, package = _module_and_package(source, path)
        importer = _owner(module)
        tree = ast.parse(path.read_bytes(), filename=str(path))
        display = _display(path, root)
        for line, symbol in _imported_symbols(tree, package):
            if not _is_ours(symbol) or not _is_private_symbol(symbol):
                continue
            if _owner(symbol) == importer:
                continue
            key = (display, symbol)
            counts[key] += 1
            lines.setdefault(key, line)
    return counts, lines


def _load_baseline(path: Path) -> Counter[tuple[str, str]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"{path.as_posix()}: could not read baseline: {error}") from error
    if payload.get("schema") != SCHEMA or not isinstance(payload.get("findings"), list):
        raise ValueError(f"{path.as_posix()}: expected schema {SCHEMA} and a findings list.")
    counts: Counter[tuple[str, str]] = Counter()
    for row in payload["findings"]:
        error = _finding_error(path, row)
        if error:
            raise ValueError(error)
        file = row["path"]
        symbol = row["symbol"]
        count = row["count"]
        key = (file, symbol)
        if key in counts:
            raise ValueError(f"{path.as_posix()}: duplicate finding {file} {symbol}.")
        counts[key] = count
    return counts


def _finding_error(path: Path, row: object) -> str | None:
    if not isinstance(row, dict):
        return f"{path.as_posix()}: each finding must be an object."
    file = row.get("path")
    symbol = row.get("symbol")
    count = row.get("count")
    if (
        not isinstance(file, str)
        or not isinstance(symbol, str)
        or isinstance(count, bool)
        or not isinstance(count, int)
    ):
        return f"{path.as_posix()}: findings need path, symbol, and integer count."
    if count < 1:
        return f"{path.as_posix()}: {file} {symbol}: count must be positive."
    return None


def _write_baseline(path: Path, counts: Counter[tuple[str, str]]) -> None:
    payload = {
        "schema": SCHEMA,
        "findings": [
            {"path": file, "symbol": symbol, "count": counts[(file, symbol)]}
            for file, symbol in sorted(counts)
        ],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def compare(
    found: Counter[tuple[str, str]],
    allowed: Counter[tuple[str, str]],
    lines: dict[tuple[str, str], int],
) -> list[str]:
    errors: list[str] = []
    for key in sorted(set(found) | set(allowed)):
        file, symbol = key
        actual = found[key]
        expected = allowed[key]
        if actual > expected:
            where = f"{file}:{lines.get(key, 1)}"
            errors.append(
                f"{where}: new private cross-package import {symbol!r} "
                f"({actual}, baseline allows {expected}). "
                "Use a public name in the owning package, or update "
                "scripts/internal_import_baseline.json only for a site that already shipped."
            )
        elif actual < expected:
            errors.append(
                f"{file}: baselined private import {symbol!r} is gone "
                f"(baseline {expected}, found {actual}). "
                "Remove it from scripts/internal_import_baseline.json."
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    source: Path = args.source
    baseline: Path = args.baseline
    if not source.is_dir():
        print(f"{source.as_posix()}: source directory missing or not a directory.", file=sys.stderr)
        return 2
    try:
        next(source.rglob("*.py"))
    except StopIteration:
        print(f"{source.as_posix()}: no Python source files found.", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"{source.as_posix()}: could not list Python sources: {error}", file=sys.stderr)
        return 2
    try:
        found, lines = scan(source)
    except SyntaxError as error:
        print(
            f"{error.filename}:{error.lineno}: could not parse Python source: {error.msg}",
            file=sys.stderr,
        )
        return 2
    if args.write:
        _write_baseline(baseline, found)
        print(f"Wrote {len(found)} private cross-package imports to {baseline.as_posix()}.")
        return 0
    try:
        allowed = _load_baseline(baseline)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    errors = compare(found, allowed, lines)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Checked {sum(found.values())} baselined private cross-package imports.")
    return 0


def _parser():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Replace the baseline with the imports found in --source.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
