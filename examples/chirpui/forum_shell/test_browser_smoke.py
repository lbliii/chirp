"""Exercise the forum's mounted navigation and typed reply form in Chromium."""

from urllib.parse import parse_qs

import pytest

from tests.helpers.htmx_browser import HTMX_GA, chirpui_browser_assets, route_browser_assets

pytest.importorskip("chirp_ui")
pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.issue(689)
THREAD_PATH = "/boards/ic/threads/market-rain"


def test_reply_keeps_the_mounted_shell(browser, example_browser_url):
    base_url = example_browser_url
    board_url = f"{base_url}/boards/ic"
    thread_url = f"{base_url}{THREAD_PATH}"
    reply = "Theo joins Mara and Juniper beneath the lanterns."

    with browser.new_context() as context:
        page = context.new_page()
        assets = chirpui_browser_assets()
        loaded, unexpected = route_browser_assets(page, base_url, assets)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        posts: list[str] = []

        def record_post(request):
            if request.method == "POST":
                posts.append(request.url)

        page.on("request", record_post)

        page.goto(f"{base_url}/boards")
        assert page.evaluate("window.htmx.version") == HTMX_GA
        expect(page).to_have_title("Forum Shell")
        shell = page.locator(".chirpui-app-shell")
        shell.evaluate("element => { window.originalForumShell = element; }")
        unread = page.locator("#forum-unread-count")
        expect(unread).to_have_text("7 unread")

        page.locator("#boards-page").get_by_role("link", name="In Character").click()
        expect(page).to_have_url(board_url)
        expect(page).to_have_title("Forum Shell")
        expect(page.locator("#main #board-page")).to_be_visible()
        assert shell.evaluate("element => element === window.originalForumShell")

        page.get_by_role("link", name="Rain over the night market").click()
        expect(page).to_have_url(thread_url)
        expect(page).to_have_title("Forum Shell")
        expect(page.locator("#main #thread-page")).to_be_visible()
        assert shell.evaluate("element => element === window.originalForumShell")
        expect(unread).to_have_text("7 unread")

        page.get_by_label("Active character").select_option(label="Theo Ash")
        page.get_by_label("Reply").fill(reply)
        page.get_by_role("checkbox", name="Mara Vale").check()
        page.get_by_role("checkbox", name="Juniper Cross").check()
        with page.expect_response(
            lambda response: response.url == thread_url and response.request.method == "POST"
        ) as posted:
            page.get_by_role("button", name="Post reply").click()

        assert posted.value.ok
        assert posted.value.request.headers["hx-request"] == "true"
        assert parse_qs(posted.value.request.post_data or "")["mention_ids"] == ["1", "3"]
        post = page.locator("#thread-posts article").filter(has_text=reply)
        expect(post).to_have_count(1)
        expect(post).to_contain_text("Theo Ash")
        expect(post).to_contain_text("Mentions: Mara Vale, Juniper Cross")
        expect(unread).to_have_text("8 unread")
        expect(page).to_have_url(thread_url)
        expect(page).to_have_title("Forum Shell")
        assert shell.evaluate("element => element === window.originalForumShell")

        fresh = context.new_page()
        route_browser_assets(fresh, base_url, assets)
        response = fresh.goto(thread_url)
        assert response is not None
        assert response.ok
        saved_post = fresh.locator("#thread-posts article").filter(has_text=reply)
        expect(saved_post).to_have_count(1)
        expect(saved_post).to_contain_text("Mentions: Mara Vale, Juniper Cross")
        expect(fresh.locator("#forum-unread-count")).to_have_text("8 unread")

        assert posts == [thread_url]
        assert sorted(loaded) == sorted(assets)
        assert unexpected == []
        assert errors == []


def test_native_reply_renders_the_updated_thread(browser, example_browser_url):
    thread_url = f"{example_browser_url}{THREAD_PATH}"
    reply = "Theo submitted this reply without JavaScript."

    with browser.new_context(java_script_enabled=False) as context:
        page = context.new_page()
        route_browser_assets(page, example_browser_url, {})
        page.goto(thread_url)
        page.get_by_label("Active character").select_option(label="Theo Ash")
        page.get_by_label("Reply").fill(reply)
        page.get_by_role("checkbox", name="Mara Vale").check()
        page.get_by_role("checkbox", name="Juniper Cross").check()

        with page.expect_response(
            lambda response: response.url == thread_url and response.request.method == "POST"
        ) as posted:
            page.get_by_role("button", name="Post reply").click()

        assert posted.value.ok
        assert posted.value.request.is_navigation_request()
        expect(page).to_have_url(thread_url)
        expect(page).to_have_title("Forum Shell")
        expect(page.locator(".chirpui-app-shell")).to_be_visible()
        post = page.locator("#thread-posts article").filter(has_text=reply)
        expect(post).to_have_count(1)
        expect(post).to_contain_text("Mentions: Mara Vale, Juniper Cross")
        expect(page.locator("#forum-unread-count")).to_have_text("8 unread")
