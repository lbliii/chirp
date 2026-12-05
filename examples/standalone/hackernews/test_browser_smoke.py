"""Exercise one live connection across list and detail views, offline."""

import sys

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_live_updates_keep_one_connection_during_navigation(
    example_app, browser, monkeypatch
) -> None:
    module = sys.modules["example_hackernews"]
    story = {
        "id": 501,
        "title": "Local story",
        "by": "reader",
        "score": 10,
        "descendants": 1,
        "time": 1_700_000_000,
        "kids": [502],
    }

    async def fetch(item_id):
        if item_id == 501:
            return story.copy()
        return {
            "id": 502,
            "type": "comment",
            "by": "commenter",
            "text": "Local comment",
            "time": story["time"],
        }

    async def refresh():
        module._stories.clear()
        module._stories[501] = module._parse_story(story)
        module._story_ids[:] = [501]

    monkeypatch.setattr(module, "_refresh_stories", refresh)
    monkeypatch.setattr(module, "_fetch_item", fetch)
    monkeypatch.setattr(module, "POLL_INTERVAL", 0.05)
    with TestServer(example_app, compression=False, worker_mode="async") as server:
        page = browser.new_page()
        try:
            assets = htmx_browser_assets(HTMX_GA)
            loaded, unexpected = route_browser_assets(page, server.url, assets)
            event_requests = []
            page.on(
                "request",
                lambda request: (
                    event_requests.append(request.url)
                    if request.url == server.url + "/events"
                    else None
                ),
            )
            page.add_init_script(
                """window.updates = [];
                document.addEventListener('htmx:sse:after:message', event => {
                    window.updates.push(event.detail.message.data);
                });"""
            )
            page.goto(server.url)
            assert page.evaluate("htmx.version") == HTMX_GA
            expect(page.locator("#meta-501 .score")).to_have_text("10 points")
            story["score"] = 20
            expect(page.locator("#meta-501 .score")).to_have_text("20 points")
            page.get_by_role("link", name="1 comment").click()
            expect(page).to_have_url(server.url + "/story/501")
            expect(page.get_by_text("Local comment")).to_be_visible()
            expect(page.locator("#meta-501")).to_have_count(0)
            story["score"] = 30
            page.wait_for_function("window.updates.some(update => update.includes('30 points'))")
            expect(page.get_by_text("Local comment")).to_be_visible()
            expect(page.locator("#meta-501")).to_have_count(0)
            page.get_by_role("link", name="Back").click()
            expect(page).to_have_url(server.url + "/")
            expect(page.locator("#meta-501 .score")).to_have_text("30 points")
            story["score"] = 40
            expect(page.locator("#meta-501 .score")).to_have_text("40 points")
            expect(page.locator("#meta-501")).to_have_count(1)
            assert event_requests == [server.url + "/events"]
            assert set(loaded) == set(assets)
            assert not unexpected
        finally:
            page.close()
