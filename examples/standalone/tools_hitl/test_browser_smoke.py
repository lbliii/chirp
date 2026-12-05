"""Exercise real CSRF-protected approval and denial with the demo's local model."""

import pytest
from pounce.testing import TestServer

from tests.helpers.htmx_browser import HTMX_GA, htmx_browser_assets, route_browser_assets

pytest.importorskip("playwright")

from playwright.sync_api import expect


def test_approval_and_denial_update_the_same_board(example_app, browser) -> None:
    with (
        TestServer(example_app, compression=False, worker_mode="async") as server,
        browser.new_context() as context,
    ):
        page = context.new_page()
        assets = htmx_browser_assets(HTMX_GA)
        loaded, unexpected = route_browser_assets(page, server.url, assets)
        streams = []
        page.on(
            "request",
            lambda request: (
                streams.append(request)
                if request.url.endswith(("/agent/stream", "/agent/resume/stream"))
                else None
            ),
        )
        page.goto(server.url)
        assert page.evaluate("window.htmx.version") == HTMX_GA
        assert set(loaded) == set(assets)
        assert not unexpected
        expect(page.locator("#agent-stream")).to_have_count(0)
        assert not streams

        note = page.get_by_label("Text")
        note.fill("Keep this until approved")
        page.get_by_role("button", name="Add note").click()
        expect(page.locator("#note-list li")).to_have_text(["Keep this until approved"])

        def ask():
            page.get_by_role("button", name="Ask agent to clear all notes").click()
            dialog = page.locator("#approval-dialog")
            expect(dialog).to_contain_text("Approve tool call: delete_all_notes")
            expect(dialog.get_by_role("button", name="Approve")).to_be_visible()
            expect(dialog.get_by_role("button", name="Deny")).to_be_visible()
            expect(page.locator("#note-list li")).to_have_text(["Keep this until approved"])
            return dialog

        approval = ask()
        approval_id = approval.locator('input[name="approval_id"]').first.input_value()
        rejected = page.request.post(
            server.url + "/agent/resume",
            form={"approval_id": approval_id, "decision": "approve"},
        )
        assert rejected.status == 403

        def decide(dialog, decision):
            with page.expect_response("**/agent/resume") as response:
                dialog.get_by_role("button", name=decision).click()
            assert response.value.ok
            assert "_csrf_token=" in response.value.request.post_data
            assert f"decision={decision.lower()}" in response.value.request.post_data
            expect(dialog).to_have_count(0)

        decide(approval, "Deny")
        expect(page.locator("#agent-reply")).to_have_text(
            "Agent: Tool call denied. Notes unchanged."
        )
        expect(page.locator("#note-list li")).to_have_text(["Keep this until approved"])
        expect(page.locator('[data-sse-state="disconnected"]')).to_have_count(1)

        approval = ask()
        decide(approval, "Approve")
        expect(page.locator("#agent-reply")).to_have_text("Agent: All notes cleared.")
        expect(page.locator("#note-list")).to_have_text("No notes yet.")
        expect(page.locator('[data-sse-state="disconnected"]')).to_have_count(1)
        assert [request.url.removeprefix(server.url) for request in streams] == [
            "/agent/stream",
            "/agent/resume/stream",
            "/agent/stream",
            "/agent/resume/stream",
        ]

        page.reload()
        expect(page.locator("#note-list")).to_have_text("No notes yet.")
