"""Verify optimistic confirmation and rollback with the actual managed browser bundles."""

from dataclasses import replace

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import (
    HTMX_GA,
    HTMX_OLD_SSE_URL,
    HTMX_ROLLBACK,
    htmx_browser_assets,
    route_browser_assets,
)

pytest.importorskip("playwright")
from playwright.sync_api import expect

pytestmark = pytest.mark.issue(153)


@pytest.mark.parametrize("version", [HTMX_GA, HTMX_ROLLBACK])
def test_optimistic_confirm_and_revert(example_app, browser, version) -> None:
    if version == HTMX_ROLLBACK:
        example_app.bind_config(replace(example_app.config, htmx_version=version))
    with TestServer(example_app, compression=False) as server, browser.new_page() as page:
        assets = htmx_browser_assets(version)
        # The rollback example injects only htmx core.
        assets.pop(HTMX_OLD_SSE_URL, None)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        page_errors = []
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.add_init_script("""window.actions = [];
            document.addEventListener('chirp:island:action', event => {
                window.actions.push(event.detail.action + ':' + event.detail.status);
            });""")

        page.goto(server.url)
        assert page.evaluate("window.htmx.version") == version
        like = page.locator("#like-btn")
        expect(like.locator(".like-count")).to_have_text("42")
        like.click()
        expect(like.locator(".like-count")).to_have_text("43")
        page.wait_for_function("window.actions.length >= 2")
        assert page.evaluate("window.actions") == ["apply:optimistic", "confirm:confirmed"]
        expect(like).to_have_attribute("aria-pressed", "true")

        page.evaluate("window.actions = []")
        save = page.locator("#save-btn")
        save.click()
        page.wait_for_function("window.actions.length >= 2")
        assert page.evaluate("window.actions") == ["apply:optimistic", "revert:reverted"]
        expect(save).to_have_text("Save (server will fail)")
        expect(save).to_be_enabled()
        assert "is-optimistic-error" in save.get_attribute("class").split()
        assert set(loaded) == set(assets)
        assert not unexpected
        assert not page_errors
