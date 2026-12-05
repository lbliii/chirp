"""Exercise the production dependency import check through its CLI."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_dependency_imports.py"


def _run(checkout: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=checkout,
        capture_output=True,
        check=False,
        text=True,
    )


def test_public_dependency_imports_and_chirp_internals_pass(tmp_path: Path) -> None:
    source = tmp_path / "src/chirp"
    source.mkdir(parents=True)
    (source / "feature.py").write_text(
        """\
import importlib
from kida import Environment as _Environment, __version__
from kida.exceptions import TemplateNotFoundError
from kida.template import Markup
from ._internal import _local
from chirp._internal import _local
from unrelated import _private
from kida_extension import _private

importlib.import_module("chirp_ui.filters")
importlib.import_module(".filters", package="chirp_ui")
importlib.import_module("._internal", package="chirp")
""",
        encoding="utf-8",
    )
    (tmp_path / "not_production.py").write_text("import kida._private\n", encoding="utf-8")

    result = _run(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Checked 1 Python files" in result.stdout


def test_private_import_mutation_fails_with_source_and_remediation(tmp_path: Path) -> None:
    source = tmp_path / "src/chirp"
    source.mkdir(parents=True)
    (source / "mutant.py").write_text(
        """\
import importlib
import kida._private as renamed
from pounce import _private as renamed

def run():
    from chirp_ui.render._private import Helper
    from milo.cli import (
        _private as renamed,
    )
    importlib.import_module("patitas._private")
    importlib.import_module(name="rosettes.render._private")
    from bengal import _private
    importlib.import_module("._relative", package="kida")
    importlib.import_module(".._relative", "pounce.protocol")
    importlib.import_module(name="._relative", package="patitas.renderers")
""",
        encoding="utf-8",
    )

    result = _run(tmp_path)
    assert result.returncode == 1
    assert [
        line.split(". Use a documented public import", 1)[0] for line in result.stderr.splitlines()
    ] == [
        "src/chirp/mutant.py:2: private dependency import 'kida._private'",
        "src/chirp/mutant.py:3: private dependency import 'pounce._private'",
        "src/chirp/mutant.py:6: private dependency import 'chirp_ui.render._private.Helper'",
        "src/chirp/mutant.py:8: private dependency import 'milo.cli._private'",
        "src/chirp/mutant.py:10: private dependency import 'patitas._private'",
        "src/chirp/mutant.py:11: private dependency import 'rosettes.render._private'",
        "src/chirp/mutant.py:12: private dependency import 'bengal._private'",
        "src/chirp/mutant.py:13: private dependency import 'kida._relative'",
        "src/chirp/mutant.py:14: private dependency import 'pounce._relative'",
        "src/chirp/mutant.py:15: private dependency import 'patitas.renderers._relative'",
    ]
    assert "Use a documented public import or request a public API" in result.stderr


def test_deprecated_kida_exception_shim_reports_the_canonical_module(tmp_path: Path) -> None:
    source = tmp_path / "src/chirp"
    source.mkdir(parents=True)
    (source / "feature.py").write_text(
        """\
import importlib
import kida.environment.exceptions as errors
from kida.environment import exceptions
from kida.environment.exceptions import TemplateSyntaxError
importlib.import_module(".exceptions", package="kida.environment")
""",
        encoding="utf-8",
    )

    result = _run(tmp_path)
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        f"src/chirp/feature.py:{line}: deprecated dependency import {name!r}. "
        "Use 'kida.exceptions' instead."
        for line, name in [
            (2, "kida.environment.exceptions"),
            (3, "kida.environment.exceptions"),
            (4, "kida.environment.exceptions.TemplateSyntaxError"),
            (5, "kida.environment.exceptions"),
        ]
    ]


def test_missing_and_empty_source_are_check_errors(tmp_path: Path) -> None:
    missing = _run(tmp_path)
    assert missing.returncode == 2
    assert "src/chirp: source directory missing" in missing.stderr

    (tmp_path / "src/chirp").mkdir(parents=True)
    empty = _run(tmp_path)
    assert empty.returncode == 2
    assert "src/chirp: no Python source files found" in empty.stderr


def test_parse_failure_is_a_check_error(tmp_path: Path) -> None:
    source = tmp_path / "src/chirp"
    source.mkdir(parents=True)
    (source / "unparseable.py").write_text("from kida import\n", encoding="utf-8")

    result = _run(tmp_path)
    assert result.returncode == 2
    assert "src/chirp/unparseable.py:1: could not parse Python source" in result.stderr
