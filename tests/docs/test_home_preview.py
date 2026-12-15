"""Keep the public preview used when another docs site links to Chirp."""

import json
import runpy
from pathlib import Path

import pytest


def test_home_preview_uses_only_the_public_root_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FURA_OUTPUT_ROOT", str(tmp_path))
    script = Path(__file__).resolve().parents[2] / "site" / "verify_pages.py"
    stage = runpy.run_path(str(script))["stage"]
    public = tmp_path / "public"
    public.mkdir()
    pages = [
        {"url": "/chirp/api/", "title": "API", "description": "Other page"},
        {"url": "/chirp/", "title": "Chirp", "description": "Web framework", "extra": "omit"},
    ]
    (public / "meta.json").write_text(json.dumps({"pages": pages}))
    stage()
    preview = tmp_path / "pages" / "index.json"
    assert json.loads(preview.read_text()) == {"title": "Chirp", "excerpt": "Web framework"}
    assert not (public / "index.json").exists()


def test_staging_preserves_a_publisher_provided_home_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FURA_OUTPUT_ROOT", str(tmp_path))
    script = Path(__file__).resolve().parents[2] / "site" / "verify_pages.py"
    stage = runpy.run_path(str(script))["stage"]
    public = tmp_path / "public"
    public.mkdir()
    native = '{"title":"Chirp","excerpt":"Built by the publisher"}'
    (public / "index.json").write_text(native)
    stage()
    assert (tmp_path / "pages" / "index.json").read_text() == native
