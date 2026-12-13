"""Integration tests for SSE through the full App → ASGI → handle_sse pipeline.

These tests exercise the complete SSE lifecycle: route handler returns
EventStream, content negotiation wraps it in SSEResponse, the ASGI handler
dispatches to handle_sse(), and the TestClient collects structured events.
"""

import asyncio
import json
import re
from pathlib import Path
from typing import Literal

import pytest

from chirp import App, Request
from chirp.app.htmx_manifest import HTMX4_PREVIEW_VERSION
from chirp.config import AppConfig
from chirp.middleware.csp_nonce import get_csp_nonce
from chirp.middleware.layout_debug import set_layout_debug_metadata
from chirp.realtime.events import EventStream, SSEEvent
from chirp.templating.returns import Fragment
from chirp.testing import TestClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _app(**overrides: object) -> App:
    """Build an app wired to the test templates directory."""
    cfg = AppConfig(template_dir=TEMPLATES_DIR, **overrides)
    return App(config=cfg)


# ---------------------------------------------------------------------------
# Basic event streaming
# ---------------------------------------------------------------------------


class TestBasicSSEStreaming:
    """String events through the full pipeline."""

    async def test_string_events(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "alpha"
                yield "beta"
                yield "gamma"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=3)

        assert result.status == 200
        assert result.headers.get("content-type") == "text/event-stream"
        assert result.headers.get("cache-control") == "no-cache"
        assert len(result.events) == 3
        assert result.events[0].data == "alpha"
        assert result.events[1].data == "beta"
        assert result.events[2].data == "gamma"

    async def test_debug_metadata_leaves_event_stream_headers_alone(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        app = App(AppConfig(template_dir=tmp_path, debug=True))

        @app.route("/events", referenced=True)
        def events(request: Request):
            set_layout_debug_metadata(request, "docs", "docs", "full")

            async def gen():
                yield "updated"

            return EventStream(gen())

        @app.route("/docs")
        def docs(request: Request):
            set_layout_debug_metadata(request, "docs", "docs", "full")
            return "ready"

        async with TestClient(app) as client:
            for _ in range(2):
                result = await client.sse("/events", max_events=1)
                assert result.status == 200
                assert result.headers["content-type"] == "text/event-stream"
                assert result.headers["cache-control"] == "no-cache"
                assert "x-chirp-layout-chain" not in result.headers
                assert result.events[0].data == "updated"
            page = await client.get("/docs")

        assert "SSEResponse.with_header" not in caplog.text
        assert ("x-chirp-layout-chain", "docs") in [(k.lower(), v) for k, v in page.headers]

    async def test_finite_generator_closes_cleanly(self) -> None:
        """When the generator is exhausted, the stream closes without error."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "only-one"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=10)

        # Only 1 event yielded despite max_events=10
        assert len(result.events) == 1
        assert result.events[0].data == "only-one"

    async def test_default_event_type(self) -> None:
        """EventStream.event_type is applied to all string events."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "hello"

            return EventStream(gen(), event_type="update")

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        assert result.events[0].event == "update"
        assert result.events[0].data == "hello"

    async def test_configured_retry_metadata_event(self) -> None:
        app = App(config=AppConfig(sse_retry_ms=900))

        @app.route("/events")
        def events():
            async def gen():
                yield "payload"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=2)

        assert len(result.events) == 2
        assert result.events[0].event == "chirp:sse:meta"
        assert result.events[0].retry == 900
        assert result.events[1].data == "payload"

    async def test_configured_close_event(self) -> None:
        app = App(config=AppConfig(sse_close_event="done"))

        @app.route("/events")
        def events():
            async def gen():
                yield "payload"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=2)

        assert len(result.events) == 2
        assert result.events[0].data == "payload"
        assert result.events[1].event == "done"


# ---------------------------------------------------------------------------
# SSEEvent passthrough
# ---------------------------------------------------------------------------


