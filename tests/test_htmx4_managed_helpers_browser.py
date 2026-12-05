"""Run the packaged shell handoff and invocation log against managed htmx 4."""

from __future__ import annotations

import asyncio
import threading

import pytest
from kida import DictLoader
from pounce.testing import TestServer

from chirp import (
    AnnouncementHandoff,
    App,
    AppConfig,
    FocusHandoff,
    Fragment,
    HypermediaHandoff,
    Response,
    ShellAction,
    Template,
    apply_handoff,
)
from chirp.skill import mount_console, mount_skills
from chirp.skill.smoke import FIXTURE_SKILL_NAME, make_fixture_skill
from chirp.tools import DEFAULT_INVOCATION_LOG_TEMPLATE, ToolCallEvent
from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect, sync_playwright

_PAGE = """<!DOCTYPE html><html><head><title>Helpers</title>
{% from "chirp/handoff.html" import live_region, handoff_runtime_script %}
{% from "chirp/macros/shell_actions.html" import shell_action %}
{{ handoff_runtime_script() }}
</head><body>
{{ live_region() }}
<main id="main" tabindex="-1">
  <div hx-target="#main" hx-swap="outerHTML" hx-select="#irrelevant">
    {{ shell_action(action) }}
  </div>
  <div id="result">
    <button hx-get="/fallback" hx-target="#result" hx-select="#selected"
            hx-swap="outerHTML swap:150ms">Fallback</button>
  </div>
  <button hx-get="/generated" hx-target="#generated-anchor">Open generated log</button>
  <div id="generated-anchor"></div>
</main>
</body></html>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(headless=True)
        except PlaywrightError as exc:
            pytest.skip(f"Chromium not installed for Playwright: {exc}")
        try:
            yield chromium
        finally:
            chromium.close()


def _app(release: threading.Event) -> App:
    app = App(
        AppConfig(
            htmx=True,
            sse_heartbeat_interval=1.0,
            extra_loaders=(DictLoader({"page.html": _PAGE}),),
        )
    )

    @app.route("/")
    def index():
        return Template(
            "page.html",
            action=ShellAction(
                id="save",
                label="Save",
                kind="form",
                form_action="/save",
                hx_post="/save",
                hx_target="#result",
                hx_swap="innerHTML swap:150ms",
                hx_disinherit="hx-select hx-target hx-swap",
            ),
        )

    @app.route("/save", methods=["POST"])
    async def save():
        assert await asyncio.to_thread(release.wait, 10)
        return apply_handoff(
            Response(
                '<h2 id="saved" tabindex="-1">Saved</h2>'
                '<button hx-get="/fallback" hx-target="#result" hx-select="#selected" '
                'hx-swap="outerHTML swap:150ms">Fallback</button>'
            ),
            HypermediaHandoff(
                focus=FocusHandoff(target="#saved"),
                announcement=AnnouncementHandoff(message="Changes saved."),
            ),
        )

    @app.route("/fallback")
    def fallback():
        return apply_handoff(
            Response('<div id="selected">No heading</div><p id="irrelevant">Ignore</p>'),
            HypermediaHandoff(focus=FocusHandoff(target="#missing")),
        )

    registry = mount_skills(app, (make_fixture_skill(),))
    mount_console(app, registry)

    @app.route("/generated")
    def generated():
        return Fragment(DEFAULT_INVOCATION_LOG_TEMPLATE, "invocation_log")

    @app.route("/emit/{name}", methods=["POST"])
    async def emit(name: str):
        await app.tool_events.emit(
            ToolCallEvent(name, {}, None, 1.0, call_id=name),
        )
        return Response(status=204)

    return app


@pytest.mark.issue(859)
def test_shell_form_disables_submit_and_focuses_result_after_delayed_swap(browser) -> None:
    release = threading.Event()
    with TestServer(_app(release), compression=False) as server:
        page = browser.new_page()
        try:
            _, unexpected = route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
            response = page.goto(server.url)
            assert response is not None
            assert response.ok
            button = page.get_by_role("button", name="Save")
            button.click()
            expect(button).to_be_disabled()
            release.set()
            expect(button).to_be_enabled()
            expect(page.locator("#saved")).to_be_focused()
            expect(page.locator("#chirp-announcements")).to_have_text("Changes saved.")
            expect(page.locator("template[data-chirp-focus-target]")).to_have_count(0)

            page.get_by_role("button", name="Fallback").click()
            expect(page.locator("#selected")).to_have_text("No heading")
            expect(page.locator("#irrelevant")).to_have_count(0)
            expect(page.locator("#main")).to_be_focused()
            expect(page.locator("template[data-chirp-focus-target]")).to_have_count(0)
            assert not unexpected
        finally:
            release.set()
            page.close()


@pytest.mark.issue(983)
@pytest.mark.parametrize("console", [True, False], ids=["skill-console", "generated-log"])
def test_native_invocation_log_prepends_rows_in_a_separate_sink(browser, console: bool) -> None:
    with TestServer(_app(threading.Event()), compression=False) as server:
        page = browser.new_page()
        try:
            _, unexpected = route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
            page.add_init_script(
                "document.addEventListener('htmx:sse:after:connection', "
                "() => { window.__invocationStreamConnected = true; });"
            )
            start = f"/console/{FIXTURE_SKILL_NAME}" if console else "/"
            response = page.goto(server.url + start)
            assert response is not None
            assert response.ok
            if not console:
                page.get_by_role("button", name="Open generated log").click()

            page.wait_for_function("window.__invocationStreamConnected === true", timeout=8_000)
            assert page.request.post(server.url + "/emit/first").ok
            rows = page.locator("#chirp-invocation-log-rows .tool-name")
            expect(rows).to_have_text(["first"])
            assert page.request.post(server.url + "/emit/second").ok
            expect(rows).to_have_text(["second", "first"])
            expect(page.locator("#chirp-invocation-log [hx-sse\\:connect]")).to_have_count(1)
            assert not unexpected
        finally:
            page.close()
