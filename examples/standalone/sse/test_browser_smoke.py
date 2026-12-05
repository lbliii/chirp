"""Exercise the managed native SSE feed through a real browser."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_native_feed_appends_and_closes(example_browser_url: str, browser) -> None:
    page = browser.new_page()
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, example_browser_url, assets)
    requests = []
    page.on(
        "request",
        lambda request: requests.append(request) if request.url.endswith("/events") else None,
    )
    page.add_init_script(
        """document.addEventListener('htmx:sse:close', event => {
             if (event.target.id === 'feed-source') window.feedClose = event.detail.reason;
           });"""
    )
    try:
        page.goto(example_browser_url)
        expect(page.locator("#notifications .notification")).to_have_count(4, timeout=15_000)
        expect(page.locator("#notifications .notification").first).to_contain_text("Welcome")
        expect(page.locator("#notifications .notification").last).to_contain_text("Resolved")
        expect(page.locator("#placeholder")).to_have_count(0)
        page.wait_for_function("window.feedClose === 'message'")
        expect(page.locator("#feed-source")).to_have_attribute("data-sse-state", "disconnected")
        assert len(requests) == 1
        assert requests[0].headers["hx-request-type"] == "partial"
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
    finally:
        page.close()
