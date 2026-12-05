"""Prove boosted shell navigation mounts and cleans up real islands."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, chirpui_browser_assets, route_browser_assets

pytest.importorskip("chirp_ui")
pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.issue(689)

_LIFECYCLE_PROBE = """
window.tickerAudit = {started: [], cleared: []};
const schedule = window.setInterval;
const cancel = window.clearInterval;
window.setInterval = function(callback, delay, ...args) {
  const id = schedule.call(this, callback, delay, ...args);
  if (delay === 2000 && callback.name === "tick") window.tickerAudit.started.push(id);
  return id;
};
window.clearInterval = function(id) {
  if (window.tickerAudit.started.includes(id)) window.tickerAudit.cleared.push(id);
  return cancel.call(this, id);
};
window.counterListeners = new WeakMap();
const add = EventTarget.prototype.addEventListener;
const remove = EventTarget.prototype.removeEventListener;
function trackedCounterListeners(button) {
  if (!window.counterListeners.has(button)) window.counterListeners.set(button, new Set());
  return window.counterListeners.get(button);
}
EventTarget.prototype.addEventListener = function(type, listener, ...args) {
  if (type === "click" && listener?.name === "onClick" && this.closest?.("#counter-root")) {
    trackedCounterListeners(this).add(listener);
  }
  return add.call(this, type, listener, ...args);
};
EventTarget.prototype.removeEventListener = function(type, listener, ...args) {
  if (type === "click" && listener?.name === "onClick" && this.closest?.("#counter-root")) {
    trackedCounterListeners(this).delete(listener);
  }
  return remove.call(this, type, listener, ...args);
};
"""


def test_shell_navigation_preserves_frame_and_cleans_up_islands(browser, example_browser_url):
    url = example_browser_url
    assets = chirpui_browser_assets()

    page = browser.new_page()
    errors = []
    documents = []
    local_assets = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "request", lambda req: documents.append(req.url) if req.is_navigation_request() else None
    )
    page.on("response", lambda res: local_assets.append(res.url) if res.ok else None)
    loaded, unexpected = route_browser_assets(page, url, assets)
    page.add_init_script(_LIFECYCLE_PROBE)

    def expect_page(path, heading, title, active, crumb):
        expect(page).to_have_url(url + path)
        expect(page).to_have_title(title)
        expect(
            page.locator("#main").get_by_role("heading", name=heading, exact=True)
        ).to_be_visible()
        expect(
            page.locator(".chirpui-sidebar__link[aria-current=page] .chirpui-sidebar__label")
        ).to_have_text(active)
        expect(page.locator(".chirpui-breadcrumbs [aria-current=page]")).to_have_text(crumb)
        assert page.evaluate(
            "document.querySelector('.chirpui-app-shell') === window.originalShell"
        )

    def visit(path):
        with page.expect_response(url + path) as navigated:
            page.locator(f'.chirpui-sidebar__link[href="{path}"]').click()
        response = navigated.value
        assert response.ok
        assert "hx-redirect" not in response.headers
        headers = response.request.headers
        assert headers["hx-boosted"] == "true"
        # htmx requests full selection when the ChirpUI outlet uses hx-select.
        assert headers["hx-request-type"] == "full"
        assert response.headers["x-chirp-render-intent"] == "fragment"
        assert headers["hx-target"] == "main#main"

    try:
        page.goto(url)
        assert page.evaluate("htmx.version") == HTMX_GA
        assert page.evaluate("Alpine.version") == "3.15.8"
        page.evaluate("window.originalShell = document.querySelector('.chirpui-app-shell')")
        expect_page("/", "Market Overview", "Islands Shell", "Overview", "Home")
        counter = page.locator("#counter-root button")
        expect(counter).to_have_text("Click to increment")
        counter.evaluate("button => window.oldCounter = button")
        assert counter.evaluate("button => window.counterListeners.get(button).size") == 1
        counter.click()
        expect(page.locator("#counter-value")).to_have_text("1")
        page.wait_for_function("tickerAudit.started.length === 1")
        first = page.evaluate("tickerAudit.started[0]")

        visit("/dashboard")
        expect_page("/dashboard", "Watchlist", "Dashboard", "Watchlist", "Dashboard")
        page.wait_for_function(
            "tickerAudit.started.length === 2 && tickerAudit.cleared.length === 1"
        )
        assert page.evaluate("tickerAudit.cleared") == [first]
        assert page.evaluate(
            "!oldCounter.isConnected && counterListeners.get(oldCounter).size === 0"
        )
        second = page.evaluate("tickerAudit.started[1]")

        visit("/about")
        expect_page("/about", "How Islands Work", "About", "How Islands Work", "About")
        expect(page.locator("#ticker-root, #counter-root")).to_have_count(0)
        page.wait_for_function("tickerAudit.cleared.length === 2")
        assert page.evaluate("tickerAudit.cleared") == [first, second]

        visit("/")
        expect_page("/", "Market Overview", "Islands Shell", "Overview", "Home")
        expect(counter).to_have_text("Click to increment")
        assert counter.evaluate(
            "button => button !== oldCounter && counterListeners.get(button).size === 1"
        )
        expect(page.locator("#counter-value")).to_have_text("0")
        counter.click()
        expect(page.locator("#counter-value")).to_have_text("1")
        page.wait_for_function("tickerAudit.started.length === 3")
        assert page.evaluate("tickerAudit.cleared") == [first, second]
        assert documents == [url + "/"]
        assert sorted(loaded) == sorted(assets)
        scripts = page.locator("script[src]").evaluate_all("nodes => nodes.map(node => node.src)")
        for asset in assets:
            assert scripts.count(asset) == 1, asset
        assert url + "/static/chirpui.css" in local_assets
        assert url + "/static/chirpui-alpine.js" in local_assets
        assert not unexpected
        assert not errors
    finally:
        page.close()


def test_plain_get_keeps_the_shell_outline(browser, example_browser_url):
    page = browser.new_page(java_script_enabled=False)
    try:
        route_browser_assets(page, example_browser_url, {})
        page.goto(example_browser_url + "/about")
        expect(page).to_have_title("About")
        expect(page.get_by_role("banner")).to_be_visible()
        expect(
            page.get_by_role("main").get_by_role("heading", name="How Islands Work")
        ).to_be_visible()
        expect(page.locator(".chirpui-sidebar__link")).to_have_count(3)
        expect(page.locator(".chirpui-breadcrumbs [aria-current=page]")).to_have_text("About")
    finally:
        page.close()
