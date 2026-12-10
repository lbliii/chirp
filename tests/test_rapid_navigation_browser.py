"""Real-browser regression: rapid boosted navigation must settle on the newest click.

Under htmx 4 the default `hx-sync` strategy is "queue first" *per source element*. Links in a
boosted shell therefore never share a queue: when a slow navigation is followed by
a fast one, both run in parallel and whichever response lands last wins, so the page
can end on a route the user already left. Chirp's boosted shells declare
`hx-sync="#main:replace"` so the newest navigation aborts older ones.

The same rapid back-and-forth must also never accumulate Server-Sent-Event
connections: a page that holds one `sse_scope` may be left and re-entered many times
without leaving more than one stream open, otherwise the browser's per-host
connection cap (6 on HTTP/1.1) is exhausted and later navigations stall.
"""

import asyncio
import re
import threading
import time
from pathlib import Path

import pytest
from pounce.testing import TestServer

from chirp import App, AppConfig, EventStream, SSEEvent, Template
from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

sync_api = pytest.importorskip("playwright.sync_api")

SLOW_SECONDS = 0.6
NAV_CYCLES = 8  # comfortably above the 6-connection browser cap

_LAYOUT = '{% extends "chirp/layouts/boost.html" %}'
_NAV = (
    '<nav id="links">'
    '<a id="go-home" href="/">home</a> <a id="go-fast" href="/fast">fast</a> '
    '<a id="go-slow" href="/slow">slow</a> <a id="go-live" href="/live">live</a>'
    "</nav>"
)
_TEMPLATES = {
    "page.html": _LAYOUT
    + "{% block content %}"
    + _NAV
    + '<p id="where">PAGE:{{ name }}</p>{% end %}',
    "live.html": (
        _LAYOUT
        + '{% from "chirp/sse.html" import sse_scope %}'
        + "{% block content %}"
        + _NAV
        + '<p id="where">PAGE:live</p>'
        + '{{ sse_scope("/events", swap="message", swap_style="beforeend") }}{% end %}'
    ),
}


# Hand-written connect elements, with no layout so nothing else is inherited.
_FANOUT_UNSAFE = (
    "<!doctype html><html><body><p id=where>PAGE:fanout</p>"
    '<div id="source" hx-sse:connect="/events" hx-target="#sink" hx-swap="beforeend"'
    ' hx-disinherit="hx-sse:connect"><div id="sink"></div></div></body></html>'
)
_FANOUT_SAFE = (
    "<!doctype html><html><body><p id=where>PAGE:fanout</p>"
    '<div id="source" hx-sse:connect="/events" hx-target="#sink" hx-swap="beforeend"></div>'
    '<div id="sink"></div></body></html>'
)
_TEMPLATES["fanout_unsafe.html"] = _FANOUT_UNSAFE
_TEMPLATES["fanout_safe.html"] = _FANOUT_SAFE


class _Counters:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.opened = 0
        self.closed = 0
        self.peak = 0

    def open(self) -> None:
        with self.lock:
            self.opened += 1
            self.peak = max(self.peak, self.opened - self.closed)

    def close(self) -> None:
        with self.lock:
            self.closed += 1

    @property
    def live(self) -> int:
        with self.lock:
            return self.opened - self.closed


def _build_app(template_dir: Path, counters: _Counters) -> App:
    template_dir.mkdir(parents=True, exist_ok=True)
    for name, body in _TEMPLATES.items():
        (template_dir / name).write_text(body, encoding="utf-8")
    app = App(AppConfig(template_dir=template_dir, htmx=True, worker_mode="async"))

    @app.route("/")
    def home():
        return Template("page.html", name="home")

    @app.route("/fast")
    def fast():
        return Template("page.html", name="fast")

    @app.route("/slow")
    async def slow():
        await asyncio.sleep(SLOW_SECONDS)
        return Template("page.html", name="slow")

    @app.route("/live")
    def live():
        return Template("live.html")

    @app.route("/fanout-unsafe")
    def fanout_unsafe():
        return Template("fanout_unsafe.html")

    @app.route("/fanout-safe")
    def fanout_safe():
        return Template("fanout_safe.html")

    @app.route("/events", referenced=True)
    def events():
        async def generate():
            counters.open()
            try:
                while True:
                    yield SSEEvent(data="<i>tick</i>")
                    await asyncio.sleep(0.2)
            finally:
                counters.close()

        return EventStream(generate())

    return app


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(headless=True)
        except sync_api.Error as exc:
            pytest.skip(f"Chromium not installed for Playwright: {exc}")
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.fixture
def site(tmp_path: Path):
    counters = _Counters()
    app = _build_app(tmp_path / "templates", counters)
    with TestServer(app) as server:
        yield server, counters


