"""Browser proof for docs navigation, shared route references and Markdown edits."""

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect
from pounce.testing import TestServer

from chirp import App, AppConfig
from chirp.docs import DocsPlugin


def test_index_search_and_history_keep_docs_in_sync(browser, example_browser_url) -> None:
    with browser.new_page() as page:
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(example_browser_url + "/docs/")
        sidebar = page.locator("#doc_sidebar")
        active = sidebar.locator('[aria-current="page"]')
        article = page.locator("#doc_content")
        toc = page.locator("#doc_toc")
        intro = "/docs/getting-started/intro"
        contacts = "/docs/api/routes/contacts"
        search = sidebar.get_by_role("textbox")
        page.evaluate("window.docsOriginalSidebar = document.getElementById('doc_sidebar')")
        page.locator(f'#doc_list a[href="{intro}"]').click()
        expect(active).to_have_attribute("href", intro)
        expect(page).to_have_title("Introduction")
        expect(toc.get_by_text("Quick Start")).to_be_visible()
        expect(article).to_contain_text("Features")
        search.fill("Create a new contact")
        page.locator(f'#doc_list a[href="{contacts}"]').click()
        expect(active).to_have_attribute("href", contacts)
        expect(article).to_contain_text("List all contacts")
        expect(article).to_contain_text("Create a new contact")
        expect(toc.locator('a[href="#get-contacts"]')).to_be_visible()
        expect(toc.locator('a[href="#post-contacts"]')).to_be_visible()
        expect(toc).not_to_contain_text("Quick Start")
        expect(page.locator("#doc_navigation")).to_have_count(1)
        assert page.evaluate(
            "window.docsOriginalSidebar === document.getElementById('doc_sidebar')"
        )
        sidebar.locator(f'a[href="{intro}"]').click()
        expect(active).to_have_attribute("href", intro)
        expect(toc.get_by_text("Quick Start")).to_be_visible()
        page.go_back()
        expect(active).to_have_attribute("href", contacts)
        expect(toc.locator('a[href="#post-contacts"]')).to_be_visible()
        page.go_forward()
        expect(active).to_have_attribute("href", intro)
        expect(toc.get_by_text("Quick Start")).to_be_visible()
        assert not errors


@pytest.mark.parametrize("suspense", [False, True])
def test_markdown_edit_refreshes_article_navigation_and_search(browser, tmp_path, suspense) -> None:
    source = tmp_path / "guide.md"
    source.write_text("# Original\n\n## Old heading\n\nFirst draft.")
    (tmp_path / "other.md").write_text("# Other")
    app = App(
        AppConfig(
            debug=True,
            dev_browser_reload=False,
            htmx=True,
            managed_assets="bundle",
            template_dir=str(tmp_path),
        )
    )
    app.mount("/docs", DocsPlugin(tmp_path, suspense=suspense, autodoc=False, tools=False))
    with TestServer(app, compression=False) as server, browser.new_page() as page:
        page.goto(server.url + "/docs/guide")
        expect(page.locator("#doc_content")).to_contain_text("First draft.")
        expect(page.locator("#doc_sidebar [aria-current=page]")).to_have_text("Original")
        source.write_text("# Revised\n\n## Current heading\n\nPublished edit.")
        page.locator("#doc_sidebar input").fill("Published edit")
        page.locator('#doc_list a[href="/docs/guide"]').click()
        expect(page.locator("#doc_content")).to_contain_text("Published edit.")
        expect(page.locator("#doc_sidebar [aria-current=page]")).to_have_text("Revised")
        expect(page.locator("#doc_toc")).to_contain_text("Current heading")
        expect(page.locator("#doc_toc")).not_to_contain_text("Old heading")
        expect(page).to_have_title("Revised")
        page.locator('#doc_toc a[href="#current-heading"]').click()
        expect(page).to_have_url(server.url + "/docs/guide#current-heading")
        expect(page.locator("#current-heading")).to_be_visible()
