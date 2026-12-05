"""Cold lazy-page route preview coverage."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from chirp import App
from chirp.cli._routes import collect_routes_result
from chirp.config import AppConfig
from chirp.docs.autodoc import generate_autodoc
from chirp.pages import discovery


def test_lazy_preview_reuses_page_imports_and_defers_html_metadata(tmp_path: Path) -> None:
    pages = tmp_path / "pages"
    pages.mkdir()
    marker = tmp_path / "imports.txt"
    (pages / "_layout.html").write_text("{# target: main #}", encoding="utf-8")
    (pages / "page.html").write_text("<main id='main'>home</main>", encoding="utf-8")
    (pages / "_context.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text(Path({str(marker)!r}).read_text() + 'c')\n"
        "def context(): return {}\n",
        encoding="utf-8",
    )
    (pages / "_meta.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text(Path({str(marker)!r}).read_text() + 'm')\n"
        "META = {'title': 'Home'}\n",
        encoding="utf-8",
    )
    (pages / "page.py").write_text(
        "from pathlib import Path\n"
        f"p = Path({str(marker)!r})\n"
        "p.write_text(p.read_text() + 'x' if p.exists() else 'x')\n"
        "name = 'home'\n"
        'def get():\n    """Show the home page."""\n    return \'ok\'\n',
        encoding="utf-8",
    )

    app = App(AppConfig(template_dir=None, lazy_pages=True))
    app.mount_pages(str(pages))
    with (
        patch("chirp.cli._routes.resolve_app", return_value=app),
        patch.object(
            discovery, "_parse_layout_metadata", wraps=discovery._parse_layout_metadata
        ) as layout_metadata,
    ):
        cold_rows = collect_routes_result("site:app")["routes"]
        assert next(row for row in cold_rows if row["path"] == "/")["handler"] == (
            "page_wrapper (home)"
        )
        assert marker.read_text(encoding="utf-8") == "x"
        layout_metadata.assert_not_called()
        assert generate_autodoc(app) == ()

        app.freeze()
        layout_metadata.assert_called_once()
        assert collect_routes_result("site:app")["routes"] == cold_rows

    assert marker.read_text(encoding="utf-8") == "xcm"
    docs = generate_autodoc(app)
    assert [doc.title for doc in docs] == [
        f"{', '.join(row['methods'])} {row['path']}" for row in cold_rows
    ]
    assert next(doc for doc in docs if doc.title == "GET /").metadata.description == (
        "Show the home page."
    )


def test_lazy_preview_preserves_order_and_methods_without_html_reads(tmp_path: Path) -> None:
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "a.py").write_text("def get():\n    return 'a'\n", encoding="utf-8")
    child = pages / "{item}"
    child.mkdir()
    (child / "b.py").write_text("def post(item):\n    return item\n", encoding="utf-8")

    app = App(AppConfig(template_dir=None, lazy_pages=True))
    preview = app._registry.preview_lazy_page_routes(str(pages))

    assert [(route.path, route.methods) for route in preview] == [
        ("/a", ["GET"]),
        ("/{item}/b", ["POST"]),
    ]
