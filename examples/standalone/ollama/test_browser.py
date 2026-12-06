"""Exercise the single-POST chat stream with the pinned htmx browser bundle."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import replace
from pathlib import Path

import pytest

from chirp.testing import attach_console_capture, require_playwright

_CDN = "https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/"
_ASSETS = Path(__file__).resolve().parents[1] / "devtools_htmx4/browser_assets/4.0.2"


def test_streaming_chat_in_chromium(tmp_path):
    require_playwright()
    pytest.importorskip("httpx")
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Error as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        with browser:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            url = f"http://127.0.0.1:{port}"
            log_path = tmp_path / "server.log"
            with log_path.open("w") as log:
                server = subprocess.Popen(  # noqa: S603
                    [sys.executable, __file__, str(port), str(tmp_path)],
                    env={
                        **os.environ,
                        "CHIRP_ENV": "production",
                        "CHIRP_SECRET_KEY": "ollama-browser-test-only",
                    },
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and server.poll() is None:
                    try:
                        with urllib.request.urlopen(url, timeout=1):  # noqa: S310, RUF100
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    pytest.fail(f"Ollama example failed to start.\n{log_path.read_text()}")
                page = browser.new_page()
                try:
                    _exercise_chat(page, url, tmp_path)
                finally:
                    page.close()
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


def _exercise_chat(page, url: str, gates: Path) -> None:
    page.set_default_timeout(10_000)
    errors = attach_console_capture(page)
    requests = []
    page.on("request", lambda request: requests.append(request))

    def route_request(route):
        request_url = route.request.url
        if request_url.startswith(_CDN):
            asset = _ASSETS / request_url.removeprefix(_CDN)
            if asset.name == "hx-sse.min.js":
                # Exercise startup before all deferred downloads could otherwise finish.
                time.sleep(0.25)
            route.fulfill(path=str(asset), content_type="text/javascript")
        elif request_url.startswith(url + "/"):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", route_request)
    with page.expect_request(lambda request: request.url == f"{url}/feed"):
        page.goto(url, wait_until="load")
    assert page.evaluate("window.htmx?.version") == "4.0.2", errors
    composer = page.locator('input[name="message"]')
    composer.fill("First <prompt>")
    page.get_by_role("button", name="Send").click()
    page.locator(".msg-user", has_text="First <prompt>").wait_for()
    assert page.locator(".msg-streaming").text_content() == ""
    assert page.locator("#welcome").count() == 0
    assert composer.input_value() == ""

    original_input = composer.element_handle()
    composer.fill("Draft for later")
    composer.focus()
    composer.evaluate("input => input.setSelectionRange(6, 9)")

    (gates / "first-token").touch()
    page.locator("#activity-rows .tool-name", has_text="get_current_time").wait_for()
    page.locator(".msg-tools", has_text="used: get_current_time").wait_for()
    page.wait_for_function("document.querySelector('.msg-streaming').textContent === 'Hello '")
    assert page.locator(".msg-streaming .cursor").count() == 1

    (gates / "last-token").touch()
    page.wait_for_function(
        "document.querySelector('.msg-streaming').textContent === 'Hello <world>!'"
    )
    page.locator(".msg-streaming .cursor").wait_for(state="detached")
    assert composer.evaluate("(input, original) => input === original", original_input)
    assert composer.input_value() == "Draft for later"
    assert composer.evaluate("input => input === document.activeElement")
    assert composer.evaluate("input => [input.selectionStart, input.selectionEnd]") == [6, 9]
    chat = [request for request in requests if request.url.startswith(f"{url}/chat")]
    assert [(request.method, request.url) for request in chat] == [("POST", f"{url}/chat")]
    assert chat[0].headers["hx-request-type"] == "partial"
    assert "text/event-stream" in chat[0].headers["accept"]
    assert sum(request.url == f"{url}/feed" for request in requests) == 1
    assert errors == []


def _serve_stubbed_app(port: int, gates: Path) -> None:
    import app as example

    from chirp.ai.events import StreamToolCallEvent, TokenEvent
    from chirp.tools.events import ToolCallEvent

    async def list_models(client):
        return [{"name": "test-model"}]

    async def agent_events(*, append_user, user_message):
        assert append_user
        assert user_message == "First <prompt>"
        while not (gates / "first-token").exists():
            await asyncio.sleep(0.05)
        await example.app.tool_events.emit(
            ToolCallEvent("get_current_time", {}, "now", time.time())
        )
        yield StreamToolCallEvent("stub-call", "get_current_time", {})
        yield TokenEvent("Hello ")
        while not (gates / "last-token").exists():
            await asyncio.sleep(0.05)
        yield TokenEvent("<world>!")

    example.ollama_list_models = list_models
    example._agent_events = agent_events
    example.app.bind_config(replace(example.config, workers=1))
    example.app.run(host="127.0.0.1", port=port)


if __name__ == "__main__":
    _serve_stubbed_app(int(sys.argv[1]), Path(sys.argv[2]))
