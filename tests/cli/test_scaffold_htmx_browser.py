"""Generated app journeys with the actual managed htmx browser bundle."""

import hashlib
import re
import runpy
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from pounce.testing import TestServer

from chirp.ai.events import DoneEvent, TokenEvent
from tests.cli.conftest import scaffold
from tests.helpers.htmx_browser import (
    HTMX_GA,
    HTMX_ROLLBACK,
    htmx_browser_assets,
    route_browser_assets,
)

pytest.importorskip("playwright")

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect, sync_playwright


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


@contextmanager
def _generated_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    version: str = HTMX_GA,
) -> Iterator[dict]:
    project = scaffold(tmp_path, monkeypatch, mode=profile)
    app_path = project / "app.py"
    if version == HTMX_ROLLBACK:
        original = app_path.read_text()
        changed = original.replace("htmx=True,", f'htmx=True, htmx_version="{version}",', 1)
        assert changed != original
        app_path.write_text(changed)

    monkeypatch.chdir(project)
    monkeypatch.syspath_prepend(str(project))
    monkeypatch.setenv("CHIRP_ENV", "development")
    monkeypatch.setenv("CHIRP_DEBUG", "0")
    monkeypatch.setenv("CHIRP_SECRET_KEY", "scaffold-test-secret-at-least-32-characters")
    monkeypatch.setenv("STREAM_DELAY", "0.02")

    for name in ("project_paths", "models", "theme"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        # Use module globals so the AI test can replace the provider only.
        namespace = runpy.run_path(str(app_path))
        yield namespace
    finally:
        for name in ("project_paths", "models", "theme"):
            sys.modules.pop(name, None)


def test_generated_default_navigation_keeps_one_page_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser
) -> None:
    assets = htmx_browser_assets(HTMX_GA)
    with (
        _generated_app(tmp_path, monkeypatch, "v2") as app,
        TestServer(app["app"], compression=False) as server,
    ):
        page = browser.new_page()
        try:
            loaded, unexpected = route_browser_assets(page, server.url, assets)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            response = page.goto(server.url)
            assert response is not None
            assert response.ok
            page.evaluate("window.__scaffoldPageMarker = true")
            with page.expect_request(server.url + "/login") as navigation:
                page.get_by_role("link", name="Login").click()
            expect(page.get_by_role("heading", name="Login")).to_be_visible()
            assert navigation.value.headers["hx-request-type"] == "full"
            assert navigation.value.headers["hx-target"] == "div#page-root"
            expect(page.locator("#page-root")).to_have_count(1)
            assert page.evaluate("window.__scaffoldPageMarker")
            page.get_by_role("link", name="Home").click()
            expect(page.get_by_role("heading", name="Welcome")).to_be_visible()
            expect(page.locator("#page-root")).to_have_count(1)
            assert page.evaluate("window.__scaffoldPageMarker")

            page.get_by_role("link", name="Login").click()
            page.get_by_label("Username").fill("admin")
            page.get_by_label("Password").fill("password")
            page.get_by_role("button", name="Sign in").click()
            expect(page).to_have_url(server.url + "/dashboard")
            expect(page.get_by_role("link", name="Dashboard")).to_be_visible()
            assert not errors
            assert not unexpected
            assert set(loaded) == set(assets)
        finally:
            page.close()


