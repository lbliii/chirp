"""Real browser proof for managed htmx contact editing and Undo."""

import re

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect
from pounce.testing import TestServer


def test_undo_preserves_another_rows_unsaved_edit(example_app, browser) -> None:
    with TestServer(example_app) as server:
        page = browser.new_page()
        loaded, unexpected = route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(server.url)
            assert page.evaluate("window.htmx?.version") == HTMX_GA
            first = page.locator("#contact-1")
            second = page.locator("#contact-2")
            first_name = first.locator('input[name="name"]')
            first_email = first.locator('input[name="email"]')
            second_name = second.locator('input[name="name"]')

            for row, contact_id in ((first, 1), (second, 2)):
                with page.expect_response(f"{server.url}/contacts/{contact_id}/edit") as edit:
                    row.get_by_role("button", name="edit", exact=True).click()
                assert edit.value.status == 200
                assert edit.value.request.headers["hx-request-type"] == "partial"
                expect(row.get_by_role("button", name="save", exact=True)).to_be_visible()

            second_name.fill("Bob's unsaved draft")
            second_name.press("Home")
            second_name.press("Shift+ArrowRight")
            second_name.press("Shift+ArrowRight")
            original_input = second_name.element_handle()

            def assert_draft_preserved() -> None:
                expect(second_name).to_have_value("Bob's unsaved draft")
                assert second_name.evaluate(
                    "(input, original) => input === original", original_input
                )
                assert second_name.evaluate(
                    "(input) => [input.selectionStart, input.selectionEnd]"
                ) == [
                    0,
                    2,
                ]

            assert_draft_preserved()
            first_name.fill("")
            first_email.fill("alice.updated@example.com")
            with page.expect_response(f"{server.url}/contacts/1") as invalid:
                first.get_by_role("button", name="save", exact=True).click()
            assert invalid.value.request.method == "PUT"
            assert invalid.value.status == 422
            expect(first.get_by_text(re.compile("required", re.IGNORECASE))).to_be_visible()
            expect(first_name).to_have_value("")
            expect(first_email).to_have_value("alice.updated@example.com")
            assert_draft_preserved()

            first_name.fill("Alice Updated")
            with page.expect_response(f"{server.url}/contacts/1") as save:
                first.get_by_role("button", name="save", exact=True).click()
            assert save.value.request.method == "PUT"
            assert save.value.status == 200
            expect(first).to_contain_text("Alice Updated")
            expect(first).to_contain_text("alice.updated@example.com")
            assert_draft_preserved()

            with page.expect_response(re.compile(r"/contacts/1/undo/\d+$")) as undo:
                first.get_by_role("button", name="undo", exact=True).click()
            assert undo.value.request.method == "POST"
            assert undo.value.status == 200
            expect(first).to_contain_text("Alice Johnson")
            expect(first).to_contain_text("alice@example.com")
            assert_draft_preserved()

            page.goto(server.url)
            expect(first).to_contain_text("Alice Johnson")
            expect(first).to_contain_text("alice@example.com")
            expect(second).to_contain_text("Bob Smith")
            assert any(url.endswith(f"@{HTMX_GA}/dist/htmx.min.js") for url in loaded)
            assert not unexpected
            assert not errors
        finally:
            page.close()


def test_restoring_an_edit_keeps_the_contacts_page(browser, example_browser_url: str) -> None:
    with browser.new_page() as page:
        route_browser_assets(page, example_browser_url, htmx_browser_assets(HTMX_GA))
        page.goto(example_browser_url)
        row = page.locator("#contact-1")
        edit_url = f"{example_browser_url}/contacts/1/edit"
        row.get_by_role("button", name="edit").click()
        expect(page).to_have_url(edit_url)
        row.get_by_role("button", name="cancel").click()
        expect(row.get_by_role("button", name="edit")).to_be_visible()

        page.go_back()
        expect(page).to_have_url(edit_url)
        expect(page.get_by_role("heading", name="Contacts")).to_be_visible()
        expect(page.locator("#contact-table #contact-1")).to_have_count(1)
        expect(row.get_by_role("textbox", name="Name")).to_have_value("Alice Johnson")
        expect(page.locator("#contact-2")).to_contain_text("Bob Smith")

        page.reload()
        expect(row.get_by_role("textbox", name="Name")).to_have_value("Alice Johnson")
        expect(page.locator("#contact-count")).to_have_text("3")


def test_add_search_and_delete_with_managed_htmx(example_app, browser) -> None:
    with TestServer(example_app) as server:
        page = browser.new_page()
        _, unexpected = route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(server.url)
            form = page.locator("#form-section")
            name = form.get_by_role("textbox", name="Name")
            email = form.get_by_role("textbox", name="Email")
            add = form.get_by_role("button", name="Add")
            count = page.locator("#contact-count")
            table = page.locator("#contact-table")

            email.fill("dave@example.com")
            with page.expect_response(f"{server.url}/contacts") as invalid:
                add.click()
            assert invalid.value.status == 422
            expect(form.get_by_text(re.compile("required", re.IGNORECASE))).to_be_visible()
            expect(email).to_have_value("dave@example.com")
            expect(count).to_have_text("3")

            name.fill("Dave Brown")
            with page.expect_response(f"{server.url}/contacts") as saved:
                add.click()
            assert saved.value.status == 200
            expect(table.get_by_role("row", name=re.compile("Dave Brown"))).to_be_visible()
            expect(count).to_have_text("4")
            expect(name).to_have_value("")
            expect(email).to_have_value("")
            expect(form.get_by_text(re.compile("required", re.IGNORECASE))).to_have_count(0)

            with page.expect_response(re.compile(r"/contacts/search\?q=alice$")) as search:
                page.get_by_role("searchbox", name="Search contacts").fill("alice")
            assert search.value.status == 200
            expect(table).to_contain_text("Alice Johnson")
            expect(table).not_to_contain_text("Dave Brown")
            expect(table).not_to_contain_text("Bob Smith")

            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response(f"{server.url}/contacts/1") as deleted:
                table.get_by_role("button", name="delete", exact=True).click()
            assert deleted.value.request.method == "DELETE"
            assert deleted.value.status == 200
            expect(table).not_to_contain_text("Alice Johnson")
            expect(count).to_have_text("3")
            expect(page.get_by_role("status")).to_have_text("Contact deleted.")
            assert not unexpected
            assert not errors
        finally:
            page.close()
