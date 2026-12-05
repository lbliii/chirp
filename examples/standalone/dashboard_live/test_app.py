"""Tests for the dashboard_live example — chirp.data showcase.

The index route uses Suspense, so the initial shell streams immediately
(with skeleton placeholders), then OOB swaps deliver the real data.
The TestClient collects all streaming chunks into response.text.
"""

from chirp.testing import TestClient


class TestDashboardPage:
    """GET / renders the full dashboard with live data from the database."""

    async def test_index_returns_200(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200

    async def test_index_contains_title(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert "Live Sales Dashboard" in response.text

    async def test_index_renders_stats_bar(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'id="stats_bar"' in response.text
            assert "Total Orders" in response.text
            assert "Revenue" in response.text
            assert "Pending" in response.text
            assert "Avg Order" in response.text

    async def test_index_renders_orders_table(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'id="orders"' in response.text
            assert "<th>#</th>" in response.text
            assert "<th>Customer</th>" in response.text
            assert "<th>Product</th>" in response.text

    async def test_index_has_seeded_data(self, example_app) -> None:
        """The on_startup hook seeds 12 orders — Suspense streams them via OOB."""
        async with TestClient(example_app) as client:
            response = await client.get("/")
            # Stats should show non-zero values from seeded data
            assert "Total Orders" in response.text
            # The orders table should have rows (seeded data via OOB swap)
            assert '<td class="amount">' in response.text

    async def test_index_contains_sse_connection(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'hx-sse:connect="/events"' in response.text
            assert response.text.count('data-chirp="htmx"') == 1
            assert "htmx.org@4.0.2" in response.text

    async def test_index_no_raw_template_tags(self, example_app) -> None:
        """Template is fully rendered — no Kida syntax leaks."""
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert "{{" not in response.text


class TestDashboardSSE:
    """Live order updates stream through SSE.

    The SSE generator sleeps 2-5 seconds between events, so we use
    timeout to bound the test duration rather than waiting for a
    fixed max_events count.
    """

    async def test_receives_events(self, example_app) -> None:
        """Events arrive within the timeout window."""
        async with TestClient(example_app) as client:
            result = await client.sse(
                "/events", max_events=2, timeout=8.0, headers={"HX-Request-Type": "partial"}
            )
        assert result.status == 200
        assert result.headers.get("content-type") == "text/event-stream"
        assert len(result.events) >= 1

    async def test_events_are_fragments(self, example_app) -> None:
        """SSE events are rendered HTML fragments, not raw templates."""
        async with TestClient(example_app) as client:
            result = await client.sse(
                "/events", max_events=2, timeout=8.0, headers={"HX-Request-Type": "partial"}
            )
        fragment_events = [e for e in result.events if (e.event or "message") == "message"]
        assert len(fragment_events) == 2
        order_data, stats_data = (event.data for event in fragment_events)
        assert '<hx-partial hx-target="#orders_table" hx-swap="outerHTML">' in order_data
        assert '<tbody id="orders">' in order_data
        assert '<hx-partial hx-target="#stats_bar" hx-swap="outerHTML">' in stats_data
        for evt in fragment_events:
            assert "{{" not in evt.data
