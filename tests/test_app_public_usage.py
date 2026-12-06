"""Protect App boundaries in examples, generated projects and migrated integrations."""

from pathlib import Path

import pytest

from chirp.cli import main
from scripts.private_api_ratchet import scan_source


def _private_app_accesses(root: Path, path: Path) -> list[str]:
    findings = scan_source((root / path).read_text(encoding="utf-8"), str(path))
    return [
        f"{path}:{finding.line} uses {finding.symbol}"
        for finding in findings
        if finding.symbol.startswith(("chirp.App._", "chirp.app.App._"))
    ]


def _assert_public_app_usage(root: Path) -> None:
    violations = []
    for file in sorted(root.rglob("*.py")):
        path = file.relative_to(root)
        if file.name == "conftest.py" or file.name.startswith("test_"):
            continue
        if any(part.startswith(".") or part == "tests" for part in path.parts):
            continue
        violations.extend(_private_app_accesses(root, path))
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    "module", ["ext/chirp_ui.py", "ext/milo.py", "skill/mount.py", "cli/_shapes_codegen.py"]
)
def test_integrations_use_app_interfaces(module: str) -> None:
    root = Path(__file__).resolve().parents[1]
    assert not _private_app_accesses(root, Path("src/chirp") / module)


def test_copyable_examples_use_public_app_interfaces() -> None:
    _assert_public_app_usage(Path(__file__).resolve().parents[1] / "examples")


@pytest.mark.parametrize(
    "mode", ["", "--minimal", "--sse", "--shell", "--stream", "--ai", "--skill"]
)
def test_generated_apps_use_public_app_interfaces(
    mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    main(["new", "demo", *([mode] if mode else [])])
    project = tmp_path / "demo"
    assert (project / "app.py").is_file()
    _assert_public_app_usage(project)
