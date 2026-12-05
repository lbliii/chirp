"""Real browser proof for the managed default and the htmx 2.0.10 rollback."""

import pytest

from tests.helpers.htmx_browser import (
    HTMX_GA,
    HTMX_ROLLBACK,
    htmx_browser_assets,
    route_browser_assets,
)

pytest.importorskip("playwright")
pytestmark = pytest.mark.issue(543)

from playwright.sync_api import expect
from pounce.testing import TestServer

from .app import rollback_app


def test_managed_default_swaps_the_counter(example_app, browser) -> None:
    assets = htmx_browser_assets(HTMX_GA)
    with TestServer(example_app) as server:
        page = browser.new_page()
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(server.url)
            assert page.evaluate("window.htmx.version") == HTMX_GA
            page.evaluate("window.originalMain = document.querySelector('main')")
            with page.expect_response(server.url + "/increment") as increment:
                page.get_by_role("button", name="Increment").click()
            assert increment.value.status == 200
            assert increment.value.request.headers["hx-request-type"] == "partial"
            expect(page.locator("#counter .count")).to_have_text("1")
            assert page.evaluate("window.originalMain === document.querySelector('main')")
            assert sorted(loaded) == sorted(assets)
            assert not unexpected
            assert not errors
        finally:
            page.close()


def test_htmx_2010_fragment_oob_boost_and_sse(browser) -> None:
    assets = htmx_browser_assets(HTMX_ROLLBACK)
    with TestServer(rollback_app, compression=False) as server:
        page = browser.new_page()
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        errors: list[str] = []
        events: list[str] = []
        baseline_loads: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def record_request(request) -> None:
            if request.url.endswith("/events"):
                events.append(request.url)
            elif request.url == server.url + "/baseline":
                baseline_loads.append(request.url)

        page.on("request", record_request)
        page.add_init_script(
            """document.addEventListener("htmx:sseClose", event => {
                 if (event.target.id === "sse") window.legacySseClose = event.detail.type;
               });"""
        )
        try:
            page.goto(server.url + "/baseline")
            assert page.evaluate("window.htmx.version") == HTMX_ROLLBACK
            expect(page.locator("#sse-output #sse-connected")).to_have_text("connected")
            page.wait_for_function("window.legacySseClose === 'message'")
            assert events == [server.url + "/baseline/events"]
            assert sorted(loaded) == sorted(assets)

            with page.expect_response(server.url + "/baseline/increment") as increment:
                page.locator("#increment").click()
            assert increment.value.request.headers["hx-request"] == "true"
            assert "hx-request-type" not in increment.value.request.headers
            expect(page.locator("#counter .count")).to_have_text("1")
            expect(page.locator("#status")).to_have_text("count 1")

            with page.expect_response(server.url + "/baseline/boosted") as boosted:
                page.locator("#boost").click()
            assert boosted.value.request.headers["hx-boosted"] == "true"
            expect(page.locator("#panel")).to_have_text("boosted")
            expect(page).to_have_url(server.url + "/baseline/boosted")
            page.go_back()
            expect(page).to_have_url(server.url + "/baseline")
            expect(page.locator("#panel")).to_have_text("home")
            assert baseline_loads == [server.url + "/baseline"]
            assert not unexpected
            assert not errors
        finally:
            page.close()
