"""Run the Todo forms and mutations in Chromium against temporary SQLite."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_todo_mutations_and_inline_validation(browser, example_browser_url) -> None:
    url = example_browser_url
    page = browser.new_page()
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, url, assets)

    def submit(button, method, path, status) -> None:
        with page.expect_response(
            lambda response: response.url == url + path and response.request.method == method
        ) as submitted:
            button.click()
        response = submitted.value
        assert response.status == status
        assert response.request.headers["hx-request"] == "true"
        assert response.request.headers["x-csrf-token"] == token

    try:
        page.goto(url)
        assert page.evaluate("htmx.version") == HTMX_GA
        token = page.locator('meta[name="csrf-token"]').get_attribute("content")
        assert token
        draft = page.get_by_role("textbox", name="Todo text")
        add = page.get_by_role("button", name="Add")
        rows = page.locator("#todo-list li").filter(has=page.get_by_role("button", name="remove"))
        first = rows.filter(has_text="Keep this item")
        second = rows.filter(has_text="Remove this item")

        draft.fill("Keep this item")
        submit(add, "POST", "/todos", 200)
        expect(first).to_be_visible()
        draft.fill("   ")
        submit(add, "POST", "/todos", 422)
        expect(page.get_by_role("alert")).to_have_text("Todo text is required")
        expect(draft).to_have_value("   ")
        expect(rows).to_have_count(1)
        expect(first).to_be_visible()

        draft.fill("Remove this item")
        submit(add, "POST", "/todos", 200)
        expect(page.get_by_role("alert")).to_have_count(0)
        expect(rows).to_have_count(2)

        # The same session cannot mutate a row without its CSRF token.
        assert page.request.post(url + "/todos/1/toggle").status == 403
        submit(first.get_by_role("button", name="todo", exact=True), "POST", "/todos/1/toggle", 200)
        expect(first.locator(".done")).to_have_text("Keep this item")
        submit(second.get_by_role("button", name="remove"), "DELETE", "/todos/2", 200)
        expect(second).to_have_count(0)

        page.reload()
        expect(rows).to_have_count(1)
        expect(first.locator(".done")).to_have_text("Keep this item")
        assert set(loaded) == set(assets)
        assert not unexpected
    finally:
        page.close()


def test_plain_add_keeps_validation_and_redirect(browser, example_browser_url) -> None:
    url = example_browser_url
    page = browser.new_page(java_script_enabled=False)
    try:
        page.goto(url)
        draft = page.get_by_role("textbox", name="Todo text")
        add = page.get_by_role("button", name="Add")
        for text, status in (("   ", 422), ("Plain browser", 303)):
            draft.fill(text)
            with page.expect_response(
                lambda response: (
                    response.url == url + "/todos" and response.request.method == "POST"
                )
            ) as submitted:
                add.click()
            response = submitted.value
            assert response.status == status
            assert "hx-request" not in response.request.headers
            if status == 422:
                expect(page.get_by_role("heading", name="Todos")).to_be_visible()
                expect(page.get_by_role("alert")).to_have_text("Todo text is required")
                expect(draft).to_have_value("   ")
            else:
                assert response.headers["location"] == "/"
                expect(page).to_have_url(url + "/")
                expect(page.get_by_text("Plain browser", exact=True)).to_be_visible()
    finally:
        page.close()
