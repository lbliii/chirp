"""Exercise two signed-in browsers with real htmx assets and a local SSE server."""

import asyncio
import sys
from threading import Event
from time import monotonic

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import Page, expect


def _wait_for_subscribers(page: Page, bus, count: int) -> None:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        with bus._lock:
            if len(bus._subscribers) == count:
                return
        # Allow Playwright to fulfill the pinned assets while the server starts the stream.
        page.evaluate("window.htmx?.version")
    pytest.fail(f"Expected {count} active chat subscribers")


def _join(page: Page, url: str, username: str) -> None:
    assets = htmx_browser_assets(HTMX_GA)
    loaded, unexpected = route_browser_assets(page, url, assets)
    page.goto(url)
    page.get_by_placeholder("Pick a username").fill(username)
    page.get_by_role("button", name="Join").click()
    expect(page.locator(".info strong")).to_have_text(username)
    page.wait_for_load_state()
    assert page.evaluate("window.htmx.version") == HTMX_GA
    assert set(loaded) == assets.keys()
    assert not unexpected


def test_chat_delivers_each_message_once_and_preserves_drafts(example_app, browser) -> None:
    bus = sys.modules["example_chat"]._bus
    delay_send = Event()
    response_pending = Event()
    release_response = Event()

    async def app(scope, receive, send):
        async def send_with_gate(message):
            if (
                message["type"] == "http.response.start"
                and scope.get("path") == "/chat/send"
                and delay_send.is_set()
            ):
                response_pending.set()
                await asyncio.to_thread(release_response.wait, 5)
            await send(message)

        await example_app(scope, receive, send_with_gate)

    with (
        TestServer(app, compression=False, worker_mode="async") as server,
        browser.new_context() as alice_context,
        browser.new_context() as bob_context,
    ):
        alice = alice_context.new_page()
        bob = bob_context.new_page()
        _join(alice, server.url, "Alice")
        _join(bob, server.url, "Bob")
        _wait_for_subscribers(bob, bus, 2)
        assert alice_context.cookies()[0]["value"] != bob_context.cookies()[0]["value"]

        author = alice.get_by_role("textbox", name="Message")
        peer = bob.get_by_role("textbox", name="Message")
        peer.fill("Receiver draft")
        peer.evaluate(
            "input => { window.peerDraft = input; input.focus(); input.setSelectionRange(2, 6); }"
        )
        author.fill("First message")
        with alice.expect_response("**/chat/send") as response:
            alice.get_by_role("button", name="Send").click()
        assert response.value.status == 204
        expect(author).to_have_value("")
        for page in (alice, bob):
            expect(page.locator("#messages .msg-text")).to_have_text(["First message"])
            expect(page.locator(".empty-chat")).to_have_count(0)
        assert peer.evaluate(
            """input => [input.value, input === window.peerDraft, document.activeElement === input,
                          input.selectionStart, input.selectionEnd]"""
        ) == ["Receiver draft", True, True, 2, 6]

        delay_send.set()
        try:
            with bob.expect_response("**/chat/send") as response:
                bob.get_by_role("button", name="Send").click()
                assert response_pending.wait(3)
                peer.fill("Interim edit")
                peer.fill("Receiver draft")
                release_response.set()
            assert response.value.status == 204
        finally:
            release_response.set()
        expect(bob.get_by_role("button", name="Send")).to_be_enabled()
        expect(peer).to_have_value("Receiver draft")
        messages = ["First message", "Receiver draft"]
        for page in (alice, bob):
            expect(page.locator("#messages .msg-text")).to_have_text(messages)
            expect(page.locator("#messages .msg-user")).to_have_text(["Alice", "Bob"])

        peer.fill("Keep failed draft")
        bob.route("**/chat/send", lambda route: route.fulfill(status=500))
        with bob.expect_response("**/chat/send") as failure:
            bob.get_by_role("button", name="Send").click()
        assert failure.value.status == 500
        expect(bob.get_by_role("button", name="Send")).to_be_enabled()
        expect(peer).to_have_value("Keep failed draft")

        bob.unroute("**/chat/send")
        bob.route("**/chat/send", lambda route: route.abort("internetdisconnected"))
        with bob.expect_event("requestfailed", lambda request: request.url.endswith("/chat/send")):
            bob.get_by_role("button", name="Send").click()
        expect(bob.get_by_role("button", name="Send")).to_be_enabled()
        expect(peer).to_have_value("Keep failed draft")

        bob.reload()
        expect(bob.locator("#messages .msg-text")).to_have_text(messages)
        _wait_for_subscribers(bob, bus, 2)
        alice.close(run_before_unload=True)
        _wait_for_subscribers(bob, bus, 1)
