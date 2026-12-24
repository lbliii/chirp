"""Verify that the real browser paints and progressively fills the streamed dashboard."""

import asyncio
import sys
from concurrent.futures import Future

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_dashboard_paints_before_deferred_cards_resolve(example_app, browser, monkeypatch) -> None:
    module = sys.modules["example_suspense_dashboard"]
    revenue = Future()
    orders = Future()
    visitors = Future()

    def loader(result):
        async def load():
            return await asyncio.wrap_future(result)

        return load

    monkeypatch.setattr(module, "load_revenue", loader(revenue))
    monkeypatch.setattr(module, "load_orders", loader(orders))
    monkeypatch.setattr(module, "load_visitors", loader(visitors))

    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        documents = []
        page.on(
            "request",
            lambda request: documents.append(request) if request.is_navigation_request() else None,
        )
        response = page.goto(server.url, wait_until="commit")
        assert response is not None
        assert response.ok

        heading = page.get_by_role("heading", name="Sales Dashboard")
        expect(heading).to_be_visible()
        page.wait_for_function(
            "performance.getEntriesByName('first-contentful-paint').length === 1"
        )
        assert page.evaluate("document.readyState") == "loading"
        heading.evaluate("heading => window.dashboardHeading = heading")
        for card in ("revenue", "orders", "visitors"):
            expect(page.locator(f"#{card} .skeleton").first).to_be_visible()

        pending = page.get_by_role("status")
        expect(pending).to_have_text("Loading recent orders")
        visitors.set_result({"current": 123, "peak_today": 456, "source": "organic"})
        live_visitors = page.locator("#visitors .big")
        expect(live_visitors).to_have_text("123")
        live_visitors.evaluate("node => window.visitorCount = node")
        expect(page.locator("#revenue .skeleton").first).to_be_visible()
        expect(page.locator("#orders .skeleton").first).to_be_visible()

        expect(pending).to_be_visible()
        orders.set_result([{"id": 1000, "customer": "Alice", "amount": "$25", "status": "shipped"}])
        expect(page.locator("#orders tbody td")).to_have_text(["#1000", "Alice", "$25", "shipped"])
        expect(page.locator("#revenue .skeleton").first).to_be_visible()
        assert live_visitors.evaluate("node => node === window.visitorCount")

        expect(pending).to_have_count(0)
        revenue.set_result({"total": "$105,000", "change": 2.5, "period": "last 30 days"})
        expect(page.locator("#revenue .big")).to_have_text("$105,000")
        page.wait_for_load_state()
        assert heading.evaluate("heading => heading === window.dashboardHeading")
        assert live_visitors.evaluate("node => node === window.visitorCount")
        for card in ("revenue", "orders", "visitors"):
            expect(page.locator(f"#{card}")).to_have_count(1)
        expect(page.locator(".skeleton, template[id^='_chirp_d_']")).to_have_count(0)
        assert len(documents) == 1
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
