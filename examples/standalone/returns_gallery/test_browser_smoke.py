"""Exercise the public gallery in Chromium with and without JavaScript."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_gallery_fragments_validation_and_streams(browser, example_browser_url) -> None:
    page = browser.new_page()
    url = example_browser_url
    try:
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, url, assets)
        page.add_init_script(
            "document.addEventListener('htmx:sse:close', "
            "event => { window.sseClose = event.detail.reason; })"
        )
        page.goto(url)
        assert page.evaluate("htmx.version") == HTMX_GA
        page.get_by_role("button", name="Load fragment").click()
        expect(page.get_by_text("Fragment value:").locator("strong")).not_to_have_text("—")

        page.get_by_role("button", name="Load via htmx").click()
        expect(page.locator("#page-target strong")).not_to_have_text("—")
        page.get_by_role("button", name="Trigger OOB swap").click()
        expect(page.locator("#oob-primary strong")).not_to_have_text("—")
        expect(page.locator("#oob-counter strong")).to_have_text(
            page.locator("#oob-primary strong").inner_text()
        )

        page.get_by_label("Name").fill("Ada")
        page.get_by_label("Email").fill("bad")
        with page.expect_response(url + "/validate") as failed:
            page.get_by_role("button", name="Submit").click()
        assert failed.value.status == 422
        expect(page.get_by_text("Valid email required.")).to_be_visible()
        expect(page.get_by_label("Name")).to_have_value("Ada")
        expect(page.get_by_label("Email")).to_have_value("bad")
        page.get_by_label("Email").fill("ada@example.com")
        page.get_by_role("button", name="Submit").click()
        expect(page.get_by_text("Form accepted:", exact=False)).to_be_visible()

        page.get_by_role("button", name="Increment counter").click()
        expect(page.locator("#mutation-counter strong")).to_have_text("1")

        expect(page.locator("#sse-log > div")).to_have_count(5, timeout=8_000)
        page.wait_for_function("window.sseClose === 'message'")
        page.get_by_role("link", name="Open Stream demo", exact=False).click()
        expect(page.locator("section h2")).to_have_text(
            ["Top section", "Middle section", "Bottom section"]
        )
        assert page.evaluate("htmx.version") == HTMX_GA
        page.get_by_role("link", name="back to gallery", exact=False).click()
        page.get_by_role("link", name="Open Suspense demo", exact=False).click()
        expect(page.get_by_text("event 4", exact=False)).to_be_visible()
        assert page.evaluate("htmx.version") == HTMX_GA
        assert set(loaded) == set(assets)
        assert not unexpected
    finally:
        page.close()


def test_gallery_plain_validation_and_mutation(browser, example_browser_url) -> None:
    page = browser.new_page(java_script_enabled=False)
    url = example_browser_url
    try:
        page.goto(url)
        counter = page.locator("#mutation-counter strong")

        def increment(expected):
            with page.expect_response(url + "/mutate") as submitted:
                page.get_by_role("button", name="Increment counter").click()
            assert submitted.value.status == 303
            expect(page).to_have_url(url + "/")
            expect(counter).to_have_text(expected)

        increment("1")
        page.get_by_label("Name").fill("Ada")
        page.get_by_role("button", name="Submit").click()
        expect(page.get_by_text("Valid email required.")).to_be_visible()
        expect(page.get_by_label("Name")).to_have_value("Ada")
        expect(counter).to_have_text("1")
        page.get_by_label("Email").fill("ada@example.com")
        page.get_by_role("button", name="Submit").click()
        expect(page.get_by_text("Form accepted:", exact=False)).to_be_visible()
        expect(counter).to_have_text("1")
        increment("2")
    finally:
        page.close()
