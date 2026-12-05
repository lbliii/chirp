"""Prove that htmx resumes the example feed using its last received event ID."""

from asyncio import Event
from threading import Lock

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect


def test_interrupted_feed_replays_only_missed_events(example_app, browser) -> None:
    trace: list[tuple[str, bytes | None]] = []
    trace_lock = Lock()

    def record(kind: str, value: bytes | None) -> None:
        with trace_lock:
            trace.append((kind, value))

    async def interrupt_first_response(scope, receive, send) -> None:
        if scope["type"] != "http" or scope["path"] != "/events":
            await example_app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        with trace_lock:
            first_request = not trace
            trace.append(("request", headers.get(b"last-event-id")))
        disconnect = Event()
        request_received = False
        interrupted = False

        async def receive_first_request():
            nonlocal request_received
            if not request_received:
                request_received = True
                return await receive()
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send_body(message) -> None:
            nonlocal interrupted
            if interrupted:
                return
            if message["type"] == "http.response.body":
                fields = message.get("body", b"").splitlines()
                for field in fields:
                    if field.startswith(b"id:"):
                        event_id = field.removeprefix(b"id:").strip()
                        record("id", event_id)
                        if first_request and event_id == b"2":
                            # Forward event 2 intact and end this response before its close event.
                            message = {**message, "more_body": False}
                            interrupted = True
                    elif field == b"event: close":
                        record("event", b"close")
            await send(message)
            if interrupted:
                disconnect.set()

        await example_app(scope, receive_first_request if first_request else receive, send_body)

    with TestServer(interrupt_first_response, worker_mode="async", compression=False) as server:
        page = browser.new_page()
        events_url = f"{server.url}/events"
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        page.add_init_script(
            """window.feedAttempts = [];
               window.feedCloses = [];
               document.addEventListener('htmx:sse:before:connection', event => {
                 if (event.target.getAttribute('hx-sse:connect') === '/events') {
                   window.feedAttempts.push(event.detail.connection.attempt);
                 }
               });
               document.addEventListener('htmx:sse:close', event => {
                 if (event.target.getAttribute('hx-sse:connect') === '/events') {
                   window.feedCloses.push(event.detail.reason);
                 }
               });"""
        )
        try:
            page.goto(server.url)
            titles = page.locator(".deploy-event strong")
            expect(titles).to_have_text(
                ["Deploy queued", "Deploy started", "Tests green", "Promoted", "Healthy"],
                timeout=5_000,
            )
            expect(page.locator("#placeholder")).to_be_hidden()
            page.wait_for_function("window.feedCloses.length > 0", timeout=5_000)

            # The htmx 4.0.2 first retry takes 500 ms with up to 30% jitter.
            with (
                pytest.raises(PlaywrightTimeoutError),
                page.expect_request(events_url, timeout=800),
            ):
                pass

            assert page.evaluate("window.feedAttempts") == [0, 1]
            assert page.evaluate("window.feedCloses") == ["message"]
            assert sorted(loaded) == sorted(assets)
            assert not unexpected
            with trace_lock:
                assert trace == [
                    ("request", None),
                    ("id", b"1"),
                    ("id", b"2"),
                    ("request", b"2"),
                    ("id", b"3"),
                    ("id", b"4"),
                    ("id", b"5"),
                    ("event", b"close"),
                ]
        finally:
            page.close()
