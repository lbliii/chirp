"""Exercise a mounted island with Chirp's packaged Alpine builds, without a CDN."""

import pytest
from pounce.testing import TestServer

from chirp import App, AppConfig
from chirp.ext.alpine_islands import AlpineIslands, IslandSpec

playwright = pytest.importorskip("playwright.sync_api")


@pytest.mark.parametrize("csp", [False, True])
def test_islands_register_before_alpine_scans_the_page(csp: bool) -> None:
    app = App(AppConfig(alpine=True, alpine_csp=csp, managed_assets="bundle"))
    counter = IslandSpec(
        "counter",
        {
            "fields": {"n": ["int", 0, 3]},
            "init": {"n": 0},
            "handlers": {"h0": {"do": "increment", "field": "n"}},
            "keep": "tab",
        },
    )
    app.mount("/", AlpineIslands([counter]))

    @app.route("/")
    def index() -> str:
        return """<!doctype html><html><body><div x-data="plume_counter">
            <button x-on:click="h0">Add</button><output x-text="n">0</output>
        </div></body></html>"""

    with (
        TestServer(app) as server,
        playwright.sync_playwright() as runtime,
        runtime.chromium.launch() as browser,
    ):
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(server.url + "/")
        page.get_by_role("button").click()
        assert not errors
        playwright.expect(page.locator("output")).to_have_text("1")
        page.reload()
        playwright.expect(page.locator("output")).to_have_text("1")
        assert not errors