class TestSSEEventPassthrough:
    """Yielding SSEEvent objects preserves all fields."""

    async def test_sse_event_with_all_fields(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield SSEEvent(data="payload", event="custom", id="42", retry=5000)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        evt = result.events[0]
        assert evt.data == "payload"
        assert evt.event == "custom"
        assert evt.id == "42"
        assert evt.retry == 5000

    async def test_sse_event_data_only(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield SSEEvent(data="simple")

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        assert result.events[0].data == "simple"
        assert result.events[0].event is None

    async def test_multiline_data(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield SSEEvent(data="line1\nline2\nline3")

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        assert result.events[0].data == "line1\nline2\nline3"

    def test_event_name_rejects_line_injection(self) -> None:
        with pytest.raises(ValueError, match="event must not contain"):
            SSEEvent(data="payload", event="update\nid: injected")

    def test_id_rejects_line_injection(self) -> None:
        with pytest.raises(ValueError, match="id must not contain"):
            SSEEvent(data="payload", id="1\nevent: injected")

    def test_retry_rejects_negative_values(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            SSEEvent(data="payload", retry=-1)


class TestSSEReconnectReplay:
    async def test_last_event_id_replays_only_missed_product_events(self) -> None:
        app = App()
        stored_events = (
            SSEEvent(data="post-1", event="post", id="1"),
            SSEEvent(data="post-2", event="post", id="2"),
            SSEEvent(data="post-3", event="post", id="3"),
            SSEEvent(data="post-4", event="post", id="4"),
        )

        @app.route("/events")
        def events(request):
            last_id = request.headers.get("last-event-id")
            last_seen = int(last_id) if last_id is not None else 0

            async def gen():
                for event in stored_events:
                    if int(event.id or "0") > last_seen:
                        yield event

            return EventStream(gen())

        async with TestClient(app) as client:
            first = await client.sse("/events", max_events=2)
            reconnect = await client.sse(
                "/events",
                headers={"Last-Event-ID": first.events[-1].id or ""},
                max_events=10,
            )
            fresh_tab = await client.sse("/events", max_events=4)

        assert [event.id for event in first.events] == ["1", "2"]
        assert [event.id for event in reconnect.events] == ["3", "4"]
        assert [event.id for event in fresh_tab.events] == ["1", "2", "3", "4"]


# ---------------------------------------------------------------------------
# Dict / JSON events
# ---------------------------------------------------------------------------


class TestDictEvents:
    """Dicts are JSON-serialized as SSE data."""

    async def test_dict_event(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield {"user": "alice", "action": "login"}

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        parsed = json.loads(result.events[0].data)
        assert parsed == {"user": "alice", "action": "login"}


# ---------------------------------------------------------------------------
# Fragment rendering in SSE
# ---------------------------------------------------------------------------


class TestFragmentSSE:
    """Fragment objects are rendered via kida and sent on the message channel."""

    async def test_fragment_event(self) -> None:
        app = _app()

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("search.html", "results_list", results=["x", "y"])

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        evt = result.events[0]
        assert evt.event is None
        assert '<div id="results">' in evt.data
        assert "x" in evt.data
        assert "y" in evt.data

    async def test_targeted_fragment_uses_target_as_event_name(self) -> None:
        """Fragment with target= uses the target as the SSE event name."""
        app = _app()

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("dashboard.html", "stats", target="stats", stats=["a", "b"])

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        evt = result.events[0]
        assert evt.event == "stats"
        assert "a" in evt.data
        assert "b" in evt.data

    async def test_targeted_fragment_no_oob_wrapper(self) -> None:
        """Targeted Fragment must NOT be wrapped in hx-swap-oob div.

        Regression: OOB wrapping destroys sse-swap attributes on the target
        element after the first SSE update, breaking all subsequent updates.
        The sse-swap mechanism matches on event name alone — no OOB needed.
        """
        app = _app()

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("dashboard.html", "stats", target="stats", stats=["x"])

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        evt = result.events[0]
        assert "hx-swap-oob" not in evt.data

    @pytest.mark.issue(553)
    async def test_htmx4_targeted_fragment_uses_unnamed_partial_envelope(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment(
                    "dashboard.html",
                    "stats",
                    target="stats",
                    swap="beforeend",
                    stats=["a", "b"],
                )

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", request_type="partial", max_events=1)

        event = result.events[0]
        assert result.headers["vary"] == "Accept, HX-Request-Type"
        assert event.event is None
        assert event.data.startswith('<hx-partial hx-target="#stats" hx-swap="beforeend">')
        assert event.data.endswith("</hx-partial>")
        assert "a" in event.data
        assert "b" in event.data

    @pytest.mark.issue(553)
    async def test_htmx4_unnamed_fragment_uses_normal_html_swap_frame(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("search.html", "results_list", results=["x"])

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", request_type="partial", max_events=1)

        event = result.events[0]
        assert event.event is None
        assert event.data.startswith('<div id="results">')
        assert "hx-partial" not in event.data

    @pytest.mark.issue(553)
    async def test_preview_generic_client_keeps_legacy_fragment_wire(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("dashboard.html", "stats", target="stats", stats=["x"])

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        event = result.events[0]
        assert result.headers["vary"] == "Accept, HX-Request-Type"
        assert event.event == "stats"
        assert "hx-partial" not in event.data

    @pytest.mark.issue(553)
    async def test_htmx4_named_sse_event_remains_a_named_dom_event(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield SSEEvent(data="payload", event="notification", id="42")

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", request_type="partial", max_events=1)

        assert result.events == (SSEEvent(data="payload", event="notification", id="42"),)

    @pytest.mark.issue(553)
    async def test_htmx4_rejects_unsafe_partial_target_without_empty_swap(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment(
                    "dashboard.html",
                    "stats",
                    target="stats panel",
                    stats=["x"],
                )

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", request_type="partial", max_events=1)

        assert len(result.events) == 1
        assert result.events[0].event == "error"
        assert result.events[0].data == "Event rendering failed"

    @pytest.mark.issue(553)
    async def test_htmx4_rejects_empty_rendered_fragment_without_empty_swap(self) -> None:
        app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("base.html", "content", target="stats")

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", request_type="partial", max_events=1)

        assert result.events == (SSEEvent(data="Event rendering failed", event="error"),)

    @pytest.mark.issue(553)
    async def test_simultaneous_legacy_and_htmx4_connections_keep_dialects_isolated(
        self,
    ) -> None:
        legacy_app = _app(htmx=True, htmx_version="2.0.10")
        preview_app = _app(htmx=True, htmx_version=HTMX4_PREVIEW_VERSION)

        def register(app: App) -> None:
            @app.route("/events")
            def events():
                async def gen():
                    yield Fragment(
                        "dashboard.html",
                        "stats",
                        target="stats",
                        stats=["x"],
                    )

                return EventStream(gen())

        register(legacy_app)
        register(preview_app)

        async def collect(
            app: App,
            *,
            request_type: Literal["full", "partial"] | None,
        ):
            async with TestClient(app) as client:
                return await client.sse(
                    "/events",
                    request_type=request_type,
                    max_events=1,
                )

        legacy, preview = await asyncio.gather(
            collect(legacy_app, request_type=None),
            collect(preview_app, request_type="partial"),
        )

        assert legacy.events[0].event == "stats"
        assert "hx-partial" not in legacy.events[0].data
        assert preview.events[0].event is None
        assert preview.events[0].data.startswith('<hx-partial hx-target="#stats">')


# ---------------------------------------------------------------------------
# Disconnect handling
# ---------------------------------------------------------------------------


class TestSSEDisconnect:
    """Client disconnect terminates the stream cleanly."""

    async def test_disconnect_during_pending_anext_no_warnings(
        self,
        recwarn,
    ) -> None:
        """Disconnect while __anext__ is pending must not leak StopAsyncIteration.

        Previously, the pending_next task cleanup was inside the try block and
        skipped when CancelledError jumped to the except handler. The orphaned
        task's StopAsyncIteration went unretrieved, producing a noisy warning.
        """
        import asyncio
        import warnings

        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "first"
                # Block long enough for the client to disconnect
                await asyncio.sleep(10)
                yield "never-sent"

            return EventStream(gen())

        # Capture warnings at runtime
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            async with TestClient(app) as client:
                result = await client.sse("/events", disconnect_after=0.15)

        assert len(result.events) >= 1
        assert result.events[0].data == "first"

        # No StopAsyncIteration warnings should have been logged
        stop_warnings = [w for w in caught if "StopAsyncIteration" in str(w.message)]
        assert stop_warnings == [], f"Unexpected StopAsyncIteration warnings: {stop_warnings}"

    async def test_asgi_request_cancellation_drains_sse_tasks(self) -> None:
        app = App()
        generator_started = asyncio.Event()
        generator_finished = asyncio.Event()
        receive_started = asyncio.Event()
        receive_finished = asyncio.Event()
        release = asyncio.Event()

        @app.route("/events")
        def events():
            async def gen():
                yield "first"
                try:
                    generator_started.set()
                    await release.wait()
                finally:
                    await asyncio.sleep(0)
                    generator_finished.set()

            return EventStream(gen())

        async def receive():
            receive_started.set()
            try:
                await release.wait()
                return {"type": "http.disconnect"}
            finally:
                await asyncio.sleep(0)
                receive_finished.set()

        async def send(message):
            pass

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/events",
            "headers": [(b"accept", b"text/event-stream"), (b"host", b"localhost")],
            "query_string": b"",
        }
        async with TestClient(app), asyncio.timeout(2):
            app_task = asyncio.create_task(app(scope, receive, send))
            try:
                await generator_started.wait()
                await receive_started.wait()
                app_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await app_task

                assert generator_finished.is_set()
                assert receive_finished.is_set()
            finally:
                # Let an implementation with leaked tasks exit cleanly after failure.
                release.set()
                await generator_finished.wait()
                await receive_finished.wait()

    async def test_disconnect_after_n_events(self) -> None:
        """Infinite generator, but client disconnects after 3 events."""
        app = App()
        yielded_count = 0

        @app.route("/events")
        def events():
            async def gen():
                nonlocal yielded_count
                counter = 0
                while True:
                    counter += 1
                    yielded_count = counter
                    yield f"event-{counter}"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=3)

        assert len(result.events) == 3
        assert result.events[0].data == "event-1"
        assert result.events[1].data == "event-2"
        assert result.events[2].data == "event-3"

    async def test_disconnect_after_timeout(self) -> None:
        """Slow generator, disconnect after a short timeout."""
        app = App()

        @app.route("/events")
        def events():
            import asyncio

            async def gen():
                counter = 0
                while True:
                    counter += 1
                    yield f"tick-{counter}"
                    await asyncio.sleep(0.05)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", disconnect_after=0.2)

        # Should have collected some events in ~0.2s at 50ms intervals
        assert len(result.events) >= 1
        assert result.events[0].data == "tick-1"


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------


class TestSSEHeartbeat:
    """Heartbeat comments are sent on idle and counted."""

    @pytest.mark.slow
    async def test_heartbeat_on_slow_generator(self) -> None:
        """With a short heartbeat interval, heartbeats arrive between events."""
        app = App()

        @app.route("/events")
        def events():
            import asyncio

            async def gen():
                await asyncio.sleep(2.5)
                yield "done"

            return EventStream(gen(), heartbeat_interval=1.0)

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        assert result.events[0].data == "done"
        # With 2.5s sleep and 1.0s heartbeat, expect ~2 heartbeats
        assert result.heartbeats >= 1


# ---------------------------------------------------------------------------
# Error in generator
# ---------------------------------------------------------------------------


class TestSSEGeneratorError:
    """Generator errors close the stream gracefully."""

    async def test_generator_raises_after_events(self) -> None:
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "ok-1"
                yield "ok-2"
                msg = "generator failed"
                raise RuntimeError(msg)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=10)

        # Should have collected the events before the error
        assert len(result.events) >= 2
        assert result.events[0].data == "ok-1"
        assert result.events[1].data == "ok-2"

    async def test_generator_error_sends_error_event(self) -> None:
        """SSE error event is sent when the generator raises."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "before"
                msg = "boom"
                raise RuntimeError(msg)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=10, disconnect_after=2.0)

        # Find the error event among collected events
        error_events = [e for e in result.events if e.event == "error"]
        assert len(error_events) >= 1
        assert "Internal server error" in error_events[0].data

    async def test_generator_error_logs_exception(self, caplog) -> None:
        """SSE generator errors are logged via logger.exception()."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "before"
                msg = "sse log test"
                raise RuntimeError(msg)

            return EventStream(gen())

        with caplog.at_level("ERROR", logger="chirp.server"):
            async with TestClient(app) as client:
                await client.sse("/events", max_events=10, disconnect_after=2.0)

        # log_error() formats with compact traceback including error type
        assert any("RuntimeError" in r.message for r in caplog.records)

    async def test_debug_mode_error_includes_traceback(self) -> None:
        """Debug mode SSE error events include the full traceback."""
        app = App(config=AppConfig(debug=True))

        @app.route("/events")
        def events():
            async def gen():
                yield "before-error"
                msg = "debug sse error"
                raise RuntimeError(msg)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=10, disconnect_after=2.0)

        error_events = [e for e in result.events if e.event == "error"]
        assert len(error_events) >= 1
        # Debug mode includes the traceback with "RuntimeError" and the message
        assert "RuntimeError" in error_events[0].data
        assert "debug sse error" in error_events[0].data


# ---------------------------------------------------------------------------
# Per-event error boundary (block-level fault isolation)
# ---------------------------------------------------------------------------


class TestSSEPerEventErrorBoundary:
    """A single Fragment render failure should not kill the stream."""

    async def test_bad_fragment_sends_error_in_production(self) -> None:
        """In production mode, a bad Fragment sends an error event (not silently skipped)."""
        app = _app(debug=False)

        @app.route("/events")
        def events():
            async def gen():
                yield "before"
                # Fragment with nonexistent template → render_fragment raises
                yield Fragment("nonexistent.html", "missing", target="broken")
                yield "after"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=3, disconnect_after=2.0)

        data_values = [e.data for e in result.events]
        assert "before" in data_values
        assert "after" in data_values
        # Error event sent so clients know an event was lost
        error_events = [e for e in result.events if e.event == "error"]
        assert len(error_events) == 1
        assert "rendering failed" in error_events[0].data.lower()

    async def test_bad_fragment_sends_targeted_error_in_debug(self) -> None:
        """In debug mode, error HTML replaces the specific block."""
        app = _app(debug=True, skip_contract_checks=True)

        @app.route("/submit", methods=["POST"])
        def submit():
            return "ok"

        # Stub routes to satisfy chirp check scanning boundary/chirpui_index.html
        @app.route("/chat", methods=["POST"])
        def chat():
            return "ok"

        @app.route("/stream")
        def stream():
            return "ok"

        @app.route("/events")
        def events():
            async def gen():
                yield "before"
                yield Fragment("nonexistent.html", "missing", target="broken-block")
                yield "after"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=3, disconnect_after=2.0)

        data_values = [e.data for e in result.events]
        assert "before" in data_values
        assert "after" in data_values

        # The error event targets the specific block
        targeted_errors = [e for e in result.events if e.event == "broken-block"]
        assert len(targeted_errors) == 1
        assert "chirp-block-error" in targeted_errors[0].data

    async def test_stream_continues_after_bad_fragment(self) -> None:
        """Multiple good events after a bad fragment all arrive."""
        app = _app(debug=False)

        @app.route("/events")
        def events():
            async def gen():
                yield "ok-1"
                yield Fragment("nonexistent.html", "bad", target="x")
                yield "ok-2"
                yield "ok-3"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=4, disconnect_after=2.0)

        data_values = [e.data for e in result.events]
        assert "ok-1" in data_values
        assert "ok-2" in data_values
        assert "ok-3" in data_values

    async def test_bad_fragment_is_logged(self, caplog) -> None:
        """Per-event rendering errors are logged."""
        app = _app(debug=False)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("nonexistent.html", "bad", target="x")
                yield "done"

            return EventStream(gen())

        with caplog.at_level("ERROR"):
            async with TestClient(app) as client:
                await client.sse("/events", max_events=2, disconnect_after=2.0)

        # log_error() should have been called for the rendering failure
        assert any("nonexistent" in r.message.lower() for r in caplog.records)


# ---------------------------------------------------------------------------
# _format_error_event unit tests
# ---------------------------------------------------------------------------


class TestFormatErrorEvent:
    """Unit tests for the _format_error_event helper."""

    def test_fragment_with_target_produces_targeted_event(self) -> None:
        from chirp.realtime.sse import _format_error_event

        frag = Fragment("tpl.html", "sidebar", target="sidebar-update")
        exc = ValueError("bad data")

        result = _format_error_event(frag, exc)

        assert "event: sidebar-update" in result
        assert "chirp-block-error" in result
        assert "ValueError" in result
        assert "bad data" in result

    @pytest.mark.issue(553)
    def test_htmx4_fragment_error_produces_unnamed_targeted_partial(self) -> None:
        from chirp.realtime.sse import _format_error_event

        result = _format_error_event(
            Fragment("tpl.html", "sidebar", target="sidebar"),
            ValueError("bad data"),
            dialect="htmx4",
        )

        assert "event:" not in result
        assert '<hx-partial hx-target="#sidebar">' in result
        assert "chirp-block-error" in result

    @pytest.mark.issue(553)
    def test_htmx4_unsafe_fragment_error_stays_generic_named_error(self) -> None:
        from chirp.realtime.sse import _format_error_event

        result = _format_error_event(
            Fragment("tpl.html", "sidebar", target="sidebar panel"),
            ValueError("bad data"),
            dialect="htmx4",
        )

        assert "event: error" in result
        assert "event: sidebar panel" not in result

    def test_non_fragment_produces_generic_error_event(self) -> None:
        from chirp.realtime.sse import _format_error_event

        exc = RuntimeError("something broke")

        result = _format_error_event("not-a-fragment", exc)

        assert "event: error" in result
        assert "RuntimeError" in result
        assert "something broke" in result

    def test_fragment_without_target_produces_generic_error_event(self) -> None:
        from chirp.realtime.sse import _format_error_event

        frag = Fragment("tpl.html", "block")  # No target
        exc = TypeError("missing arg")

        result = _format_error_event(frag, exc)

        assert "event: error" in result

    def test_error_html_escapes_exception_message(self) -> None:
        from chirp.realtime.sse import _format_error_event

        frag = Fragment("tpl.html", "block", target="x")
        exc = ValueError('<script>alert("xss")</script>')

        result = _format_error_event(frag, exc)

        assert "<script>" not in result
        assert "&lt;script&gt;" in result


# ---------------------------------------------------------------------------
# OTel / ContextVar propagation (#429)
# ---------------------------------------------------------------------------


class TestSSETraceContext:
    """EventStream generators must inherit connect-time contextvars."""

    @pytest.mark.issue(429)
    async def test_eventstream_generator_inherits_captured_context(self) -> None:
        import contextvars

        probe: contextvars.ContextVar[str | None] = contextvars.ContextVar(
            "sse_probe",
            default=None,
        )
        seen: list[str | None] = []

        app = App()

        @app.route("/events")
        def events():
            probe.set("connected")

            async def gen():
                seen.append(probe.get())
                yield "payload"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert result.events[0].data == "payload"
        assert seen == ["connected"]

    @pytest.mark.issue(429)
    async def test_eventstream_generator_sees_otel_span(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: OTel span context captured at connect time reaches the generator."""
        import contextvars
        import sys
        import types

        from chirp.logging import _current_trace_context

        fake_trace_id = 0x0AF7651916CD43DD8448EB211C80319C
        fake_span_id = 0xB7AD6B7169203331
        trace_id_hex = "0af7651916cd43dd8448eb211c80319c"
        span_id_hex = "b7ad6b7169203331"

        class _SpanContext:
            trace_id = fake_trace_id
            span_id = fake_span_id
            is_valid = True

        class _Span:
            def get_span_context(self) -> _SpanContext:
                return _SpanContext()

        class _InvalidSpanContext:
            is_valid = False

        class _NoopSpan:
            def get_span_context(self) -> _InvalidSpanContext:
                return _InvalidSpanContext()

        active_span: contextvars.ContextVar[_Span | None] = contextvars.ContextVar(
            "fake_otel_active_span",
            default=None,
        )

        trace_mod = types.ModuleType("opentelemetry.trace")
        trace_mod.get_current_span = lambda: active_span.get() or _NoopSpan()  # type: ignore[attr-defined]
        trace_mod.format_trace_id = lambda tid: format(tid, "032x")  # type: ignore[attr-defined]
        trace_mod.format_span_id = lambda sid: format(sid, "016x")  # type: ignore[attr-defined]

        otel_pkg = types.ModuleType("opentelemetry")
        otel_pkg.trace = trace_mod  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "opentelemetry", otel_pkg)
        monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace_mod)

        seen: list[tuple[str, str] | None] = []
        app = App()

        @app.route("/events")
        def events():
            active_span.set(_Span())

            async def gen():
                seen.append(_current_trace_context())
                yield "payload"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert result.events[0].data == "payload"
        assert seen == [(trace_id_hex, span_id_hex)]


# ---------------------------------------------------------------------------
# CORS posture (#146): SSE defaults to same-origin, never a hardcoded `*`
# ---------------------------------------------------------------------------


class TestSSECors:
    """SSE must not emit a wildcard CORS header that bypasses the CORS posture."""

    async def test_default_is_same_origin_no_acao_header(self) -> None:
        """By default, no Access-Control-Allow-Origin header is emitted."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "alpha"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        header_names = {k.lower() for k in result.headers}
        assert "access-control-allow-origin" not in header_names

    async def test_explicit_allow_origin_opt_in(self) -> None:
        """allow_origin opts into a specific cross-origin policy + Vary: Origin."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "alpha"

            return EventStream(gen(), allow_origin="https://app.example.com")

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert result.headers.get("access-control-allow-origin") == "https://app.example.com"
        assert result.headers.get("vary") == "Origin"

    async def test_no_wildcard_origin_anywhere(self) -> None:
        """Regression: the framework never emits a hardcoded `*` for SSE."""
        app = App()

        @app.route("/events")
        def events():
            async def gen():
                yield "alpha"

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert result.headers.get("access-control-allow-origin") != "*"


# ---------------------------------------------------------------------------
# CSP nonce carried across the SSE drain (#194, epic #146)
# ---------------------------------------------------------------------------

# Matches the nonce attribute on a framework-emitted inline <script>.
_NONCE_SCRIPT = re.compile(r'<script nonce="([^"]*)"')


class TestSSECspNonce:
    """A framework inline script emitted inside an SSE Fragment must carry the
    live request nonce.

    Regression: ``CSPNonceMiddleware`` resets its nonce ``ContextVar`` in a
    ``finally`` the instant the handler returns — *before* ``handle_sse`` drains
    the stream — so ``csp_nonce()`` (the source for ``<script nonce="...">``)
    rendered empty for every yielded Fragment. ``handle_sse`` now re-establishes
    the nonce captured at negotiation time for the stream's whole lifetime.
    """

    async def test_sse_fragment_inline_script_is_nonced(self) -> None:
        """An inline script in an SSE Fragment carries the live request nonce."""
        app = _app(csp_nonce_enabled=True)
        captured: list[str] = []

        @app.route("/events")
        def events():
            # The handler runs while the nonce var is still live (inside the
            # middleware scope), so capture the request's actual nonce here to
            # assert the streamed script carries the *same* value, not just a
            # non-empty one.
            captured.append(get_csp_nonce())

            async def gen():
                yield Fragment("sse_nonce.html", "ticker", target="ticker", tick=1)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=1)

        assert len(result.events) == 1
        match = _NONCE_SCRIPT.search(result.events[0].data)
        assert match is not None, f"no nonced <script> in: {result.events[0].data!r}"
        streamed_nonce = match.group(1)
        # The streamed nonce is non-empty (the var was live at render time) and
        # equals the request's actual nonce (not some stale/other value).
        assert streamed_nonce
        assert streamed_nonce == captured[0]

    async def test_sse_nonce_stable_for_stream_lifetime(self) -> None:
        """A long-lived stream keeps the same nonce across sequential events."""
        app = _app(csp_nonce_enabled=True)

        @app.route("/events")
        def events():
            async def gen():
                yield Fragment("sse_nonce.html", "ticker", target="ticker", tick=1)
                yield Fragment("sse_nonce.html", "ticker", target="ticker", tick=2)

            return EventStream(gen())

        async with TestClient(app) as client:
            result = await client.sse("/events", max_events=2)

        assert len(result.events) == 2
        nonces = []
        for evt in result.events:
            match = _NONCE_SCRIPT.search(evt.data)
            assert match is not None, f"no nonced <script> in: {evt.data!r}"
            nonces.append(match.group(1))
        assert all(nonces), "every event's script must carry a non-empty nonce"
        # Both events on one connection share the same per-request nonce.
        assert nonces[0] == nonces[1]
