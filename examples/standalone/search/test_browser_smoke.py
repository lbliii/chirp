"""Exercise the live search form against the pinned htmx release."""

from collections.abc import Callable
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import Request, expect

_DEFAULT_ORDER = ["Python Crash Course", "Fluent Python"]
_TITLE_ORDER = ["Fluent Python", "Python Crash Course"]


def test_live_search_keeps_controls_and_url_in_sync(browser, example_browser_url: str) -> None:
    url = example_browser_url
    with browser.new_context() as context:
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, url, assets)
        requests: list[Request] = []

        def record_fetch(request: Request) -> None:
            if request.url.startswith(f"{url}/") and request.resource_type in {"fetch", "xhr"}:
                requests.append(request)

        page.on("request", record_fetch)
        page.goto(url)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert sorted(loaded) == sorted(assets)

        form = page.locator(".search-form")
        query = form.locator("[name=q]")
        genre = form.locator("[name=genre]")
        sort = form.locator("[name=sort]")
        results = page.locator(".book-title")
        expect(results).to_have_count(15)
        form.evaluate(
            """form => {
                window.searchForm = form;
                window.searchControls = Array.from(form.elements);
            }"""
        )

        def update(action: Callable[[], object], genre_value: str, sort_value: str) -> None:
            with page.expect_response(
                lambda response: response.request.headers.get("hx-request-type") == "partial"
            ) as update_response:
                action()
            response = update_response.value
            assert response.ok
            assert response.request.method == "GET"
            assert response.request.headers["hx-target"] == "div#results"
            assert parse_qs(urlsplit(response.url).query, keep_blank_values=True) == {
                "q": ["python"],
                "genre": [genre_value],
                "sort": [sort_value],
            }
            expect(page).to_have_url(response.url)
            expect(query).to_have_value("python")
            expect(genre).to_have_value(genre_value)
            expect(sort).to_have_value(sort_value)
            assert form.evaluate(
                """form => form === window.searchForm &&
                    window.searchControls.every((control, index) => form.elements[index] === control)"""
            )

        def type_query() -> None:
            query.press_sequentially("python")
            query.evaluate("el => el.setSelectionRange(2, 2)")

        update(type_query, "", "relevance")
        expect(results).to_have_text(_DEFAULT_ORDER)
        expect(query).to_be_focused()
        assert query.evaluate("el => [el.selectionStart, el.selectionEnd]") == [2, 2]

        genre.focus()
        update(lambda: genre.select_option("systems"), "systems", "relevance")
        expect(results).to_have_count(0)
        expect(page.locator("#results .meta")).to_have_text("0 books found")
        expect(genre).to_be_focused()

        update(lambda: genre.select_option("programming"), "programming", "relevance")
        expect(results).to_have_text(_DEFAULT_ORDER)
        expect(genre).to_be_focused()

        sort.focus()
        update(lambda: sort.select_option("title"), "programming", "title")
        expect(results).to_have_text(_TITLE_ORDER)
        expect(sort).to_be_focused()
        assert query.evaluate("el => [el.selectionStart, el.selectionEnd]") == [2, 2]
        assert len(requests) == 4

        deep_link = page.url
        page.evaluate("history.back()")
        expect(results).to_have_text(_DEFAULT_ORDER)
        expect(query).to_have_value("python")
        expect(genre).to_have_value("programming")
        expect(sort).to_have_value("relevance")
        page.evaluate("history.forward()")
        expect(results).to_have_text(_TITLE_ORDER)
        expect(query).to_have_value("python")
        expect(genre).to_have_value("programming")
        expect(sort).to_have_value("title")
        expect(page).to_have_url(deep_link)

        reloaded = page.reload()
        assert reloaded is not None
        assert reloaded.request.resource_type == "document"
        expect(results).to_have_text(_TITLE_ORDER)
        expect(query).to_have_value("python")
        expect(genre).to_have_value("programming")
        expect(sort).to_have_value("title")

        # Open the copied URL as a fresh document without relying on client state.
        deep_link_page = context.new_page()
        route_browser_assets(deep_link_page, url, assets)
        deep_link_page.goto(deep_link)
        expect(deep_link_page.locator(".book-title")).to_have_text(_TITLE_ORDER)
        expect(deep_link_page.locator("[name=q]")).to_have_value("python")
        expect(deep_link_page.locator("[name=genre]")).to_have_value("programming")
        expect(deep_link_page.locator("[name=sort]")).to_have_value("title")

        assert not unexpected
