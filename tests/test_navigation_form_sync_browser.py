import asyncio
from pathlib import Path

import pytest
from pounce.testing import TestServer

from chirp import App, AppConfig, Template
from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

sync_api = pytest.importorskip("playwright.sync_api")

_LAYOUT = '{% extends "chirp/layouts/boost.html" %}'
_NAV = '<nav><a id="go-fast" href="/fast">fast</a> <a id="go-slow" href="/slow">slow</a></nav>'
_FORM = (
    '<form id="save-form" hx-post="/save" hx-target="#saved" hx-swap="innerHTML">'
    '<button id="save" type="submit">save</button></form><div id="saved"></div>'
)


def _build(tmp: Path, form_attrs: str = ""):
    tmp.mkdir(parents=True, exist_ok=True)
    form = _FORM.replace('<form id="save-form"', '<form id="save-form" ' + form_attrs)
    (tmp / "p.html").write_text(
        _LAYOUT
        + "{% block content %}"
        + _NAV
        + '<p id="where">PAGE:{{ name }}</p>'
        + form
        + "{% end %}"
    )
    app = App(AppConfig(template_dir=tmp, htmx=True, worker_mode="async"))
    state = {"started": 0, "committed": 0, "cancelled": 0}

    @app.route("/")
    def home():
        return Template("p.html", name="home")

    @app.route("/fast")
    def fast():
        return Template("p.html", name="fast")

    @app.route("/slow")
    async def slow():
        await asyncio.sleep(1.2)
        return Template("p.html", name="slow")

    @app.route("/save", methods=["POST"])
    async def save():
        state["started"] += 1
        try:
            await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            state["cancelled"] += 1
            raise
        state["committed"] += 1
        return "<b>SAVED</b>"

    return app, state


@pytest.fixture(scope="module", params=["chromium", "webkit"])
def engine_browser(request):
    with sync_api.sync_playwright() as playwright:
        try:
            browser = getattr(playwright, request.param).launch(headless=True)
        except sync_api.Error as exc:
            pytest.skip(f"{request.param} not installed for Playwright: {exc}")
        try:
            yield request.param, browser
        finally:
            browser.close()


def _open(browser, server):
    page = browser.new_page()
    route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server.url)
    page.wait_for_function("window.htmx && window.htmx.version")
    return page, errors


def test_navigation_click_does_not_cancel_an_in_flight_form_post(engine_browser, tmp_path) -> None:
    """A POST inside a boosted outlet must not share the navigation replace queue."""
    _, browser = engine_browser
    app, state = _build(tmp_path)
    with TestServer(app) as server:
        page, _errors = _open(browser, server)
        try:
            page.locator("#save").click()
            page.wait_for_timeout(200)
            page.locator("#go-fast").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:fast")
            page.wait_for_timeout(1800)
            assert state == {"started": 1, "committed": 1, "cancelled": 0}
            assert not _errors
        finally:
            page.close()


def test_explicit_form_sync_is_respected(engine_browser, tmp_path) -> None:
    _, browser = engine_browser
    app, state = _build(tmp_path, 'hx-sync="this:drop"')
    with TestServer(app) as server:
        page, _errors = _open(browser, server)
        try:
            page.locator("#save").click()
            page.wait_for_timeout(200)
            page.locator("#go-fast").click()
            page.wait_for_timeout(1800)
            assert state["committed"] == 1
            assert state["cancelled"] == 0
            assert page.locator("#save-form").get_attribute("hx-sync") == "this:drop"
        finally:
            page.close()


def test_slow_then_fast_navigation_settles_on_fast_in_each_engine(engine_browser, tmp_path) -> None:
    engine, browser = engine_browser
    app, _ = _build(tmp_path)
    with TestServer(app) as server:
        page, _errors = _open(browser, server)
        try:
            for _ in range(4):
                page.locator("#go-slow").click()
                page.wait_for_timeout(100)
                page.locator("#go-fast").click()
                page.wait_for_timeout(2000)
                assert page.locator("#where").text_content() == "PAGE:fast", engine
                page.goto(server.url)
                page.wait_for_function("window.htmx && window.htmx.version")
                sync_api.expect(page.locator("#where")).to_have_text("PAGE:home")
            assert not _errors
        finally:
            page.close()
