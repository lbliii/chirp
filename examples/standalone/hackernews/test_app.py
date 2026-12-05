"""Tests for the Hacker News Live Reader example."""

import sys

import pytest

from chirp.testing import TestClient


@pytest.fixture(autouse=True)
def offline_service(example_app, monkeypatch):
    module = sys.modules["example_hackernews"]

    async def refresh():
        return None

    async def fetch(story_id):
        story = module._stories.get(story_id)
        if story is None:
            return None
        return {
            "id": story.id,
            "title": story.title,
            "score": 42,
            "by": story.by,
            "time": story.time,
            "descendants": story.descendants,
        }

    monkeypatch.setattr(module, "_refresh_stories", refresh)
    monkeypatch.setattr(module, "_fetch_item", fetch)


class TestContracts:
    """The example should stay clean under startup contract checks."""

    def test_app_check_passes(self, example_app) -> None:
        example_app.check()


class TestStoryList:
    """The front page renders the story list with seed data."""

    async def test_index_returns_200(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200

    async def test_index_contains_title(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert "Hacker News" in response.text

    async def test_index_renders_stories(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            # Story list items should be rendered (seed or live data)
            assert "story-item" in response.text
            assert "story-rank" in response.text

    async def test_index_renders_story_meta(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            # Meta line should have points and comments
            assert "point" in response.text
            assert "comment" in response.text

    async def test_index_renders_domains(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert "story-domain" in response.text

    async def test_index_contains_sse_connection(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'hx-sse:connect="/events"' in response.text

    async def test_sse_scope_is_outside_main(self, example_app) -> None:
        """sse_scope renders outside #main so connection persists across navigation."""
        async with TestClient(example_app) as client:
            response = await client.get("/")
            html = response.text
            main_pos = html.find('id="main"')
            assert main_pos >= 0
            main_close = html.find("</main>", main_pos)
            assert main_close >= 0
            sse_pos = html.find("hx-sse:connect=")
            assert sse_pos >= 0
            sse_div_open = html.rfind("<div", 0, sse_pos)
            assert sse_div_open >= 0
            assert sse_div_open > main_close, "sse_scope must be outside #main"

    async def test_index_contains_view_transition_meta(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'name="view-transition"' in response.text

    async def test_index_fragment_returns_list_only(self, example_app) -> None:
        """Fragment request for / returns just the story list, not the full page."""
        async with TestClient(example_app) as client:
            response = await client.fragment("/")
            assert response.status == 200
            assert "story-list" in response.text
            # Must NOT contain the full page shell (header, footer)
            assert "site-header" not in response.text
            assert "<footer>" not in response.text

    async def test_index_fragment_does_not_nest(self, example_app) -> None:
        """Fragment response must not contain the #main container itself."""
        async with TestClient(example_app) as client:
            response = await client.fragment("/")
            assert 'id="main"' not in response.text


class TestStoryDetail:
    """The story detail page renders comments (uses seed data fallback)."""

    async def test_detail_returns_200(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/story/1")
            assert response.status == 200

    async def test_detail_fragment_returns_200(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.fragment("/story/1")
            assert response.status == 200


class TestSSE:
    """Live score updates stream through the SSE pipeline."""

    async def test_receives_initial_event(self, example_app) -> None:
        """The SSE stream yields an initial ping to confirm connection."""
        async with TestClient(example_app) as client:
            result = await client.sse("/events", max_events=1)
        assert result.status == 200
        assert result.headers.get("content-type") == "text/event-stream"
        assert len(result.events) >= 1

    async def test_initial_event_is_ping(self, example_app) -> None:
        """The initial event is a ping, not an OOB fragment (avoids flicker)."""
        async with TestClient(example_app) as client:
            result = await client.sse("/events", max_events=1)
        ping_events = [e for e in result.events if e.event == "ping"]
        assert len(ping_events) >= 1
        assert ping_events[0].data == "connected"

    async def test_fragment_events_target_a_single_row(self, example_app) -> None:
        async with TestClient(example_app) as client:
            result = await client.sse("/events", request_type="partial", max_events=2)
        ping, update, *_ = result.events
        assert ping.event == "ping"
        assert update.event is None
        assert '<hx-partial hx-target="#meta-' in update.data
        assert 'hx-swap="outerHTML"' in update.data
        assert "42 points" in update.data


class TestFilters:
    """Template filters produce correct output."""

    async def test_timeago_in_rendered_page(self, example_app) -> None:
        """The timeago filter renders relative times in the story list."""
        async with TestClient(example_app) as client:
            response = await client.get("/")
            # Seed stories have recent timestamps, so they should show "ago"
            assert "ago" in response.text or "just now" in response.text

    async def test_pluralize_in_rendered_page(self, example_app) -> None:
        """The pluralize filter renders correct singular/plural forms."""
        async with TestClient(example_app) as client:
            response = await client.get("/")
            # Seed stories have various counts
            assert "point" in response.text
            assert "comment" in response.text
