"""Verify the Kanban example with the real managed htmx browser assets."""

import sys
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_kanban_moves_preserve_an_editor_and_live_filters(example_app, browser, monkeypatch):
    module = sys.modules["example_kanban"]
    trigger_move = Event()
    moved = Event()
    initial_move = Event()

    def synthetic_move():
        if not initial_move.is_set():
            initial_move.set()
            return module._update_task(8, status="in_progress"), "backlog"
        if trigger_move.is_set() and not moved.is_set():
            moved.set()
            return module._update_task(5, status="review"), "in_progress"
        return None

    monkeypatch.setattr(module, "_random_move", synthetic_move)
    monkeypatch.setattr(module, "random", SimpleNamespace(uniform=lambda *_: 0.05))
    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        streams = []
        closed_streams = []

        def stream_requests(request):
            if urlsplit(request.url).path == "/events":
                streams.append(request)

        def ended_streams(request):
            if urlsplit(request.url).path == "/events":
                closed_streams.append(request)

        page.on("request", stream_requests)
        page.on("requestfailed", ended_streams)
        page.goto(server.url)
        expect(page).to_have_url(f"{server.url}/login?next=%2F")
        page.get_by_label("Username").fill("alice")
        page.get_by_label("Password").fill("password")
        page.get_by_role("button", name="Sign in").click()
        expect(page.locator(".user-info .name")).to_have_text("Alice")
        expect(page.locator('[data-sse-state="connected"]')).to_have_count(1)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert set(loaded) == assets.keys()
        assert not unexpected

        source = page.locator("#column-done")
        destination = page.locator("#column-review")
        stats = page.locator("#board-stats")
        expect(source.locator(".count")).to_have_text("2")
        expect(destination.locator(".count")).to_have_text("2")
        expect(stats).to_contain_text("10 tasks")

        source.get_by_text("Set up CI pipeline", exact=True).click()
        draft = source.locator('#task-2 input[name="title"]')
        draft.fill("Unsubmitted CI notes")
        draft.evaluate("input => { window.draftInput = input; input.setSelectionRange(2, 7) }")
        with page.expect_response("**/tasks/1/move/review") as response:
            source.get_by_title("Move back").first.click()
        assert response.value.ok
        assert response.value.request.headers["x-csrf-token"]
        expect(destination.get_by_text("Design landing page", exact=True)).to_be_visible()
        expect(source.get_by_text("Design landing page", exact=True)).to_have_count(0)
        expect(source.locator(".count")).to_have_text("1")
        expect(destination.locator(".count")).to_have_text("3")
        expect(stats).to_contain_text("10 tasks")
        expect(draft).to_have_value("Unsubmitted CI notes")
        assert draft.evaluate("input => input === window.draftInput")
        assert draft.evaluate("input => [input.selectionStart, input.selectionEnd]") == [2, 7]
        assert len(streams) == 1

        off_filter_cards = page.locator("#board .card:is(.priority-medium, .priority-low)")
        with page.expect_request("**/events?priority=high"):
            page.locator('input[name="priority"][value="high"]').check()
        expect(off_filter_cards).to_have_count(0)
        expect(page.locator("#column-in_progress #task-5")).to_be_visible()
        assert len(streams) == 2
        assert parse_qs(urlsplit(streams[1].url).query) == {"priority": ["high"]}
        assert closed_streams == [streams[0]]

        destination.get_by_text("Design landing page", exact=True).click()
        destination.get_by_text("Implement auth flow", exact=True).click()
        first_editor = destination.locator("#task-1 .edit-mode")
        second_editor = destination.locator("#task-3 .edit-mode")
        first_editor.get_by_label("Title").fill("Discard this draft")
        second_title = second_editor.get_by_label("Title")
        second_title.fill("Keep this draft")
        second_editor.get_by_label("Description").fill("Keep these notes")
        second_editor.get_by_label("Priority").select_option("medium")
        assert page.locator(".add-form, .edit-mode").evaluate_all(
            """forms => forms.flatMap(form => [...form.querySelectorAll("label")])
                .every(label => label.control?.form === label.closest("form") &&
                    document.querySelectorAll("#" + CSS.escape(label.htmlFor)).length === 1)"""
        )
        second_title.evaluate("input => window.secondDraft = input")
        with page.expect_response("**/tasks/1") as response:
            first_editor.get_by_role("button", name="Cancel").click()
        assert response.value.ok
        expect(destination.get_by_text("Design landing page", exact=True)).to_be_visible()
        expect(second_title).to_have_value("Keep this draft")
        expect(page.locator('input[name="priority"][value="high"]')).to_be_checked()
        expect(off_filter_cards).to_have_count(0)
        assert len(streams) == 2

        trigger_move.set()
        expect(destination.get_by_text("Add search indexing", exact=True)).to_be_visible()
        expect(page.locator("#column-in_progress #task-5")).to_have_count(0)
        expect(page.locator("#column-in_progress .count")).to_have_text("0")
        expect(destination.locator(".count")).to_have_text("3")
        expect(off_filter_cards).to_have_count(0)
        expect(stats).to_contain_text("10 tasks")
        expect(page.locator('[data-sse-state="connected"]')).to_have_count(1)
        assert len(streams) == 2

        expect(second_title).to_have_value("Keep this draft")
        assert second_title.evaluate("input => input === window.secondDraft")
        expect(second_editor.get_by_label("Description")).to_have_value("Keep these notes")
        expect(second_editor.get_by_label("Priority")).to_have_value("medium")

        indicator = page.locator("#board-spinner")
        indicator.evaluate(
            """node => {
                window.indicatorClasses = [];
                new MutationObserver(records => {
                    window.indicatorClasses.push(...records.map(record => record.oldValue));
                }).observe(node, {attributes: true, attributeOldValue: true, attributeFilter: ["class"]});
            }"""
        )
        page.get_by_role("textbox", name="Task", exact=True).fill("A filtered-out task")
        with page.expect_response("**/tasks") as response:
            page.get_by_role("button", name="Add Task").click()
        assert response.value.ok
        expect(stats).to_contain_text("11 tasks")
        expect(indicator).to_have_css("opacity", "0")
        assert any(
            "htmx-request" in class_names
            for class_names in page.evaluate("window.indicatorClasses")
        )
        expect(page.get_by_text("A filtered-out task", exact=True)).to_have_count(0)

        page.evaluate(
            """() => {
                window.deleteEvents = 0;
                document.addEventListener("taskDeleted", () => window.deleteEvents++);
            }"""
        )
        undo_requests = []
        page.on(
            "request",
            lambda request: (
                undo_requests.append(request)
                if urlsplit(request.url).path == "/tasks/last-deleted"
                else None
            ),
        )
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response("**/tasks/last-deleted") as undo:
            destination.locator("#task-1").get_by_title("Delete task").click()
        assert undo.value.ok
        expect(page.locator("#toast.show")).to_have_text("Task deleted.")
        expect(destination.locator("#task-1")).to_have_count(0)
        expect(stats).to_contain_text("10 tasks")
        assert page.evaluate("window.deleteEvents") == 1
        assert len(undo_requests) == 1
        assert len(streams) == 2
