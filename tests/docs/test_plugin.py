"""Tests for chirp.docs.plugin — DocsPlugin mount, routes, fragment navigation."""

from __future__ import annotations

from pathlib import Path

import pytest

from chirp import App, AppConfig
from chirp.testing import TestClient


def _write_md(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def content_dir(tmp_path: Path) -> Path:
    """Create a temp content directory with sample docs."""
    _write_md(
        tmp_path / "intro.md",
        "---\ntitle: Introduction\norder: 1\ncategory: Getting Started\n"
        "description: Learn the basics\n---\n# Introduction\n\n"
        "Welcome to the **docs**.\n",
    )
    _write_md(
        tmp_path / "routing.md",
        "---\ntitle: Routing Guide\norder: 2\ncategory: Guides\n---\n"
        "# Routing\n\nRoutes map URLs to handlers.\n",
    )
    _write_md(
        tmp_path / "advanced/suspense.md",
        "---\ntitle: Suspense Streaming\norder: 1\ncategory: Advanced\n---\n"
        "# Suspense\n\nDefer heavy rendering.\n",
    )
    return tmp_path


@pytest.fixture
def app_with_docs(content_dir: Path, tmp_path: Path) -> App:
    """Create a Chirp app with DocsPlugin mounted."""
    from chirp.docs import DocsPlugin

    # Use a template dir that exists (even if empty — plugin adds its own loader)
    tpl_dir = tmp_path / "templates"
    tpl_dir.mkdir()

    app = App(AppConfig(template_dir=str(tpl_dir)))
    app.mount("/docs", DocsPlugin(content_dir=content_dir, title="Test Docs"))
    return app


# ── Mount & registration ─────────────────────────────────────────────────


class TestDocsPluginMount:
    def test_mount_succeeds(self, app_with_docs: App) -> None:
        # Plugin registers without error; freeze succeeds
        app_with_docs.freeze()

    def test_routes_registered(self, app_with_docs: App) -> None:
        app_with_docs.freeze()
        routes = app_with_docs._runtime_state.router.routes
        paths = {r.path for r in routes}
        assert "/docs/" in paths
        # catch-all route for doc pages
        assert any("{slug:path}" in p for p in paths)


# ── Index route ──────────────────────────────────────────────────────────


class TestDocsIndex:
    async def test_index_returns_200(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/")
            assert resp.status == 200

    async def test_index_contains_page_titles(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/")
            body = resp.text
            assert "Introduction" in body
            assert "Routing Guide" in body
            assert "Suspense Streaming" in body

    async def test_index_contains_docs_title(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/")
            assert "Test Docs" in resp.text

    async def test_index_links_to_pages(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/")
            assert 'href="/docs/intro"' in resp.text
            assert 'href="/docs/routing"' in resp.text
            assert 'href="/docs/advanced/suspense"' in resp.text


# ── Page route ───────────────────────────────────────────────────────────


class TestDocsPage:
    async def test_page_returns_200(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/intro")
            assert resp.status == 200

    async def test_page_contains_content(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/intro")
            body = resp.text
            assert "Introduction" in body
            assert "<strong>" in body or "docs" in body

    async def test_nested_page(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/advanced/suspense")
            assert resp.status == 200
            assert "Suspense" in resp.text

    async def test_missing_page_returns_404(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/nonexistent")
            assert resp.status == 404

    async def test_page_has_sidebar_nav(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/intro")
            # Sidebar should contain links to other pages
            assert "chirp-docs-sidebar" in resp.text
            assert "Routing Guide" in resp.text


# ── Fragment navigation (htmx) ──────────────────────────────────────────


class TestFragmentNavigation:
    async def test_htmx_request_returns_fragment(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get(
                "/docs/intro",
                headers={"HX-Request": "true"},
            )
            assert resp.status == 200
            body = resp.text
            # Fragment should contain the content block but not the full sidebar
            assert "Introduction" in body
            # The fragment is the doc_content block — an <article> with id
            assert "doc_content" in body

    async def test_browser_request_returns_full_page(self, app_with_docs: App) -> None:
        async with TestClient(app_with_docs) as client:
            resp = await client.get("/docs/intro")
            assert resp.status == 200
            body = resp.text
            # Full page includes sidebar
            assert "chirp-docs-sidebar" in body
            assert "doc_content" in body


# ── Draft handling ───────────────────────────────────────────────────────


class TestDraftHandling:
    async def test_drafts_excluded_by_default(self, tmp_path: Path) -> None:
        from chirp.docs import DocsPlugin

        content = tmp_path / "content"
        content.mkdir()
        _write_md(content / "published.md", "---\ntitle: Published\n---\nContent")
        _write_md(content / "draft.md", "---\ntitle: Draft\ndraft: true\n---\nContent")

        tpl_dir = tmp_path / "templates"
        tpl_dir.mkdir()
        app = App(AppConfig(template_dir=str(tpl_dir)))
        app.mount("/docs", DocsPlugin(content_dir=content))

        async with TestClient(app) as client:
            resp = await client.get("/docs/")
            assert "Published" in resp.text
            assert "Draft" not in resp.text

            resp = await client.get("/docs/draft")
            assert resp.status == 404

    async def test_drafts_included_when_requested(self, tmp_path: Path) -> None:
        from chirp.docs import DocsPlugin

        content = tmp_path / "content"
        content.mkdir()
        _write_md(content / "draft.md", "---\ntitle: Draft\ndraft: true\n---\nContent")

        tpl_dir = tmp_path / "templates"
        tpl_dir.mkdir()
        app = App(AppConfig(template_dir=str(tpl_dir)))
        app.mount("/docs", DocsPlugin(content_dir=content, include_drafts=True))

        async with TestClient(app) as client:
            resp = await client.get("/docs/draft")
            assert resp.status == 200
            assert "Draft" in resp.text


# ── Index/landing page convention ────────────────────────────────────────


class TestLandingPageRouting:
    async def test_index_md_serves_at_directory_slug(self, tmp_path: Path) -> None:
        from chirp.docs import DocsPlugin

        content = tmp_path / "content"
        content.mkdir()
        (content / "guides").mkdir()
        _write_md(
            content / "guides/_index.md",
            "---\ntitle: Guides\ncategory: Guides\norder: 0\n---\n# Guides\n\nGuide overview.",
        )
        _write_md(
            content / "guides/routing.md",
            "---\ntitle: Routing\ncategory: Guides\norder: 1\n---\n# Routing",
        )

        tpl_dir = tmp_path / "templates"
        tpl_dir.mkdir()
        app = App(AppConfig(template_dir=str(tpl_dir)))
        app.mount("/docs", DocsPlugin(content_dir=content))

        async with TestClient(app) as client:
            # Landing page served at /docs/guides (not /docs/guides/_index)
            resp = await client.get("/docs/guides")
            assert resp.status == 200
            assert "Guide overview" in resp.text

            # Child page works normally
            resp = await client.get("/docs/guides/routing")
            assert resp.status == 200
            assert "Routing" in resp.text

    async def test_landing_page_linked_in_sidebar(self, tmp_path: Path) -> None:
        from chirp.docs import DocsPlugin

        content = tmp_path / "content"
        content.mkdir()
        (content / "guides").mkdir()
        _write_md(
            content / "guides/_index.md",
            "---\ntitle: Guides\ncategory: Guides\n---\n# Guides",
        )
        _write_md(
            content / "guides/routing.md",
            "---\ntitle: Routing\ncategory: Guides\n---\n# Routing",
        )

        tpl_dir = tmp_path / "templates"
        tpl_dir.mkdir()
        app = App(AppConfig(template_dir=str(tpl_dir)))
        app.mount("/docs", DocsPlugin(content_dir=content))

        async with TestClient(app) as client:
            resp = await client.get("/docs/")
            body = resp.text
            # Category heading links to landing page
            assert 'href="/docs/guides"' in body
            # Child page also linked
            assert 'href="/docs/guides/routing"' in body


async def test_serving_skips_freeze_search_extraction(app_with_docs: App, monkeypatch) -> None:
    from chirp.docs import plugin

    def unexpected_extraction(html: object) -> str:
        pytest.fail("live requests do not need static search data")

    monkeypatch.setattr(plugin, "_block_body_text", unexpected_extraction)
    async with TestClient(app_with_docs) as client:
        for headers in ({}, {"HX-Request": "true"}):
            response = await client.get("/docs/intro", headers=headers)
            assert response.status == 200
            assert "Welcome" in response.text


async def test_index_search_and_page_share_persistent_navigation_target(app_with_docs: App) -> None:
    """Replacing the article must leave a target for the next link or search."""
    import re

    async with TestClient(app_with_docs) as client:
        for path in ("/docs/", "/docs/search?q=introduction", "/docs/intro"):
            page = await client.get(path)
            assert page.status == 200
            assert page.text.count('id="doc_list"') == 1
            links = re.findall(r"<a [^>]*hx-get=[^>]*>", page.text)
            assert links
            for link in links:
                assert 'hx-target="#doc_list"' in link
                assert 'hx-swap="innerHTML"' in link

        fragment = await client.get(
            "/docs/intro", headers={"HX-Request": "true", "HX-Target": "doc_list"}
        )
        assert fragment.status == 200
        assert fragment.text.count('id="doc_content"') == 1
        assert 'id="doc_list"' not in fragment.text
        assert 'id="doc_sidebar"' not in fragment.text


async def test_suspense_docs_link_does_not_nest_another_shell(content_dir: Path) -> None:
    from chirp.docs import DocsPlugin

    app = App(AppConfig(template_dir=str(content_dir)))
    app.mount("/docs", DocsPlugin(content_dir, suspense=True, autodoc=False))
    async with TestClient(app) as client:
        full = await client.get("/docs/intro")
        assert 'id="doc_sidebar"' in full.text
        assert "Loading content" in full.text
        link = await client.get(
            "/docs/intro", headers={"HX-Request": "true", "HX-Target": "doc_list"}
        )
        assert link.status == 200
        assert 'id="doc_sidebar"' not in link.text
        assert 'id="doc_list"' not in link.text
        assert link.text.count('id="doc_content"') == 1
        assert "Welcome" in link.text


async def test_debug_markdown_snapshot_refreshes_on_edits(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    from chirp.docs import DocsPlugin, frontmatter

    source = tmp_path / "guide.md"
    source.write_text("# Old title\n\nOld content")
    (tmp_path / "other.md").write_text("# Other")
    app = App(AppConfig(debug=True, template_dir=str(tmp_path), dev_browser_reload=False))
    app.mount("/docs", DocsPlugin(tmp_path))
    async with TestClient(app) as client:
        assert "Old content" in (await client.get("/docs/guide")).text
        parsed = []
        original = frontmatter.parse_file

        def record(path, root):
            parsed.append(path)
            return original(path, root)

        monkeypatch.setattr(frontmatter, "parse_file", record)
        source.write_text("# New title\n\nNew content")
        responses = await asyncio.gather(*(client.get("/docs/guide") for _ in range(4)))
        for response in responses:
            assert "New content" in response.text
            assert "Old title" not in response.text
        assert parsed == [source]
        assert "New title" in (await client.get("/docs/search?q=New")).text
        assert "New title" in (await client.get("/docs/")).text
        assert "API Reference" in responses[0].text

        source.write_text("---\ndraft: true\n---\n# Hidden")
        assert (await client.get("/docs/guide")).status == 404
        new = tmp_path / "added.md"
        new.write_text("# Added")
        assert "Hidden" not in (await client.get("/docs/")).text
        assert (await client.get("/docs/added")).status == 200
        new.unlink()
        assert (await client.get("/docs/added")).status == 404


@pytest.mark.parametrize("debug", [True, False])
async def test_snapshot_stays_fixed_without_markdown_reload(tmp_path: Path, debug: bool) -> None:
    from chirp.docs import DocsPlugin

    source = tmp_path / "guide.md"
    source.write_text("# Original")
    config = AppConfig(
        debug=debug, template_dir=str(tmp_path), reload_include=() if debug else (".md",)
    )
    app = App(config)
    app.mount("/docs", DocsPlugin(tmp_path, autodoc=False))
    async with TestClient(app) as client:
        source.write_text("# Changed")
        assert "Original" in (await client.get("/docs/guide")).text


async def test_targeted_navigation_carries_toc_and_sidebar_only_for_doc_list(
    app_with_docs: App,
) -> None:
    async with TestClient(app_with_docs) as client:
        url = "/docs/intro"
        narrow = await client.get(url, headers={"HX-Request": "true", "HX-Target": "doc_content"})
        assert "doc_navigation" not in narrow.text
        assert "doc_toc" not in narrow.text
        targeted = await client.get(
            url, headers={"HX-Request": "true", "HX-Target": "main#doc_list"}
        )
        assert '<nav id="doc_toc"' in targeted.text
        assert '<div id="doc_navigation" hx-swap-oob="true">' in targeted.text
        assert 'href="/docs/intro" aria-current="page"' in targeted.text
        assert "HX-Target" in targeted.header("vary")
        restore = await client.get(
            url,
            headers={
                "HX-Request": "true",
                "HX-Target": "doc_list",
                "HX-History-Restore-Request": "true",
            },
        )
        assert "<body>" in restore.text
        assert "hx-swap-oob=" not in restore.text


async def test_debug_reload_retries_an_editor_replacement(tmp_path: Path, monkeypatch) -> None:
    from chirp.docs import DocsPlugin, frontmatter

    path = tmp_path / "guide.md"
    path.write_text("# First")
    app = App(AppConfig(debug=True, template_dir=str(tmp_path), dev_browser_reload=False))
    app.mount("/docs", DocsPlugin(tmp_path, autodoc=False))
    async with TestClient(app) as client:
        original = frontmatter.parse_file

        def replace_during_read(source, root):
            doc = original(source, root)
            if doc.title == "Intermediate":
                source.write_text("# Final revision")
            return doc

        monkeypatch.setattr(frontmatter, "parse_file", replace_during_read)
        path.write_text("# Intermediate")
        response = await client.get("/docs/guide")
        assert "Final revision" in response.text
        assert "Intermediate" not in response.text


async def test_search_reuses_matches_but_renders_each_query(tmp_path: Path, monkeypatch) -> None:
    from chirp.docs import DocsPlugin, search

    source = tmp_path / "guide.md"
    source.write_text("# First\n\nLive topic")
    app = App(AppConfig(debug=True, template_dir=str(tmp_path), dev_browser_reload=False))
    app.mount("/docs", DocsPlugin(tmp_path, autodoc=False))
    async with TestClient(app) as client:

        async def find(term):
            r = await client.get(f"/docs/search?q={term}", headers={"HX-Request": "true"})
            assert r.status == 200
            return r.text

        assert "First" in await find("live")
        with monkeypatch.context() as patch:
            patch.setattr(search, "_score", lambda *_: pytest.fail("repeated full scan"))
            assert "LIVE" in await find("LIVE")

        source.write_text("# Second\n\nLive replacement")
        updated = await find("live")
        assert "Second" in updated
        assert "First" not in updated
        source.unlink()
        assert "No pages found" in await find("live")
        source.write_text("# Third\n\nLive")
        assert "Third" in await find("live")
