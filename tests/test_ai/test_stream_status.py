"""Status events, stall watches, and status fragments for LLM streams."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

pytest.importorskip("httpx")

from chirp.ai._providers import _StreamPart
from chirp.ai.errors import AIError
from chirp.ai.events import DoneEvent, ErrorEvent, StatusEvent, StreamWatch, TokenEvent
from chirp.ai.llm import LLM
from chirp.ai.streaming import stream_events_to_fragments
from chirp.templating.returns import Fragment

pytestmark = pytest.mark.issue(1106)


class ManualClock:
    """Advances on sleep without a wall-clock wait."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(0)
        self.now += seconds


def _install_mock_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[..., Any],
) -> None:
    import httpx

    transport = httpx.MockTransport(handler)
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)


def _openai_sse(deltas: list[dict[str, Any]]) -> bytes:
    lines = [f"data: {json.dumps({'choices': [{'delta': delta}]})}" for delta in deltas]
    lines.append("data: [DONE]")
    return "\n".join(lines).encode()


def _anthropic_sse(tokens: list[str]) -> bytes:
    lines = []
    for token in tokens:
        payload = {
            "type": "content_block_delta",
            "delta": {"type": "text_delta", "text": token},
        }
        lines.append(f"data: {json.dumps(payload)}")
    lines.append("data: [DONE]")
    return "\n".join(lines).encode()


async def _replay(events: list[object]) -> AsyncIterator[object]:
    for event in events:
        yield event


async def _drive(stream: AsyncIterator[object], found: list[object]) -> None:
    async for event in stream:
        # Keep events that were yielded before the stream raises.
        found.append(event)  # noqa: PERF401


