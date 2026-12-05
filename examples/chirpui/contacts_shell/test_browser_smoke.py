"""Exercise row-local Contacts Shell edits and native form submission."""

from urllib.parse import parse_qs, urlsplit

import pytest

from tests.helpers.htmx_browser import (
    HTMX_GA,
    chirpui_browser_assets,
    route_browser_assets,
)

pytest.importorskip("chirp_ui")
pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.issue(689)


def test_filtered_delete_preserves_the_other_contact_draft(browser, example_browser_url):
    url = example_browser_url
    contacts = f"{url}/contacts"
    filtered = f"{contacts}?group=Engineering"

    with browser.new_context() as context:
        page = context.new_page()
        assets = chirpui_browser_assets()
        loaded, unexpected = route_browser_assets(page, url, assets)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(contacts)

        page.get_by_role("link", name="Engineering (4)", exact=True).click()
        expect(page).to_have_url(filtered)
        expect(page.get_by_role("heading", name="Engineering Team")).to_be_visible()
        expect(page.get_by_role("link", name="All (12)", exact=True)).to_be_visible()
        alice = page.locator("#contact-1")
        bob = page.locator("#contact-2")
        alice.get_by_text("Edit", exact=True).click()
        draft = alice.get_by_role("textbox", name="Name for Alice Chen")
        draft.fill("Alice Browser Draft")
        draft.evaluate(
            """input => {
                input.setSelectionRange(6, 13);
                window.aliceDraft = input;
            }"""
        )

        denied = page.request.post(f"{contacts}/2", form={"_action": "delete"})
        assert denied.status == 403
        expect(bob.get_by_role("link", name="Bob Martinez")).to_be_visible()

        bob.get_by_role("button", name="Delete", exact=True).click()
        dialog = page.locator("#delete-contact-2")
        expect(dialog).to_be_visible()
        with page.expect_response(
            lambda response: response.url == f"{contacts}/2" and response.request.method == "POST"
        ) as deletion:
            dialog.get_by_role("button", name="Delete", exact=True).click()
        assert deletion.value.ok
        delete_request = deletion.value.request
        (form_token,) = parse_qs(delete_request.post_data or "")["_csrf_token"]
        assert delete_request.headers["x-csrf-token"] == form_token
        expect(bob).to_have_count(0)
        expect(draft).to_have_value("Alice Browser Draft")
        assert draft.evaluate("input => input.isConnected && input === window.aliceDraft")
        assert draft.evaluate("input => [input.selectionStart, input.selectionEnd]") == [6, 13]
        expect(page.get_by_role("link", name="All (11)", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="Engineering (3)", exact=True)).to_be_visible()
        expect(page).to_have_url(filtered)
        expect(page.get_by_role("heading", name="Engineering Team")).to_be_visible()
        expect(page.locator("#contacts-status")).to_have_text("Contact deleted.")

        with page.expect_response(
            lambda response: response.url == f"{contacts}/1" and response.request.method == "POST"
        ) as saved:
            alice.get_by_role("button", name="Save", exact=True).click()
        assert saved.value.ok
        expect(alice.get_by_role("link", name="Alice Browser Draft", exact=True)).to_be_visible()
        expect(page.locator("#contacts-status")).to_have_text("Contact saved.")
        expect(page).to_have_url(filtered)

        fresh = page.request.get(filtered)
        assert fresh.ok
        assert "Alice Browser Draft" in fresh.text()
        assert "Bob Martinez" not in fresh.text()
        assert page.request.get(f"{contacts}/2").status == 404
        assert page.evaluate("window.htmx.version") == HTMX_GA
        expect(page.locator('script[data-chirp="htmx"]')).to_have_count(1)
        expect(page.locator('script[data-chirp="alpine"]')).to_have_count(1)
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
        assert not errors


def _click_native_save(page, row):
    button = row.get_by_role("button", name="Save", exact=True)
    expect(button).to_be_visible()
    bounds = button.bounding_box()
    assert bounds is not None
    x = bounds["x"] + bounds["width"] / 2
    y = bounds["y"] + bounds["height"] / 2
    # Verify the real pointer target with the page's scripts disabled.
    assert button.evaluate(
        "(button, [x, y]) => button.contains(document.elementFromPoint(x, y))", [x, y]
    )
    page.mouse.click(x, y)


def test_native_edit_validation_and_resubmit(browser, example_browser_url):
    filtered = f"{example_browser_url}/contacts?group=Engineering"
    with browser.new_context(java_script_enabled=False) as context:
        page = context.new_page()
        route_browser_assets(page, example_browser_url, {})
        page.goto(filtered)
        alice = page.locator("#contact-1")
        with page.expect_navigation() as opened:
            alice.get_by_role("link", name="Edit", exact=True).click()
        assert opened.value is not None
        assert opened.value.url.startswith(f"{example_browser_url}/contacts/1/edit")
        assert parse_qs(urlsplit(opened.value.url).query)["group"] == ["Engineering"]

        name = alice.get_by_role("textbox", name="Name for Alice Chen")
        role = alice.get_by_role("textbox", name="Role for Alice Chen")
        # Whitespace passes the browser's presence check and reaches server validation.
        name.fill("   ")
        role.fill("Browser Test Engineer")
        with page.expect_response(
            lambda response: (
                response.request.is_navigation_request() and response.request.method == "POST"
            )
        ) as invalid:
            _click_native_save(page, alice)
        assert invalid.value.status == 422
        assert parse_qs(invalid.value.request.post_data or "")["_csrf_token"]
        expect(page.get_by_role("banner")).to_be_visible()
        expect(
            page.get_by_role("main").get_by_role("heading", name="Engineering Team")
        ).to_be_visible()
        expect(alice.get_by_text("This field is required", exact=True)).to_be_visible()
        expect(role).to_have_value("Browser Test Engineer")

        name.fill("Alice Native Save")
        with page.expect_response(
            lambda response: (
                response.request.is_navigation_request() and response.request.method == "POST"
            )
        ) as saved:
            _click_native_save(page, alice)
        assert saved.value.status == 303
        expect(page).to_have_url(filtered)
        expect(page.get_by_role("heading", name="Engineering Team")).to_be_visible()
        expect(alice.get_by_role("link", name="Alice Native Save", exact=True)).to_be_visible()
        expect(alice.get_by_text("Browser Test Engineer", exact=True)).to_be_visible()