def test_generated_chirpui_clock_and_csrf_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser
) -> None:
    pytest.importorskip("chirp_ui")
    assets = htmx_browser_assets(HTMX_GA)
    alpine_dir = Path(__file__).parent / "browser_assets/alpine-3.15.8"
    alpine_digests = {
        (
            "alpinejs",
            "cdn.min.js",
        ): "899842782a7fd16fcc2d7a7c877ff9ec159394044c87b158b2ef132786606932",
        (
            "@alpinejs/mask",
            "mask.min.js",
        ): "abc24912432a6b23deea5b6facab7d42cebee9addef12940c52beafa97186cc8",
        (
            "@alpinejs/intersect",
            "intersect.min.js",
        ): "b1abfbdea4404f7101de26ef6e2e65f4efae73be7b3302141eecf27def68560e",
        (
            "@alpinejs/focus",
            "focus.min.js",
        ): "688e5cd6daf9f0e496a3cc57a11496f6ba47937818289d7ec4f8ead5102ea9a9",
    }
    for (package, filename), digest in alpine_digests.items():
        content = (alpine_dir / filename).read_bytes()
        assert hashlib.sha256(content).hexdigest() == digest
        assets[f"https://cdn.jsdelivr.net/npm/{package}@3.15.8/dist/cdn.min.js"] = content
    with (
        _generated_app(tmp_path, monkeypatch, "v2_chirpui") as app,
        TestServer(app["app"], compression=False) as server,
    ):
        page = browser.new_page()
        try:
            loaded, unexpected = route_browser_assets(page, server.url, assets)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(server.url)
            page.get_by_role("link", name="Login").click()
            page.get_by_label("Username").fill("admin")
            page.get_by_label("Password").fill("password")
            with page.expect_response(server.url + "/time") as connection:
                page.get_by_role("button", name="Sign in").click()
            expect(page).to_have_url(server.url + "/dashboard")
            assert connection.value.headers["content-type"].startswith("text/event-stream")
            assert connection.value.request.headers["hx-request-type"] == "partial"
            clock = page.locator("#time_block")
            expect(clock).to_have_text(re.compile(r"^\d{4}-\d{2}-\d{2}T"))
            first_tick = clock.inner_text()
            expect(clock).not_to_have_text(first_tick)

            with page.expect_response(server.url + "/dashboard/refresh") as refreshed:
                page.get_by_role("button", name="Refresh").click()
            assert refreshed.value.ok
            assert "_csrf_token=" in (refreshed.value.request.post_data or "")
            expect(page.locator("#refresh-counter")).to_have_text("Count: 1")
            expect(page.locator("#refresh-stamp")).to_contain_text("Refreshed at")
            assert set(loaded) == set(assets)
            assert not unexpected
            assert not errors
        finally:
            page.close()


def test_generated_shell_navigation_preserves_the_topbar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser
) -> None:
    assets = htmx_browser_assets(HTMX_GA)
    with (
        _generated_app(tmp_path, monkeypatch, "shell") as app,
        TestServer(app["app"], compression=False) as server,
    ):
        page = browser.new_page()
        try:
            loaded, unexpected = route_browser_assets(page, server.url, assets)
            response = page.goto(server.url)
            assert response is not None
            assert response.ok
            topbar = page.locator("header.app-nav")
            topbar.evaluate("element => element.dataset.testMarker = 'persistent'")
            nav = page.get_by_role("navigation", name="Main")
            nav.get_by_role("link", name="Items").click()
            expect(page).to_have_url(server.url + "/items")
            expect(
                page.locator("#items-content").get_by_role("heading", name="Items")
            ).to_be_visible()
            expect(topbar).to_have_attribute("data-test-marker", "persistent")
            nav.get_by_role("link", name="Home").click()
            expect(page).to_have_url(server.url + "/")
            expect(page.get_by_role("heading", name="Welcome")).to_be_visible()
            expect(topbar).to_have_attribute("data-test-marker", "persistent")
            assert set(loaded) == set(assets)
            assert not unexpected
        finally:
            page.close()