class TestOpenAIStatusPhases:
    async def test_reasoning_is_status_and_thinking_token_never_answer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_openai_sse(
                    [
                        {"reasoning_content": "secret-reasoning"},
                        {"content": "Hello"},
                        {"content": " there"},
                    ]
                ),
            )

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("ollama:llama3.2", api_key="local")
        events = [event async for event in llm.stream_events("Hi")]

        assert [type(event).__name__ for event in events] == [
            "StatusEvent",
            "StatusEvent",
            "StatusEvent",
            "TokenEvent",
            "StatusEvent",
            "TokenEvent",
            "TokenEvent",
            "DoneEvent",
        ]
        statuses = [event for event in events if isinstance(event, StatusEvent)]
        assert [(event.phase, event.detail, event.elapsed_ms) for event in statuses] == [
            ("queued", None, None),
            ("loading", None, None),
            ("thinking", "secret-reasoning", None),
            ("streaming", None, None),
        ]
        # Reasoning is emitted both as a status and as a thinking token ...
        thinking_tokens = [
            event for event in events if isinstance(event, TokenEvent) and event.kind == "thinking"
        ]
        assert [event.text for event in thinking_tokens] == ["secret-reasoning"]
        # ... but never as answer text.
        tokens = [
            event.text
            for event in events
            if isinstance(event, TokenEvent) and event.kind == "content"
        ]
        assert tokens == ["Hello", " there"]
        assert "secret-reasoning" not in "".join(tokens)
        assert isinstance(events[-1], DoneEvent)

        answer = [token async for token in llm.stream("Hi")]
        assert answer == ["Hello", " there"]
        assert "secret-reasoning" not in "".join(answer)

    async def test_reasoning_field_is_thinking_when_reasoning_content_is_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_openai_sse([{"reasoning": "fallback-thought"}, {"content": "Answer"}]),
            )

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events = [event async for event in llm.stream_events("Hi")]
        thinking = [
            event
            for event in events
            if isinstance(event, StatusEvent) and event.phase == "thinking"
        ]
        assert len(thinking) == 1
        assert thinking[0].detail == "fallback-thought"
        assert [event.text for event in events if isinstance(event, TokenEvent)] == [
            "fallback-thought",
            "Answer",
        ]
        assert [
            event.text
            for event in events
            if isinstance(event, TokenEvent) and event.kind == "content"
        ] == ["Answer"]

    async def test_reasoning_content_wins_when_both_fields_are_set(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_openai_sse(
                    [
                        {
                            "reasoning_content": "primary-thought",
                            "reasoning": "ignored-thought",
                        },
                        {"content": "Answer"},
                    ]
                ),
            )

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events = [event async for event in llm.stream_events("Hi")]
        details = [
            event.detail
            for event in events
            if isinstance(event, StatusEvent) and event.phase == "thinking"
        ]
        assert details == ["primary-thought"]
        rendered = " ".join(
            event.detail or "" for event in events if isinstance(event, StatusEvent)
        )
        tokens = "".join(event.text for event in events if isinstance(event, TokenEvent))
        assert "ignored-thought" not in rendered
        assert "ignored-thought" not in tokens

    async def test_events_render_status_and_answer_fragments(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_openai_sse(
                    [
                        {"reasoning_content": "secret-reasoning"},
                        {"content": "Hello"},
                    ]
                ),
            )

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events = [event async for event in llm.stream_events("Hi")]
        fragments = [
            fragment
            async for fragment in stream_events_to_fragments(
                _replay(events),
                "chat.html",
                "answer",
                status_block="status",
            )
        ]
        assert all(isinstance(fragment, Fragment) for fragment in fragments)
        assert [fragment.block_name for fragment in fragments] == [
            "status",
            "status",
            "status",
            "status",
            "answer",
            "answer",
            "status",
        ]
        status_phases = [
            fragment.context["status"]["phase"]
            for fragment in fragments
            if fragment.block_name == "status"
        ]
        assert status_phases == ["queued", "loading", "thinking", "streaming", "done"]
        thinking = next(
            fragment
            for fragment in fragments
            if fragment.block_name == "status" and fragment.context["status"]["phase"] == "thinking"
        )
        assert thinking.context["status"] == {
            "phase": "thinking",
            "detail": "secret-reasoning",
            "elapsed_ms": None,
        }
        assert thinking.target == "status"
        answer = [fragment for fragment in fragments if fragment.block_name == "answer"]
        assert answer[0].context["text"] == "Hello"
        assert "secret-reasoning" not in answer[0].context["text"]
        assert answer[-1].context["streaming"] is False
        done = fragments[-1].context["status"]
        assert done == {"phase": "done", "detail": None, "elapsed_ms": None}

    async def test_without_status_block_status_events_are_ignored(self) -> None:
        async def events() -> AsyncIterator[object]:
            yield StatusEvent(phase="loading", detail="llama")
            yield TokenEvent("Hi")
            yield DoneEvent(tokens_out=1)

        fragments = [
            fragment
            async for fragment in stream_events_to_fragments(events(), "chat.html", "answer")
        ]
        assert [fragment.block_name for fragment in fragments] == ["answer", "answer"]
        assert fragments[0].target is None
        assert fragments[0].context == {"text": "Hi"}


class TestOtherProviders:
    async def test_anthropic_has_queued_and_streaming_without_loading(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=_anthropic_sse(["Hel", "lo"]))

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("anthropic:claude-sonnet-4-20250514", api_key="sk-test")
        events = [event async for event in llm.stream_events("Hi")]
        assert [type(event).__name__ for event in events] == [
            "StatusEvent",
            "StatusEvent",
            "TokenEvent",
            "TokenEvent",
            "DoneEvent",
        ]
        assert [event.phase for event in events if isinstance(event, StatusEvent)] == [
            "queued",
            "streaming",
        ]
        assert [event.text for event in events if isinstance(event, TokenEvent)] == ["Hel", "lo"]

    async def test_provider_error_beats_a_stall_watch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="overloaded")

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events: list[object] = []
        started = time.monotonic()
        with pytest.raises(AIError, match="503"):
            await asyncio.wait_for(
                _drive(llm.stream_events("Hi", watch=StreamWatch(stall_seconds=30)), events),
                timeout=2,
            )
        assert time.monotonic() - started < 2
        assert [type(event).__name__ for event in events] == ["StatusEvent", "ErrorEvent"]
        assert isinstance(events[1], ErrorEvent)
        assert "503" in str(events[1].error)

    async def test_provider_error_is_an_error_event(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="overloaded")

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events: list[object] = []
        with pytest.raises(AIError, match="503"):
            await _drive(llm.stream_events("Hi"), events)
        assert [type(event).__name__ for event in events] == ["StatusEvent", "ErrorEvent"]
        assert isinstance(events[0], StatusEvent)
        assert events[0].phase == "queued"
        assert isinstance(events[1], ErrorEvent)


