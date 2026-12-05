"""Verify managed htmx streaming and the separate native POST in Chromium."""

import asyncio
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_repeated_asks_replace_only_the_answer(example_app, browser) -> None:
    pending = Event()
    release = Event()

    async def gated_app(scope, receive, send):
        async def gated_send(message):
            if scope.get("path") == "/stream/start" and message["type"] == "http.response.start":
                pending.set()
                await asyncio.to_thread(release.wait, 5)
            await send(message)

        await example_app(scope, receive, gated_send)

    with (
        TestServer(gated_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        streams = []

        def track_stream(request):
            url = urlsplit(request.url)
            if url.path == "/stream":
                streams.append(parse_qs(url.query)["prompt"][0])

        page.on("request", track_stream)
        page.goto(server.url)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert set(loaded) == set(assets)
        assert not unexpected
        prompt = page.locator("#sse-form input")
        prompt.fill("A much longer first prompt")
        try:
            page.get_by_role("button", name="Stream SSE").click()
            assert pending.wait(3)
            prompt.fill("An unsent draft")
            release.set()
        finally:
            release.set()

        answer = page.locator("#sse-answer")
        expect(answer).to_contain_text("You asked: A much longer first prompt")
        expect(answer).to_contain_text("the same.")
        expect(prompt).to_have_value("An unsent draft")
        longer_answer = answer.inner_text()
        expect(page.locator('[data-sse-state="disconnected"]')).to_have_count(1)

        prompt.fill("Tiny")
        page.get_by_role("button", name="Stream SSE").click()
        expect(answer).to_contain_text("You asked: Tiny")
        expect(answer).to_contain_text("the same.")
        expect(answer).not_to_contain_text("longer first prompt")
        expect(prompt).to_have_value("")
        expect(page.locator('[data-sse-state="disconnected"]')).to_have_count(1)
        assert len(answer.inner_text()) < len(longer_answer)
        assert streams == ["A much longer first prompt", "Tiny"]

        page.locator('form[action="/ask"] input').fill("Plain route")
        with page.expect_response("**/ask") as response:
            page.get_by_role("button", name="Stream", exact=True).click()
        assert response.value.request.method == "POST"
        assert "hx-request" not in response.value.request.headers
        expect(page.locator(".response")).to_contain_text("You asked: Plain route")
