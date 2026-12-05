"""Run the notes form and live MCP activity in real Chromium."""

from time import monotonic

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_notes_and_newest_first_activity(example_app, browser) -> None:
    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        stream_requests = []
        page.on(
            "request",
            lambda request: (
                stream_requests.append(request) if request.url == server.url + "/feed" else None
            ),
        )
        page.goto(server.url)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert set(loaded) == set(assets)
        assert not unexpected

        bus = example_app.tool_events
        deadline = monotonic() + 5
        while monotonic() < deadline:
            with bus._lock:
                if len(bus._subscribers) == 1:
                    break
            page.evaluate("window.htmx.version")
        else:
            pytest.fail("Expected one active tool event subscriber")

        note = page.get_by_placeholder("What's on your mind?")
        tag = page.get_by_placeholder("Tag (optional)")
        note.fill("Browser note")
        tag.fill("manual")
        with page.expect_response("**/notes") as add:
            page.get_by_role("button", name="Add Note").click()
        assert add.value.ok
        expect(page.locator("#note-list .note-text")).to_have_text(["Browser note"])
        expect(page.locator("#note-list .tag")).to_have_text("manual")
        expect(note).to_have_value("")
        expect(tag).to_have_value("")

        note.fill("A separate draft")
        for rpc_id, text in enumerate(("First agent note", "Newer agent note"), 1):
            response = page.request.post(
                server.url + "/mcp",
                data={
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": rpc_id,
                    "params": {"name": "add_note", "arguments": {"text": text}},
                },
            )
            assert response.ok
            assert "error" not in response.json()
        expect(page.locator("#activity .tool-name")).to_have_text(["add_note", "add_note"])
        expect(page.locator("#activity .call-args")).to_have_text(
            ['text="Newer agent note"', 'text="First agent note"']
        )
        expect(page.locator("#activity .empty")).to_be_hidden()
        expect(note).to_have_value("A separate draft")
        assert len(stream_requests) == 1

        page.reload()
        expect(page.locator("#note-list .note-text")).to_have_text(
            ["Browser note", "First agent note", "Newer agent note"]
        )