def _open(browser, server):
    page = browser.new_page()
    route_browser_assets(page, server.url, htmx_browser_assets(HTMX_GA))
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(server.url)
    page.wait_for_function("window.htmx && window.htmx.version")
    return page, errors


def test_newest_navigation_wins_over_a_slower_older_one(browser, site) -> None:
    server, _ = site
    page, errors = _open(browser, server)
    try:
        for cycle in range(NAV_CYCLES):
            # Slow link first, fast link right behind it, from the same page.
            page.locator("#go-slow").click()
            page.wait_for_timeout(100)
            page.locator("#go-fast").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:fast")
            # Let the slow response (if it was not cancelled) arrive late.
            page.wait_for_timeout(int(SLOW_SECONDS * 1000) + 300)
            assert page.locator("#where").text_content() == "PAGE:fast", f"cycle {cycle}"
            assert page.url.endswith("/fast"), f"cycle {cycle}: {page.url}"
            page.locator("#go-home").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:home")
        assert not errors
    finally:
        page.close()


def test_rapid_fire_clicks_settle_on_the_last_click_and_stay_responsive(browser, site) -> None:
    server, _ = site
    page, errors = _open(browser, server)
    try:
        order = ("go-slow", "go-fast", "go-slow", "go-fast", "go-slow", "go-fast")
        for _ in range(NAV_CYCLES):
            for link_id in order:
                page.locator(f"#{link_id}").click()
                page.wait_for_timeout(30)
            # The final click was /fast; the slow responses still in flight are stale.
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:fast", timeout=5_000)
            page.wait_for_timeout(int(SLOW_SECONDS * 1000) + 300)
            assert page.locator("#where").text_content() == "PAGE:fast"
            assert page.url.endswith("/fast")
            page.locator("#go-home").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:home", timeout=5_000)
        assert not errors
    finally:
        page.close()


def test_sse_page_revisits_never_accumulate_connections(browser, site) -> None:
    server, counters = site
    page, errors = _open(browser, server)
    try:
        for cycle in range(NAV_CYCLES + 2):
            page.locator("#go-live").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:live")
            page.wait_for_timeout(150)
            page.locator("#go-fast").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:fast")
            page.locator("#go-home").click()
            sync_api.expect(page.locator("#where")).to_have_text("PAGE:home")
            assert counters.peak <= 2, f"cycle {cycle}: {counters.peak} concurrent streams"
        # Nothing is left holding the connection pool: the app still navigates.
        page.locator("#go-live").click()
        sync_api.expect(page.locator("#where")).to_have_text("PAGE:live")
        deadline = time.monotonic() + 3
        while counters.live != 1 and time.monotonic() < deadline:
            page.wait_for_timeout(50)
        assert counters.live == 1
        assert re.search(r"/live$", page.url)
        assert not errors
    finally:
        page.close()


def test_connect_element_swapping_beneath_itself_fans_out_streams(browser, site) -> None:
    """The hazard behind `check_sse_connect_fanout`, measured in a real browser.

    `hx-disinherit` on the source does not help: under htmx-2-compat every swapped
    child inherits `hx-sse:connect` and opens its own stream.
    """
    from chirp.contracts.rules_sse import check_sse_connect_fanout

    assert check_sse_connect_fanout({"unsafe.html": _FANOUT_UNSAFE})

    server, counters = site
    page, _ = _open(browser, server)
    try:
        page.goto(f"{server.url}/fanout-unsafe", wait_until="commit")
        deadline = time.monotonic() + 5
        while counters.peak < 3 and time.monotonic() < deadline:
            page.wait_for_timeout(100)
        assert counters.peak >= 3, "expected inherited connects to multiply the stream"
    finally:
        page.close()


def test_connect_element_with_a_sibling_sink_keeps_a_single_stream(browser, site) -> None:
    from chirp.contracts.rules_sse import check_sse_connect_fanout

    assert not check_sse_connect_fanout({"safe.html": _FANOUT_SAFE})

    server, counters = site
    page, _ = _open(browser, server)
    try:
        page.goto(f"{server.url}/fanout-safe")
        page.wait_for_timeout(1500)
        assert page.locator("#sink i").count() >= 2, "messages should reach the sibling sink"
        assert counters.peak == 1
        assert counters.live == 1
    finally:
        page.close()
