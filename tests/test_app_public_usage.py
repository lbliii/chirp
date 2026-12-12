"""Runnable examples and generated projects teach the supported App interface."""

from pathlib import Path

import pytest

from chirp.cli import main
from scripts.private_api_ratchet import scan_source


def _assert_public_app_usage(root: Path) -> None:
    violations = []
    for file in sorted(root.rglob("*.py")):
        path = file.relative_to(root)
        if file.name == "conftest.py" or file.name.startswith("test_"):
            continue
        if any(part.startswith(".") or part == "tests" for part in path.parts):
            continue
        findings = scan_source(file.read_text(encoding="utf-8"), str(path))
        violations.extend(
            f"{path}:{finding.line} uses {finding.symbol}"
            for finding in findings
            if finding.symbol.startswith(("chirp.App._", "chirp.app.App._"))
        )
    assert not violations, "\n".join(violations)


def test_copyable_examples_use_public_app_interfaces() -> None:
    _assert_public_app_usage(Path(__file__).resolve().parents[1] / "examples")


@pytest.mark.parametrize(
    "mode",
    [
        "",
        "--minimal",
        "--sse",
        "--shell",
        "--stream",
        "--ai",
        "--skill",
        "--desktop",
        "--desktop --ai",
        "--desktop --stream",
    ],
)
def test_generated_apps_use_public_app_interfaces(
    mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    main(["new", "demo", *mode.split()])
    project = tmp_path / "demo"
    assert (project / "app.py").is_file()
    _assert_public_app_usage(project)
