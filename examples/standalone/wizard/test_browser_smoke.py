"""Exercise the wizard with managed htmx and with JavaScript disabled."""

import pytest

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


@pytest.mark.parametrize("javascript", [True, False], ids=["boosted", "native"])
def test_checkout_wizard(browser, example_browser_url, javascript) -> None:
    url = example_browser_url
    page = browser.new_page(java_script_enabled=javascript)
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, url, assets)
    errors: list[str] = []
    document_requests: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def record_document_request(request) -> None:
        if request.resource_type == "document":
            document_requests.append(request.url)

    page.on("request", record_document_request)

    def expect_step(number, heading, active) -> None:
        expect(page).to_have_url(f"{url}/step/{number}")
        expect(page.get_by_role("heading", name=heading)).to_be_visible()
        expect(page.locator("[aria-current=step]")).to_have_text(active)
        expect(page.locator("#wizard-step")).to_have_count(1)
        expect(page).to_have_title("Checkout")

    def submit(button, path, status, location=None) -> None:
        with page.expect_response(
            lambda response: response.url == url + path and response.request.method == "POST"
        ) as submitted:
            page.get_by_role("button", name=button).click()
        response = submitted.value
        assert response.status == status
        if location is not None:
            assert response.headers["location"] == location
        if javascript:
            assert response.request.headers["hx-boosted"] == "true"
            assert response.request.headers["hx-request-type"] == "partial"
        else:
            assert "hx-request" not in response.request.headers

    try:
        page.goto(url + "/step/1")
        if javascript:
            assert page.evaluate("htmx.version") == HTMX_GA

        page.get_by_label("First name").fill("Jane")
        page.get_by_label("Last name").fill("Doe")
        page.get_by_label("Email").fill("invalid")
        submit("Continue to shipping", "/step/1", 422)
        expect_step(1, "Personal Information", "1. Personal Info")
        expect(page.get_by_text("Must be a valid email address")).to_be_visible()
        expect(page.get_by_label("First name")).to_have_value("Jane")
        expect(page.get_by_label("Email")).to_have_value("invalid")

        page.get_by_label("Email").fill("jane@example.com")
        submit("Continue to shipping", "/step/1", 303, "/step/2")
        expect_step(2, "Shipping Address", "2. Shipping")
        page.get_by_role("link", name="Back").click()
        expect_step(1, "Personal Information", "1. Personal Info")
        expect(page.get_by_label("Email")).to_have_value("jane@example.com")
        submit("Continue to shipping", "/step/1", 303, "/step/2")
        expect_step(2, "Shipping Address", "2. Shipping")

        page.get_by_label("Street address").fill("123 Main St")
        page.get_by_label("City").fill("San Francisco")
        page.get_by_label("State", exact=True).fill("CA")
        page.get_by_label("Zip code").fill("bad")
        submit("Review order", "/step/2", 422)
        expect_step(2, "Shipping Address", "2. Shipping")
        expect(page.get_by_text("Must be a valid US zip code", exact=False)).to_be_visible()
        expect(page.get_by_label("Street address")).to_have_value("123 Main St")
        expect(page.get_by_label("Zip code")).to_have_value("bad")

        page.get_by_label("Zip code").fill("94102")
        submit("Review order", "/step/2", 303, "/step/3")
        expect_step(3, "Review Your Order", "3. Review")
        expect(page.get_by_text("Jane Doe", exact=True)).to_be_visible()
        expect(page.get_by_text("123 Main St", exact=True)).to_be_visible()
        page.get_by_role("link", name="Back").click()
        expect_step(2, "Shipping Address", "2. Shipping")
        expect(page.get_by_label("Zip code")).to_have_value("94102")
        submit("Review order", "/step/2", 303, "/step/3")
        expect_step(3, "Review Your Order", "3. Review")

        submit("Confirm order", "/confirm", 200)
        expect(page).to_have_url(url + "/confirm")
        expect(page).to_have_title("Checkout")
        expect(page.get_by_role("heading", name="Order Confirmed!")).to_be_visible()
        expect(page.get_by_text("Confirmation sent to jane@example.com.")).to_be_visible()
        expect(page.locator("#wizard-step")).to_have_count(1)
        expect(page.locator("#step-loader")).to_have_count(1)
        page.get_by_role("link", name="Start a new order").click()
        expect_step(1, "Personal Information", "1. Personal Info")
        expect(page.get_by_label("First name")).to_have_value("")

        if javascript:
            assert document_requests == [url + "/step/1"]
            assert sorted(loaded) == sorted(assets)
        assert not unexpected
        assert not errors

        if javascript:
            for former_path in ("/confirm", "/step/3"):
                with page.expect_response(url + former_path) as restored:
                    page.go_back()
                response = restored.value
                assert response.request.headers["hx-history-restore-request"] == "true"
                assert response.headers["hx-replace-url"] == "/step/1"
                expect_step(1, "Personal Information", "1. Personal Info")
                expect(page.get_by_label("First name")).to_have_value("")
            page.go_forward()
            expect_step(1, "Personal Information", "1. Personal Info")
            page.reload()
            expect_step(1, "Personal Information", "1. Personal Info")

        page.goto(url + "/confirm")
        expect_step(1, "Personal Information", "1. Personal Info")
        page.goto(url + "/step/3")
        expect_step(1, "Personal Information", "1. Personal Info")
    finally:
        page.close()


def test_restoring_review_with_only_personal_info_goes_to_shipping(
    browser, example_browser_url
) -> None:
    url = example_browser_url
    page = browser.new_page()
    route_browser_assets(page, url, htmx_browser_assets(HTMX_GA))

    def enter_personal_info(first_name) -> None:
        page.get_by_label("First name").fill(first_name)
        page.get_by_label("Last name").fill("Doe")
        page.get_by_label("Email").fill("jane@example.com")
        page.get_by_role("button", name="Continue to shipping").click()
        expect(page).to_have_url(url + "/step/2")

    try:
        page.goto(url + "/step/1")
        enter_personal_info("Jane")
        page.get_by_label("Street address").fill("123 Main St")
        page.get_by_label("City").fill("San Francisco")
        page.get_by_label("State", exact=True).fill("CA")
        page.get_by_label("Zip code").fill("94102")
        page.get_by_role("button", name="Review order").click()
        expect(page).to_have_url(url + "/step/3")
        page.get_by_role("button", name="Confirm order").click()
        expect(page).to_have_url(url + "/confirm")
        page.get_by_role("link", name="Start a new order").click()
        expect(page).to_have_url(url + "/step/1")
        enter_personal_info("Alex")

        # Revisit the first order's review while the new order has only personal info.
        with page.expect_response(url + "/step/3") as restored:
            page.evaluate("history.go(-3)")
        response = restored.value
        assert response.request.headers["hx-history-restore-request"] == "true"
        assert response.headers["hx-replace-url"] == "/step/2"
        expect(page).to_have_url(url + "/step/2")
        expect(page.get_by_role("heading", name="Shipping Address")).to_be_visible()
        expect(page.get_by_label("Street address")).to_have_value("")
        expect(page.locator("[aria-current=step]")).to_have_text("2. Shipping")
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_label("First name")).to_have_value("Alex")
    finally:
        page.close()
