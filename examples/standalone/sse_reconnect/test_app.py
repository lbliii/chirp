"""Exercise app-owned cursor recovery using the managed htmx 4 SSE dialect."""

from chirp.testing import TestClient, assert_sse_wired


class TestFeedPage:
    async def test_index_renders_page(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")

        assert response.status == 200
        assert "<h1>Deploy Feed</h1>" in response.text
        assert 'data-chirp-htmx-version="4.0.2"' in response.text
        assert 'hx-sse:connect="/events"' in response.text
        assert 'hx-sse:close="close"' in response.text
        assert 'hx-target="#deploy-feed"' in response.text
        assert 'hx-swap="beforeend"' in response.text
        assert 'id="deploy-feed"' in response.text


class TestFreshConnection:
    async def test_fresh_connection_replays_full_log(self, example_app) -> None:
        async with TestClient(example_app) as client:
            result = await client.sse("/events", request_type="partial")

        assert result.status == 200
        assert [(e.event, e.id) for e in result.events] == [
            (None, "1"),
            (None, "2"),
            (None, "3"),
            (None, "4"),
            (None, "5"),
            ("close", None),
        ]

    async def test_events_carry_rendered_html(self, example_app) -> None:
        async with TestClient(example_app) as client:
            result = await client.sse("/events", request_type="partial")

        assert '<div class="deploy-event" data-event-id="1">' in result.events[0].data
        assert "<strong>Deploy queued</strong>" in result.events[0].data


class TestReconnectRecovery:
    async def test_reconnect_replays_only_missed_events(self, example_app) -> None:
        async with TestClient(example_app) as client:
            first = await client.sse("/events", request_type="partial", max_events=2)
            # The test transport can observe a close frame during disconnect cleanup.
            ids = [e.id for e in first.events if e.event is None]
            assert ids == ["1", "2"]
            last_id = ids[-1]
            assert last_id is not None

            reconnect = await client.sse(
                "/events",
                request_type="partial",
                headers={"Last-Event-ID": last_id},
            )

        assert [(e.event, e.id) for e in reconnect.events] == [
            (None, "3"),
            (None, "4"),
            (None, "5"),
            ("close", None),
        ]

    async def test_reconnect_at_end_replays_nothing(self, example_app) -> None:
        async with TestClient(example_app) as client:
            reconnect = await client.sse(
                "/events",
                request_type="partial",
                headers={"Last-Event-ID": "5"},
            )

        assert [(e.event, e.id) for e in reconnect.events] == [("close", None)]

    async def test_garbage_last_event_id_starts_from_beginning(self, example_app) -> None:
        async with TestClient(example_app) as client:
            result = await client.sse(
                "/events",
                request_type="partial",
                headers={"Last-Event-ID": "not-a-number"},
            )

        assert [(e.event, e.id) for e in result.events] == [
            (None, "1"),
            (None, "2"),
            (None, "3"),
            (None, "4"),
            (None, "5"),
            ("close", None),
        ]


class TestWiring:
    async def test_wiring(self, example_app) -> None:
        async with TestClient(example_app) as client:
            await assert_sse_wired(client, "/", "/events", max_events=10)
