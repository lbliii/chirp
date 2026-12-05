"""Exercise the home feed through actual local MCP invocations."""

import time
from threading import Lock

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

from .test_app import _modern_mcp_headers, _modern_mcp_params

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_local_invocations_appear_newest_first(browser, monkeypatch, request):
    monkeypatch.setenv("ORRERY_SKIP_PUBLISH", "1")
    app = request.getfixturevalue("example_app")
    bus = app.tool_events
    subscriber_lock: Lock = bus._lock

    def expect_subscribers(count):
        # The response can open before the generator subscribes to the bus.
        for _ in range(150):
            with subscriber_lock:
                active = len(bus._subscribers)
            if active == count:
                return
            time.sleep(0.02)
        assert active == count

    with (
        TestServer(app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        # The CSS reply keeps third-party fonts out of the smoke test.
        page.route(
            "https://fonts.googleapis.com/**",
            lambda route: route.fulfill(body="", content_type="text/css"),
        )
        feed_requests = []
        page.on(
            "request",
            lambda req: feed_requests.append(req) if req.url == f"{server.url}/feed" else None,
        )
        page.goto(server.url)
        panel = page.get_by_role("region", name="Live invocations")
        expect(panel.get_by_text("Waiting for an MCP")).to_be_visible()
        expect_subscribers(1)

        def invoke(tool, arguments, id_):
            reply = context.request.post(
                f"{server.url}/mcp",
                data={
                    "jsonrpc": "2.0",
                    "method": "tools/call",
                    "id": id_,
                    "params": _modern_mcp_params(name=tool, arguments=arguments),
                },
                headers=_modern_mcp_headers("tools/call", tool),
            )
            assert reply.ok
            assert reply.json()["result"]["content"]

        activity = panel.locator(".activity > .activity-item")
        tools = activity.locator(".tool-name")
        args = activity.locator(".call-args")
        invoke("look_at", {"target": "Vega"}, 1)
        expect(tools).to_have_text(["look_at"])
        expect(args).to_have_text(['target="Vega"'])
        expect(panel.get_by_text("Waiting for an MCP")).to_be_hidden()

        invoke("seal_label", {"label": "Orion"}, 2)
        expect(tools).to_have_text(["seal_label", "look_at"])
        expect(args).to_have_text(['label="Orion"', 'target="Vega"'])
        expect(panel.locator(".activity-item .activity-item")).to_have_count(0)
        expect(panel.locator(".activity")).to_have_count(1)
        assert len(feed_requests) == 1
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert sorted(loaded) == sorted(assets)
        assert not unexpected
        expect_subscribers(1)

        page.close()
        expect_subscribers(0)
