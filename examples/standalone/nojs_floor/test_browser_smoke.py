"""Exercise progressive enhancement through real browser form submissions."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_plain_form_with_javascript_disabled(example_browser_url: str, browser) -> None:
    page = browser.new_page(java_script_enabled=False)
    try:
        page.goto(example_browser_url)
        title = page.get_by_label("Title", exact=True)
        title.fill("No JavaScript")
        with page.expect_response(example_browser_url + "/notes") as submit:
            page.get_by_role("button", name="Add note").click()
        assert submit.value.status == 303
        assert "hx-request" not in submit.value.request.headers
        expect(page.get_by_text("No JavaScript", exact=True)).to_be_visible()
    finally:
        page.close()


def test_managed_form_validation_preserves_list_and_focus(
    example_browser_url: str, browser
) -> None:
    page = browser.new_page()
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, example_browser_url, assets)
    try:
        page.goto(example_browser_url)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        page.evaluate("window.originalList = document.querySelector('#note-list')")
        title = page.get_by_label("Title", exact=True)
        body = page.get_by_label("Body", exact=True)
        title.fill("ab")
        body.fill("Keep the draft")
        with page.expect_response(example_browser_url + "/notes") as invalid:
            title.press("Enter")
        assert invalid.value.status == 422
        assert invalid.value.request.headers["hx-request-type"] == "partial"
        expect(page.locator("#create-form .field-error")).to_be_visible()
        expect(title).to_be_focused()
        expect(body).to_have_value("Keep the draft")
        assert page.evaluate("window.originalList === document.querySelector('#note-list')")

        title.fill("Corrected draft")
        with page.expect_response(example_browser_url + "/notes") as corrected:
            title.press("Enter")
        assert corrected.value.status == 200
        expect(page.locator("#note-list")).to_contain_text("Corrected draft")
        expect(page.locator("#note-count")).to_have_text("3 notes")
        expect(page.locator(".field-error")).to_have_count(0)
        expect(body).to_have_value("")
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
    finally:
        page.close()