def test_generated_stream_renders_native_sse_and_plain_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser
) -> None:
    assets = htmx_browser_assets(HTMX_GA)
    with (
        _generated_app(tmp_path, monkeypatch, "stream") as app,
        TestServer(app["app"], compression=False) as server,
    ):
        page = browser.new_page()
        try:
            loaded, unexpected = route_browser_assets(page, server.url, assets)
            response = page.goto(server.url)
            assert response is not None
            assert response.ok
            page.evaluate(
                """document.addEventListener('htmx:sse:close', event => {
                    document.documentElement.dataset.testStreamCloseReason = event.detail.reason;
                })"""
            )
            page.locator('form[hx-post="/stream/start"] input[name=prompt]').fill("Native")
            with page.expect_response(server.url + "/stream?prompt=Native") as connection:
                page.get_by_role("button", name="Stream SSE").click()
            assert connection.value.headers["content-type"].startswith("text/event-stream")
            expect(page.locator("#stream_token")).to_contain_text(
                "You asked: Native Tokens stream to the browser"
            )
            expect(page.locator("html")).to_have_attribute(
                "data-test-stream-close-reason", "message"
            )
            assert sorted(loaded) == sorted(assets)
            assert not unexpected
        finally:
            page.close()

        page = browser.new_page(java_script_enabled=False)
        try:
            route_browser_assets(page, server.url, assets)
            page.goto(server.url)
            page.locator('form[hx-post="/stream/start"] input[name=prompt]').fill("Plain")
            with page.expect_response(server.url + "/ask") as response_info:
                page.get_by_role("button", name="Stream SSE").click()
            assert response_info.value.ok
            expect(page.locator(".response")).to_contain_text(
                "You asked: Plain Tokens stream to the browser"
            )
        finally:
            page.close()


class _TestLLM:
    provider = "openai"

    async def complete(self, messages, *, tools, system):
        if messages[-1]["role"] == "user":
            return SimpleNamespace(
                assistant_message={"role": "assistant", "content": None},
                tool_calls=[
                    {"call_id": "call_1", "name": "echo", "arguments": {"message": "ready"}}
                ],
            )
        return SimpleNamespace(tool_calls=[])

    async def stream_events(self, messages, *, system):
        prompt = next(
            message["content"] for message in reversed(messages) if message["role"] == "user"
        )
        yield TokenEvent("Answer to ")
        yield TokenEvent(prompt)
        yield DoneEvent()


@pytest.mark.parametrize(
    ("version", "javascript_enabled"),
    [(HTMX_GA, True), (HTMX_GA, False), (HTMX_ROLLBACK, True)],
    ids=["default", "no-js", "rollback"],
)
def test_generated_ai_returns_a_stream_or_full_page_on_submit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, browser, version: str, javascript_enabled: bool
) -> None:
    assets = htmx_browser_assets(version)
    with _generated_app(tmp_path, monkeypatch, "ai", version) as app:
        monkeypatch.setitem(app["_chat_events"].__globals__, "_llm", _TestLLM())
        with TestServer(app["app"], compression=False) as server:
            page = browser.new_page(java_script_enabled=javascript_enabled)
            try:
                loaded, unexpected = route_browser_assets(page, server.url, assets)
                response = page.goto(server.url)
                assert response is not None
                assert response.ok
                message = page.get_by_role("textbox", name="Message")
                submit = page.get_by_role("button", name="Send")
                transcript = page.locator("#messages")
                streaming = version == HTMX_GA and javascript_enabled
                for prompt in ("First question", "Second question"):
                    message.fill(prompt)
                    with page.expect_response(server.url + "/chat") as answered:
                        submit.click()
                    assert answered.value.ok
                    expected_type = "text/event-stream" if streaming else "text/html"
                    assert answered.value.headers["content-type"].startswith(expected_type)
                    if not streaming:
                        expect(page).to_have_url(server.url + "/chat")
                    expect(transcript).to_contain_text("Answer to " + prompt)
                    if streaming:
                        expect(page.locator("form.htmx-request")).to_have_count(0)

                message.fill("   ")
                with page.expect_response(server.url + "/chat") as rejected:
                    submit.click()
                assert rejected.value.ok
                assert rejected.value.headers["content-type"].startswith("text/html")
                expect(page.locator("#chat-status")).to_have_text("Enter a message.")
                expect(transcript).to_contain_text("Answer to First question")
                expect(transcript).to_contain_text("Answer to Second question")
                if streaming:
                    expect(transcript.locator(".chat-turn")).to_have_count(2)
                    expect(transcript.locator(".activity")).to_have_text(
                        ["Tool: echo", "Tool: echo"]
                    )

                assert set(loaded) == (set(assets) if javascript_enabled else set())
                assert not unexpected
            finally:
                page.close()