class TestStreamWatch:
    def test_rejects_inverted_intervals(self) -> None:
        with pytest.raises(ValueError, match="stall_seconds"):
            StreamWatch(stall_seconds=-1)
        with pytest.raises(ValueError, match="tick_seconds"):
            StreamWatch(tick_seconds=0)

    async def test_zero_stall_fails_when_nothing_is_queued(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def hung(
            self: LLM,
            messages: list[dict[str, Any]],
            *,
            system: str | None,
            max_tokens: int,
            temperature: float,
        ) -> AsyncIterator[_StreamPart]:
            await asyncio.Future()
            yield _StreamPart("content", "unused")

        monkeypatch.setattr(LLM, "_iter_stream_parts", hung)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        events: list[object] = []
        with pytest.raises(AIError, match="No stream data for 0s"):
            await _drive(
                llm.stream_events("Hi", watch=StreamWatch(stall_seconds=0), clock=ManualClock()),
                events,
            )
        assert isinstance(events[-1], ErrorEvent)

    async def test_hung_iterator_stalls_without_a_real_sleep(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cancelled = asyncio.Event()

        async def hung(
            self: LLM,
            messages: list[dict[str, Any]],
            *,
            system: str | None,
            max_tokens: int,
            temperature: float,
        ) -> AsyncIterator[_StreamPart]:
            try:
                await asyncio.Future()
            finally:
                cancelled.set()
            yield _StreamPart("content", "unused")

        monkeypatch.setattr(LLM, "_iter_stream_parts", hung)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        clock = ManualClock()
        started = time.monotonic()

        async def collect() -> list[object]:
            found: list[object] = []
            with pytest.raises(AIError, match="No stream data for 5s"):
                await _drive(
                    llm.stream_events(
                        "Hi",
                        watch=StreamWatch(stall_seconds=5),
                        clock=clock,
                    ),
                    found,
                )
            return found

        events = await asyncio.wait_for(collect(), timeout=2)
        assert time.monotonic() - started < 1
        assert cancelled.is_set()
        assert [type(event).__name__ for event in events] == ["StatusEvent", "ErrorEvent"]
        assert isinstance(events[0], StatusEvent)
        assert events[0].phase == "queued"
        assert isinstance(events[1], ErrorEvent)
        assert "No stream data for 5s" in str(events[1].error)

    async def test_ticks_repeat_the_current_phase(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def hung(
            self: LLM,
            messages: list[dict[str, Any]],
            *,
            system: str | None,
            max_tokens: int,
            temperature: float,
        ) -> AsyncIterator[_StreamPart]:
            await asyncio.Future()
            yield _StreamPart("content", "unused")

        monkeypatch.setattr(LLM, "_iter_stream_parts", hung)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        clock = ManualClock()

        async def collect() -> list[object]:
            found: list[object] = []
            with pytest.raises(AIError, match="No stream data for 3s"):
                await _drive(
                    llm.stream_events(
                        "Hi",
                        watch=StreamWatch(stall_seconds=3, tick_seconds=1),
                        clock=clock,
                    ),
                    found,
                )
            return found

        events = await asyncio.wait_for(collect(), timeout=2)
        statuses = [event for event in events if isinstance(event, StatusEvent)]
        assert [(event.phase, event.elapsed_ms) for event in statuses] == [
            ("queued", None),
            ("queued", 1000),
            ("queued", 2000),
        ]
        assert isinstance(events[-1], ErrorEvent)

    async def test_fast_stream_with_a_long_stall_does_not_wait(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=_openai_sse([{"content": "ok"}]))

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        started = time.monotonic()
        events = [
            event
            async for event in llm.stream_events(
                "Hi",
                watch=StreamWatch(stall_seconds=30, tick_seconds=30),
            )
        ]
        assert time.monotonic() - started < 2
        assert not any(isinstance(event, ErrorEvent) for event in events)
        assert isinstance(events[-1], DoneEvent)
        assert [event.text for event in events if isinstance(event, TokenEvent)] == ["ok"]

    async def test_stall_renders_the_error_status_fragment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def hung(
            self: LLM,
            messages: list[dict[str, Any]],
            *,
            system: str | None,
            max_tokens: int,
            temperature: float,
        ) -> AsyncIterator[_StreamPart]:
            await asyncio.Future()
            yield _StreamPart("content", "unused")

        monkeypatch.setattr(LLM, "_iter_stream_parts", hung)
        llm = LLM("openai:gpt-4o", api_key="sk-test")
        fragments = [
            fragment
            async for fragment in stream_events_to_fragments(
                llm.stream_events(
                    "Hi",
                    watch=StreamWatch(stall_seconds=5),
                    clock=ManualClock(),
                ),
                "chat.html",
                "answer",
                status_block="status",
            )
        ]
        assert len(fragments) == 2
        assert fragments[0].context["status"]["phase"] == "queued"
        assert fragments[1].block_name == "status"
        assert fragments[1].context["status"]["phase"] == "error"
        assert fragments[1].context["status"]["detail"] == "No stream data for 5s"

    async def test_error_event_renders_status_and_stops(self) -> None:
        async def events() -> AsyncIterator[object]:
            yield TokenEvent("partial")
            yield ErrorEvent(error=AIError("provider blew up"))
            yield TokenEvent("should-not-render")

        fragments = [
            fragment
            async for fragment in stream_events_to_fragments(
                events(),
                "chat.html",
                "answer",
                status_block="status",
            )
        ]
        assert [fragment.block_name for fragment in fragments] == ["answer", "status"]
        assert fragments[1].context["status"] == {
            "phase": "error",
            "detail": "provider blew up",
            "elapsed_ms": None,
        }


class TestThinkingKeyAndSavedMessage:
    @pytest.mark.asyncio
    async def test_thinking_delta_field_is_a_reasoning_source(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=_openai_sse([{"thinking": "deep-thought"}, {"content": "Answer"}]),
            )

        _install_mock_transport(monkeypatch, handler)
        llm = LLM("ollama:qwen3:8b", api_key="local")
        events = [event async for event in llm.stream_events("Hi")]
        assert any(
            isinstance(event, StatusEvent)
            and event.phase == "thinking"
            and event.detail == "deep-thought"
            for event in events
        )
        assert [(event.kind, event.text) for event in events if isinstance(event, TokenEvent)] == [
            ("thinking", "deep-thought"),
            ("content", "Answer"),
        ]
        assert [token async for token in llm.stream("Hi")] == ["Answer"]

    @pytest.mark.asyncio
    async def test_reasoning_never_reaches_saved_agent_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        from chirp.ai.agent import AgentRun
        from chirp.ai.memory import InMemoryConversationStore
        from chirp.tools.events import ToolEventBus
        from chirp.tools.registry import ToolRegistry

        def handler(request: httpx.Request) -> httpx.Response:
            if not json.loads(request.content).get("stream"):
                return httpx.Response(
                    200, json={"choices": [{"message": {"role": "assistant", "content": ""}}]}
                )
            return httpx.Response(
                200,
                content=_openai_sse([{"reasoning_content": "secret-reasoning"}, {"content": "Hi"}]),
            )

        _install_mock_transport(monkeypatch, handler)
        store = InMemoryConversationStore()
        agent = AgentRun(
            LLM("ollama:llama3.2", api_key="local"),
            ToolRegistry([], ToolEventBus()),
            store=store,
            thread_id="t",
        )
        events = [event async for event in agent.stream("Hello")]
        assert any(isinstance(e, TokenEvent) and e.kind == "thinking" for e in events)
        saved = json.dumps(await store.load("t"), default=str)
        assert "secret-reasoning" not in saved
        assert "Hi" in saved
