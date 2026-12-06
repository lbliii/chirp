"""Drive Compare through the real htmx bundle and local Ollama-compatible streams."""

import asyncio
import json
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest

from chirp import App, AppConfig, EventStream, Request
from tests.helpers.htmx_browser import HTMX_GA, chirpui_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect
from pounce.testing import TestServer

_MODELS = ("fake-alpha", "fake-beta")


@pytest.fixture
def fake_ollama(monkeypatch, example_module):
    app = App(AppConfig(worker_mode="async"))
    requests = []
    beta_start = Event()
    finish = {model: Event() for model in _MODELS}

    @app.route("/api/tags")
    def tags():
        return {"models": [{"name": model} for model in _MODELS]}

    @app.route("/v1/chat/completions", methods=["POST"])
    async def completions(request: Request):
        body = await request.json()
        model = body["model"]
        requests.append((model, body["messages"][-1]["content"]))

        async def tokens():
            if model == _MODELS[1] and not await asyncio.to_thread(beta_start.wait, 15):
                return
            yield json.dumps({"choices": [{"delta": {"content": f"{model} first"}}]})
            if await asyncio.to_thread(finish[model].wait, 15):
                yield json.dumps({"choices": [{"delta": {"content": " last"}}]})
                yield "[DONE]"

        return EventStream(tokens())

    with TestServer(app, compression=False) as server:
        monkeypatch.setenv("OLLAMA_BASE", server.url)
        monkeypatch.setattr(example_module, "OLLAMA_BASE", server.url)
        try:
            yield requests, beta_start, finish
        finally:
            beta_start.set()
            for gate in finish.values():
                gate.set()


def _is_stream(request):
    return urlsplit(request.url).path == "/ask/stream"


@pytest.mark.issue(689)
def test_compare_streams_each_model_and_closes(example_browser_url, browser, fake_ollama):
    ollama_requests, beta_start, finish = fake_ollama
    page = browser.new_page()
    assets = chirpui_browser_assets()
    loaded, unexpected = route_browser_assets(page, example_browser_url, assets)
    stream_requests = []
    page_errors = []
    page.on(
        "request", lambda request: stream_requests.append(request) if _is_stream(request) else None
    )
    page.on("pageerror", lambda error: page_errors.append(str(error)))
    page.add_init_script(
        """window.alpineInits = [];
           window.streamCloses = {};
           document.addEventListener('alpine:init', () => alpineInits.push(Alpine.version));
           document.addEventListener('htmx:sse:close', event => {
             const target = event.target.getAttribute('hx-target');
             (streamCloses[target] ??= []).push(event.detail.reason);
           });"""
    )
    try:
        page.goto(example_browser_url)
        assert page.evaluate("htmx.version") == HTMX_GA
        assert page.evaluate("window.alpineInits") == ["3.15.8"]
        assert sorted(loaded) == sorted(assets)
        theme = page.get_by_role("button", name="Toggle theme", exact=False)
        expect(theme).to_have_attribute("title", "Theme: system")
        theme.click()
        expect(page.locator("html")).to_have_attribute("data-theme", "light")

        page.get_by_label("Model A").select_option(_MODELS[0])
        page.get_by_label("Model B").select_option(_MODELS[1])
        prompt = page.get_by_label("Prompt")
        prompt.fill("  What + why?  ")
        compare = page.get_by_role("button", name="Compare", exact=True)
        with page.expect_request(
            lambda request: (
                _is_stream(request)
                and parse_qs(urlsplit(request.url).query).get("model") == [_MODELS[1]]
            )
        ):
            compare.click()

        alpha = page.locator("#response-a")
        beta = page.locator("#response-b")
        expect(alpha).to_have_text("fake-alpha first")
        expect(beta).to_have_text("Generating…")
        beta_start.set()
        expect(alpha).to_have_text("fake-alpha first")
        expect(beta).to_have_text("fake-beta first")

        finish[_MODELS[0]].set()
        expect(alpha).to_have_text("fake-alpha first last")
        page.wait_for_function("streamCloses['#response-a']?.[0] === 'message'")
        expect(beta).to_have_text("fake-beta first")
        assert page.evaluate("streamCloses['#response-b']") is None

        finish[_MODELS[1]].set()
        expect(beta).to_have_text("fake-beta first last")
        page.wait_for_function("streamCloses['#response-b']?.[0] === 'message'")
        expect(alpha).to_have_text("fake-alpha first last")

        # Observe longer than the default 500 ms reconnect delay.
        with pytest.raises(PlaywrightTimeoutError), page.expect_request(_is_stream, timeout=1_000):
            pass
        prompt.fill("   ")
        compare.click()
        expect(page.get_by_text("Please enter a prompt")).to_be_visible()
        expect(page.locator("#results article")).to_have_count(0)

        assert sorted(ollama_requests) == [(model, "What + why?") for model in _MODELS]
        assert sorted(parse_qs(urlsplit(req.url).query)["model"][0] for req in stream_requests) == (
            list(_MODELS)
        )
        for req in stream_requests:
            assert req.method == "GET"
            assert "text/event-stream" in req.headers["accept"]
            assert req.headers["hx-request-type"] == "partial"
        assert page.evaluate("streamCloses") == {
            "#response-a": ["message"],
            "#response-b": ["message"],
        }
        assert not unexpected
        assert not page_errors
    finally:
        page.close()
