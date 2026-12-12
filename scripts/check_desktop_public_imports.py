"""Fail when the desktop distribution imports a non-public chirp module.

Production modules may import ``chirp`` names from ``chirp.__all__`` and
``chirp.packaging``. Tests may also import the documented ``chirp.testing``
surface. The private-API audit workflow runs this script.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import chirp

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
PACKAGE = DESKTOP / "chirp_desktop"
PRODUCTION_MODULES = frozenset({"chirp", "chirp.packaging"})
TEST_MODULES = PRODUCTION_MODULES | {"chirp.testing"}
PACKAGING_EXPORTS = frozenset(
    {
        "IDENTITY",
        "DesktopIdentity",
        "BundleInputs",
        "BundleRoute",
        "collect_bundle",
        "user_data_dir",
    }
)


def _module_allowed(module: str, *, tests: bool) -> bool:
    allowed = TEST_MODULES if tests else PRODUCTION_MODULES
    return module in allowed


def _import_errors(path: Path, tree: ast.AST, *, tests: bool) -> list[str]:
    errors: list[str] = []
    public = set(chirp.__all__)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if (name == "chirp" or name.startswith("chirp.")) and not _module_allowed(
                    name, tests=tests
                ):
                    errors.append(f"{path}:{node.lineno}: import {name}")
            continue
        if not isinstance(node, ast.ImportFrom) or node.level:
            continue
        module = node.module or ""
        if module != "chirp" and not module.startswith("chirp."):
            continue
        if module == "chirp":
            errors.extend(
                f"{path}:{node.lineno}: from chirp import {alias.name} is not public"
                for alias in node.names
                if alias.name not in public
            )
            continue
        if not _module_allowed(module, tests=tests):
            errors.append(f"{path}:{node.lineno}: from {module} import ...")
            continue
        if module == "chirp.packaging":
            errors.extend(
                f"{path}:{node.lineno}: {alias.name} is not exported from chirp.packaging"
                for alias in node.names
                if alias.name not in PACKAGING_EXPORTS
            )
    return errors


def _scan_source(source: str, relative: str):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.private_api_ratchet import scan_source

    return scan_source(source, relative)


def _private_attribute_errors(path: Path, source: str) -> list[str]:
    relative = path.relative_to(ROOT).as_posix()
    return [
        f"{path}:{finding.line}: private chirp access {finding.symbol}"
        for finding in _scan_source(source, relative)
        if finding.kind != "import"
    ]


def check_desktop(root: Path = DESKTOP) -> list[str]:
    """Return one error string per disallowed chirp import or private access."""
    errors: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if path.name.startswith("."):
            continue
        tests = "tests" in path.relative_to(root).parts or path.name.startswith("test_")
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        errors.extend(_import_errors(path, tree, tests=tests))
        if not tests and PACKAGE in path.parents:
            errors.extend(_private_attribute_errors(path, source))
    return errors


def main() -> int:
    errors = check_desktop()
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Desktop package imports only public chirp modules.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
