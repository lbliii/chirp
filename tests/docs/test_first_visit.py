"""Exercise the same two files readers download and copy from the README."""

import re
import runpy
from pathlib import Path
from zipfile import ZipFile

import pytest

from chirp.testing import TestClient

ROOT = Path(__file__).resolve().parents[2]


async def test_search_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FURA_OUTPUT_ROOT", str(tmp_path))
    public = tmp_path / "public"
    public.mkdir()
    (public / "index.json").write_text("{}")
    runpy.run_path(str(ROOT / "site/verify_pages.py"))["stage"]()

    readme = (ROOT / "README.md").read_text()
    with ZipFile(tmp_path / "pages/fruit-search.zip") as archive:
        assert set(archive.namelist()) == {"app.py", "templates/search.html"}
        for name in archive.namelist():
            assert archive.read(name).decode() in readme
        archive.extractall(tmp_path)

    monkeypatch.chdir(tmp_path)
    app = runpy.run_path("app.py")["app"]
    async with TestClient(app) as client:
        page = await client.get("/search?q=ap")
        update = await client.get(
            "/search?q=ap", headers={"HX-Request": "true", "HX-Target": "results"}
        )
        empty = await client.fragment("/search?q=zz")

    assert page.status == update.status == empty.status == 200
    assert '<form method="get" action="/search"' in page.text
    assert 'value="ap"' in page.text
    assert update.text.strip().startswith('<ul id="results"')
    assert update.text.strip() in page.text
    assert re.findall(r"<li>(.*?)</li>", update.text) == ["apple", "apricot"]
    assert '<ul id="results"' in empty.text
    assert "<li>No matches</li>" in empty.text
