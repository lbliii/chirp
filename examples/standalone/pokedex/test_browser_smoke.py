"""Exercise the managed Pokédex against its seeded SQLite database."""

import re

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_search_filter_view_and_detail(browser, example_browser_url) -> None:
    page = browser.new_page()
    try:
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, example_browser_url, assets)
        page.route(
            "https://raw.githubusercontent.com/PokeAPI/sprites/**", lambda route: route.abort()
        )
        page.goto(example_browser_url)
        assert page.evaluate("htmx.version") == HTMX_GA
        page.get_by_role("link", name="fire", exact=True).click()
        expect(page.locator(".type-filters .active")).to_have_text("fire")
        page.get_by_role("searchbox").fill("char")
        expect(page.locator(".card-name")).to_have_text(["Charmander", "Charmeleon", "Charizard"])
        page.get_by_role("link", name="List", exact=True).click()
        expect(page.locator(".list-row-name")).to_have_text(
            ["Charmander", "Charmeleon", "Charizard"]
        )
        expect(page.locator(".view-controls .active")).to_have_text("List")

        page.locator(".pokemon-list a").filter(has_text="Charizard").click()
        expect(page).to_have_url(re.compile(r"/pokemon/6\?"))
        expect(page.locator(".detail-name")).to_have_text("Charizard")
        page.reload()
        expect(page.locator(".detail-name")).to_have_text("Charizard")
        page.get_by_role("link", name="All Pokemon").click()
        expect(page.get_by_role("searchbox")).to_have_value("char")
        expect(page.locator(".type-filters .active")).to_have_text("fire")
        expect(page.locator(".view-controls .active")).to_have_text("List")
        expect(page.locator(".list-row-name")).to_have_text(
            ["Charmander", "Charmeleon", "Charizard"]
        )
        page.get_by_role("link", name="Grid", exact=True).click()
        expect(page.locator(".card-name")).to_have_count(3)
        assert set(loaded) == set(assets)
        assert not unexpected
    finally:
        page.close()


def test_grid_loads_next_page_once_on_scroll(browser, example_browser_url) -> None:
    page = browser.new_page(viewport={"width": 600, "height": 400})
    try:
        route_browser_assets(page, example_browser_url, htmx_browser_assets(HTMX_GA))
        page.route(
            "https://raw.githubusercontent.com/PokeAPI/sprites/**", lambda route: route.abort()
        )
        fetched_pages = []
        page.on(
            "request",
            lambda request: fetched_pages.append(request.url) if "page=2" in request.url else None,
        )
        page.goto(example_browser_url)
        cards = page.locator(".pokemon-grid .card-name")
        expect(cards).to_have_count(12)
        page.locator(".grid-more").scroll_into_view_if_needed()
        expect(cards).to_have_count(24)
        assert len(set(cards.all_inner_texts())) == 24
        page.evaluate("window.scrollTo(0, 0)")
        page.locator(".grid-more").scroll_into_view_if_needed()
        expect(cards).to_have_count(24)
        assert len(fetched_pages) == 1
        expect(page.get_by_role("button", name="Next")).to_be_enabled()
    finally:
        page.close()
