"""Exercise native drag-and-drop and recipe mutations in Chromium."""

from urllib.parse import parse_qs

import pytest

from tests.helpers.htmx_browser import HTMX_GA, chirpui_browser_assets, route_browser_assets

pytest.importorskip("chirp_ui")
pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.issue(689)

_SEED_ORDER = [
    "Preheat oven to 375°F",
    "Dice onions and mince garlic",
    "Sauté vegetables in olive oil",
    "Season with salt, pepper, and herbs",
    "Transfer to baking dish and cover",
    "Bake until golden brown",
]


def _expect_recipe(page, order):
    expect(page.locator("#step-count .chirpui-stat__value")).to_have_text(str(len(order)))
    expect(page.locator("#step-list .chirpui-sortable__item strong")).to_have_text(
        [f"{position}. {step}" for position, step in enumerate(order, start=1)]
    )
    expect(page.locator("#recipe-preview li strong")).to_have_text(order)


def test_drag_saves_order_and_preserves_the_add_draft(browser, example_browser_url):
    url = example_browser_url
    assets = chirpui_browser_assets()
    with browser.new_context() as context:
        page = context.new_page()
        loaded, unexpected = route_browser_assets(page, url, assets)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        posts = []
        page.on(
            "request", lambda request: posts.append(request) if request.method == "POST" else None
        )
        page.goto(url)

        _expect_recipe(page, _SEED_ORDER)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        expect(page.locator('script[data-chirp="htmx"]')).to_have_count(1)
        expect(page.locator('script[data-chirp="alpine"]')).to_have_count(1)
        assert sorted(loaded) == sorted(assets)

        draft = page.get_by_role("textbox", name="Instruction")
        draft.fill("Let the dish")
        draft.evaluate("input => window.originalDraft = input")
        items = page.locator("#step-list .chirpui-sortable__item")
        with page.expect_response(
            lambda response: response.url == f"{url}/reorder" and response.request.method == "POST"
        ) as reorder:
            items.nth(0).drag_to(items.nth(2))
        assert reorder.value.status == 200
        request = reorder.value.request
        body = parse_qs(request.post_data or "")
        assert body["from_idx"] == ["0"]
        assert body["to_idx"] == ["2"]
        assert body["_csrf_token"] == [
            page.locator('#reorder-form input[name="_csrf_token"]').input_value()
        ]
        assert request.headers["x-csrf-token"] == body["_csrf_token"][0]
        assert request.headers["hx-request"] == "true"
        dragged_order = [*_SEED_ORDER[1:3], _SEED_ORDER[0], *_SEED_ORDER[3:]]
        _expect_recipe(page, dragged_order)
        expect(draft).to_have_value("Let the dish")
        assert draft.evaluate("input => input.isConnected && input === window.originalDraft")
        assert len(posts) == 1

        draft.evaluate(
            "input => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }"
        )
        draft.press_sequentially(" cool")
        with page.expect_response(
            lambda response: response.url == f"{url}/steps" and response.request.method == "POST"
        ) as addition:
            page.get_by_role("button", name="Add Step").click()
        assert addition.value.status == 200
        added_order = [*dragged_order, "Let the dish cool"]
        _expect_recipe(page, added_order)
        expect(draft).to_have_value("")

        with page.expect_response(
            lambda response: (
                response.url == f"{url}/steps/delete" and response.request.method == "POST"
            )
        ) as deletion:
            items.filter(has_text="Let the dish cool").get_by_role(
                "button", name="Remove step"
            ).click()
        assert deletion.value.status == 200
        _expect_recipe(page, dragged_order)
        assert [request.url.removeprefix(url) for request in posts] == [
            "/reorder",
            "/steps",
            "/steps/delete",
        ]

        assert page.reload().status == 200
        _expect_recipe(page, dragged_order)
        assert not unexpected
        assert not errors


def test_add_and_remove_submit_with_javascript_disabled(browser, example_browser_url):
    url = example_browser_url
    with browser.new_context(java_script_enabled=False) as context:
        page = context.new_page()
        route_browser_assets(page, url, {})
        page.goto(url)
        page.get_by_role("textbox", name="Instruction").fill("Plate the vegetables")
        with page.expect_navigation() as addition:
            page.get_by_role("button", name="Add Step").click()
        assert addition.value.status == 200
        assert addition.value.request.method == "POST"
        _expect_recipe(page, [*_SEED_ORDER, "Plate the vegetables"])

        item = page.locator("#step-list .chirpui-sortable__item").filter(
            has_text="Plate the vegetables"
        )
        with page.expect_navigation() as deletion:
            item.get_by_role("button", name="Remove step").click()
        assert deletion.value.status == 200
        assert deletion.value.request.method == "POST"
        _expect_recipe(page, _SEED_ORDER)
