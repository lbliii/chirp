"""Offline checks for source-map provenance and navigation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import source_map

RENDER_PLAN = "src/chirp/templating/render_plan.py"


def commit(root: Path) -> None:
    source_map.git(root, "add", ".")
    source_map.git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.hooksPath=/dev/null",
        "commit",
        "-qm",
        "fixture",
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    source_map.git(root, "init", "-q")
    render = root / RENDER_PLAN
    render.parent.mkdir(parents=True)
    render.write_text("def build_render_plan(): ...\n", encoding="utf-8")
    (render.parent / "README.md").write_text("non-code file\n", encoding="utf-8")
    commit(root)
    return root


def write_index(root: Path) -> None:
    index = root / source_map.INDEX
    index.parent.mkdir()
    index.write_text(
        json.dumps(
            {
                "schema": source_map.INDEX_SCHEMA,
                "revision": source_map.head(root),
                "graphify": source_map.GRAPHIFY_VERSION,
                "nodes": {
                    "build": ["build_render_plan()", "templating/render_plan.py", "L293"],
                    "compose": ["_render_composition()", "server/negotiation.py", "L244"],
                    "serialize": ["serialize_rendered_plan()", "templating/render_plan.py", "L664"],
                },
                "edges": [
                    ["compose", "build", "calls", "INFERRED", "server/negotiation.py", "L263"],
                    ["compose", "serialize", "calls", "INFERRED", "server/negotiation.py", "L278"],
                ],
            }
        ),
        encoding="utf-8",
    )


def test_snapshot_uses_committed_source_only(repo: Path, tmp_path: Path) -> None:
    render = repo / RENDER_PLAN
    render.write_text("uncommitted edit\n", encoding="utf-8")
    (render.parent / "untracked.py").touch()
    output = tmp_path / "archive"
    paths = source_map.snapshot(repo, source_map.head(repo), output)
    assert paths == {"templating/render_plan.py"}
    assert (output / RENDER_PLAN).read_text(encoding="utf-8") == "def build_render_plan(): ...\n"


def test_symbol_neighbors_show_real_direction_and_sibling_call(repo: Path) -> None:
    write_index(repo)
    result = "\n".join(source_map.neighbors(repo, RENDER_PLAN, "build_render_plan"))
    assert "Anchor build_render_plan() at src/chirp/templating/render_plan.py:293" in result
    assert (
        "_render_composition() (src/chirp/server/negotiation.py:244) "
        "--calls [INFERRED]--> build_render_plan() (src/chirp/templating/render_plan.py:293) "
        "at src/chirp/server/negotiation.py:263"
    ) in result
    assert "Other calls from callers" in result
    assert "serialize_rendered_plan() (src/chirp/templating/render_plan.py:664)" in result


def test_rejects_stale_index(repo: Path) -> None:
    write_index(repo)
    (repo / RENDER_PLAN).write_text("# new revision\n", encoding="utf-8")
    commit(repo)
    with pytest.raises(ValueError, match="stale for HEAD"):
        source_map.neighbors(repo, RENDER_PLAN, None)


@pytest.mark.parametrize("path", ["/src/chirp/foo.py", "src/chirp/../foo.py", "docs/foo.py"])
def test_rejects_paths_outside_source(repo: Path, path: str) -> None:
    with pytest.raises(ValueError, match="repository-relative"):
        source_map.neighbors(repo, path, None)


def test_reports_missing_index_and_anchor(repo: Path) -> None:
    with pytest.raises(ValueError, match="No source map"):
        source_map.neighbors(repo, RENDER_PLAN, None)
    write_index(repo)
    with pytest.raises(ValueError, match="No indexed anchor"):
        source_map.neighbors(repo, RENDER_PLAN, "nonexistent")


def test_build_requests_standard_python_and_explains_bootstrap_failure(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_run = subprocess.run

    def fail_uv(command, **kwargs):
        if command[0] != "/test/uv":
            return real_run(command, **kwargs)
        assert command[command.index("--python") + 1] == "cpython@3.13"
        assert "VIRTUAL_ENV" not in kwargs["env"]
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "UV_PYTHON_DOWNLOADS" not in kwargs["env"]
        raise subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(source_map.shutil, "which", lambda _: "/test/uv")
    monkeypatch.setattr(source_map.subprocess, "run", fail_uv)
    monkeypatch.setenv("VIRTUAL_ENV", "/test/active-chirp-env")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-test-value")
    monkeypatch.delenv("UV_PYTHON_DOWNLOADS", raising=False)
    with pytest.raises(ValueError, match=r"uv python install 3\.13"):
        source_map.build(repo)
    assert not (repo / source_map.INDEX).exists()
