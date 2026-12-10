"""The private-import ratchet allows today's crossings and rejects new ones."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_internal_imports.py"


def _run(checkout: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=checkout,
        capture_output=True,
        check=False,
        text=True,
    )


def _tree(tmp_path: Path) -> Path:
    source = tmp_path / "src" / "chirp"
    (source / "pkg").mkdir(parents=True)
    (source / "pkg" / "mod.py").write_text(
        "from chirp.other import _secret\nfrom ._impl import _local\n",
        encoding="utf-8",
    )
    (source / "pkg" / "_impl.py").write_text("_local = 1\n", encoding="utf-8")
    (source / "other.py").write_text("_secret = 1\n", encoding="utf-8")
    return source


def _baseline(tmp_path: Path, findings: list[dict[str, object]]) -> Path:
    path = tmp_path / "baseline.json"
    path.write_text(
        json.dumps({"schema": 1, "findings": findings}, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def test_production_tree_matches_the_baseline() -> None:
    result = _run(ROOT)
    assert result.returncode == 0, result.stderr
    assert "baselined private cross-package imports" in result.stdout


def test_same_package_private_import_is_not_reach(tmp_path: Path) -> None:
    _tree(tmp_path)
    (tmp_path / "src" / "chirp" / "pkg" / "mod.py").write_text(
        "from ._impl import _local\n",
        encoding="utf-8",
    )
    baseline = _baseline(tmp_path, [])

    result = _run(tmp_path, "--baseline", str(baseline))
    assert result.returncode == 0, result.stderr
    assert "Checked 0 baselined" in result.stdout


def test_new_cross_package_private_import_fails(tmp_path: Path) -> None:
    _tree(tmp_path)
    baseline = _baseline(tmp_path, [])

    result = _run(tmp_path, "--baseline", str(baseline))
    assert result.returncode == 1
    assert (
        "src/chirp/pkg/mod.py:1: new private cross-package import 'chirp.other._secret' "
        "(1, baseline allows 0)."
    ) in result.stderr
    assert "scripts/internal_import_baseline.json" in result.stderr


def test_removed_cross_package_import_must_leave_the_baseline(tmp_path: Path) -> None:
    source = _tree(tmp_path)
    (source / "pkg" / "mod.py").write_text("from ._impl import _local\n", encoding="utf-8")
    baseline = _baseline(
        tmp_path,
        [{"path": "src/chirp/pkg/mod.py", "symbol": "chirp.other._secret", "count": 1}],
    )

    result = _run(tmp_path, "--baseline", str(baseline))
    assert result.returncode == 1
    assert (
        "src/chirp/pkg/mod.py: baselined private import 'chirp.other._secret' is gone "
        "(baseline 1, found 0)."
    ) in result.stderr


def test_write_replaces_the_baseline(tmp_path: Path) -> None:
    _tree(tmp_path)
    baseline = tmp_path / "baseline.json"

    result = _run(tmp_path, "--baseline", str(baseline), "--write")
    assert result.returncode == 0, result.stderr
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert payload == {
        "schema": 1,
        "findings": [{"path": "src/chirp/pkg/mod.py", "symbol": "chirp.other._secret", "count": 1}],
    }

    again = _run(tmp_path, "--baseline", str(baseline))
    assert again.returncode == 0, again.stderr


def test_missing_source_is_a_check_error(tmp_path: Path) -> None:
    result = _run(tmp_path)
    assert result.returncode == 2
    assert "src/chirp: source directory missing" in result.stderr
