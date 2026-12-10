"""SSE and Suspense routes for loading and streaming state."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("httpx")

from chirp import App
from chirp.ai.events import DoneEvent, StatusEvent, TokenEvent
from chirp.ai.streaming import stream_events_to_fragments
from chirp.config import AppConfig
from chirp.realtime.events import EventStream
from chirp.templating.returns import Suspense
from chirp.testing import TestClient

pytestmark = pytest.mark.issue(1106)

_CHAT = """\
{% from "chirp/status.html" import stream_status %}
{% block status %}
{{ stream_status(status, retry_action="/ask", retry_target="#status") }}
{% end %}
{% block answer %}
<span class="answer">{{ text }}</span>
{% end %}
"""

_REPORT = """\
<html><body>
{% from "chirp/status.html" import pending_region %}
<div id="report">
{% block report %}
{% if report is deferred %}
{{ pending_region("Building the report") }}
{% else %}
<p>{{ report }}</p>
{% end %}
{% end %}
</div>
</body></html>
"""


def _openai_body() -> bytes:
    lines = [
        'data: {"choices":[{"delta":{"reasoning_content":"secret-reasoning"}}]}',
        'data: {"choices":[{"delta":{"content":"Hello"}}]}',
        'data: {"choices":[{"delta":{"content":" there"}}]}',
        "data: [DONE]",
    ]
    return "\n".join(lines).encode()


def _install_mock_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        return httpx.Response(200, content=_openai_body())

    transport = httpx.MockTransport(handler)
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)


@pytest.mark.parametrize(
    ("version", "htmx4"),
    [
        ("2.0.10", False),
        ("4.0.2", True),
    ],
)
async def test_status_fragments_use_the_existing_event_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    htmx4: bool,
) -> None:
    from chirp.ai.llm import LLM

    _install_mock_transport(monkeypatch)
    (tmp_path / "chat.html").write_text(_CHAT, encoding="utf-8")
    app = App(config=AppConfig(template_dir=tmp_path, htmx=True, htmx_version=version))
    llm = LLM("openai:gpt-4o", api_key="sk-test")

    @app.route("/stream")
    def stream() -> EventStream:
        return EventStream(
            stream_events_to_fragments(
                llm.stream_events("Hi"),
                "chat.html",
                "answer",
                status_block="status",
            )
        )

    async with TestClient(app) as client:
        if htmx4:
            result = await client.sse("/stream", request_type="partial", max_events=20)
        else:
            result = await client.sse("/stream", max_events=20)

    assert result.status == 200
    assert result.headers.get("content-type") == "text/event-stream"
    names = {event.event for event in result.events}
    assert "chirp-status" not in names
    if htmx4:
        assert names == {None}
        status = [event.data for event in result.events if 'hx-target="#status"' in event.data]
        answers = [event.data for event in result.events if 'class="answer"' in event.data]
        assert status
        assert all(event.event is None for event in result.events)
        assert all(item.startswith('<hx-partial hx-target="#status"') for item in status)
    else:
        assert names <= {"status", None}
        status = [event.data for event in result.events if event.event == "status"]
        answers = [event.data for event in result.events if event.event is None]
        assert status
        assert all("hx-partial" not in item for item in status)

    status_html = "\n".join(status)
    answer_html = "\n".join(answers)
    assert 'aria-live="polite"' in status_html
    assert "Queued" in status_html
    assert "Loading" in status_html
    assert "Thinking secret-reasoning" in status_html
    assert "Responding" in status_html
    assert 'role="alert"' not in status_html
    assert 'data-chirp-phase="done"' in status_html
    assert 'hx-post="/ask"' in status_html
    assert "Hello there" in answer_html
    assert "secret-reasoning" not in answer_html
    assert "hx-sse" not in status_html
    assert "sse-connect" not in status_html


async def test_suspense_route_shows_pending_region_then_the_result(tmp_path: Path) -> None:
    (tmp_path / "report.html").write_text(_REPORT, encoding="utf-8")
    app = App(config=AppConfig(template_dir=tmp_path))

    async def build_report() -> str:
        return "quarterly-total"

    @app.route("/report")
    def report() -> Suspense:
        return Suspense("report.html", report=build_report())

    async with TestClient(app) as client:
        response = await client.get("/report")

    assert response.status == 200
    shell, marker, swap = response.text.partition('<template id="_chirp_d_report">')
    assert marker
    assert "Building the report" in shell
    assert "htmx-indicator" in shell
    assert 'aria-live="polite"' in shell
    assert "quarterly-total" not in shell
    assert "quarterly-total" in swap
    assert "Building the report" not in swap


async def test_fragment_path_accepts_a_hand_built_event_stream() -> None:
    """Status HTML stays on Fragment yields. No new SSE event type is required."""

    async def events() -> AsyncIterator[object]:
        yield StatusEvent(phase="loading", detail="llama3.2")
        yield TokenEvent("ready")
        yield DoneEvent(tokens_out=1)

    fragments = [
        fragment
        async for fragment in stream_events_to_fragments(
            events(),
            "chat.html",
            "answer",
            status_block="status",
        )
    ]
    assert [fragment.block_name for fragment in fragments] == [
        "status",
        "answer",
        "answer",
        "status",
    ]
    assert fragments[0].context["status"]["phase"] == "loading"
    assert fragments[-1].context["status"]["phase"] == "done"
