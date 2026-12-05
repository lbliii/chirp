"""Browser proof for managed htmx mutations and the native add form."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_managed_htmx_mutations_preserve_the_page_shell(browser, example_browser_url) -> None:
    url = example_browser_url
    assets = htmx_browser_assets(HTMX_GA)
    page = browser.new_page()
    loaded, unexpected = route_browser_assets(page, url, assets)
    errors: list[str] = []
    document_requests: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "request",
        lambda request: (
            document_requests.append(request.url) if request.resource_type == "document" else None
        ),
    )
    page.on("dialog", lambda dialog: dialog.accept())
    try:
        page.goto(url)
        assert page.evaluate("htmx.version") == HTMX_GA
        page.evaluate("""
            window.originalShell = Array.from(document.querySelectorAll('h1, #task-count, form, footer'))
        """)
        count = page.locator("#task-count")
        task = page.get_by_role("listitem").filter(has_text="Send the meeting notes")
        expect(count).to_have_text("3 tasks")

        page.get_by_role("textbox", name="Task").fill("Send the meeting notes")
        with page.expect_response(url + "/tasks") as added:
            page.get_by_role("button", name="Add", exact=True).click()
        expect(task).to_be_visible()
        expect(count).to_have_text("4 tasks")

        with page.expect_response(url + "/tasks/4/toggle") as toggled:
            task.get_by_role("button", name="done", exact=True).click()
        expect(task).to_have_class("done")
        expect(task.get_by_role("button", name="undo", exact=True)).to_be_visible()
        expect(count).to_have_text("4 tasks")

        with page.expect_response(url + "/tasks/4") as deleted:
            task.get_by_role("button", name="delete", exact=True).click()
        expect(task).to_have_count(0)
        expect(count).to_have_text("3 tasks")

        for response, method in (
            (added.value, "POST"),
            (toggled.value, "PATCH"),
            (deleted.value, "DELETE"),
        ):
            assert response.status == 200
            assert response.request.method == method
            assert response.request.headers["hx-request-type"] == "partial"

        assert page.evaluate("""
            window.originalShell.every(
                (element, i) => element === document.querySelectorAll('h1, #task-count, form, footer')[i]
            )
        """)
        ids = page.locator("[id]").evaluate_all("elements => elements.map(element => element.id)")
        assert len(ids) == len(set(ids))
        assert document_requests == [url + "/"]
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
        assert not errors
    finally:
        page.close()


def test_add_works_with_javascript_disabled(browser, example_browser_url) -> None:
    url = example_browser_url
    page = browser.new_page(java_script_enabled=False)
    try:
        page.goto(url)
        page.get_by_role("textbox", name="Task").fill("Post without JavaScript")
        with page.expect_response(url + "/tasks") as added:
            page.get_by_role("button", name="Add", exact=True).click()
        assert added.value.status == 303
        assert added.value.request.method == "POST"
        assert "hx-request" not in added.value.request.headers
        assert added.value.headers["location"] == "/"
        expect(page).to_have_url(url + "/")
        expect(
            page.get_by_role("listitem").filter(has_text="Post without JavaScript")
        ).to_be_visible()
        expect(page.locator("#task-count")).to_have_text("4 tasks")
    finally:
        page.close()
