"""Tests for the Ollama chat example.

Mocks Ollama HTTP at the transport layer — no real Ollama needed to run tests.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("httpx")

from chirp.testing import TestClient
from chirp.testing.sse import parse_sse_frames


def _mcp(method: str, *, params: dict | None = None, rpc_id: int = 1) -> dict:
    """Build a JSON-RPC request body for MCP."""
    return {"jsonrpc": "2.0", "method": method, "id": rpc_id, "params": params or {}}


def _install_mock_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[..., Any],
) -> None:
    import httpx

    transport = httpx.MockTransport(handler)
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("transport", transport)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)


def _openai_complete(
    content: str = "",
    tool_calls: list[dict] | None = None,
) -> dict[str, Any]:
    """Build a mock OpenAI-compatible /v1/chat/completions response."""
    msg: dict[str, Any] = {"role": "assistant", "content": content or None}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg}]}


def _tool_call(name: str, **arguments: Any) -> dict[str, Any]:
    """Build a single OpenAI tool_call object."""
    return {
        "id": "call_1",
        "type": "function",
        "function": {
            "name": name,
            "arguments": json.dumps(arguments),
        },
    }


def _install_llm_mock(
    monkeypatch: pytest.MonkeyPatch,
    *,
    completes: list[dict[str, Any]],
    stream_tokens: list[str] | None = None,
) -> dict[str, int]:
    """Mock AgentRun LLM calls (complete rounds + final stream)."""
    import httpx

    state = {"n": 0}
    tokens = stream_tokens or []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})

        body = json.loads(request.content)
        if body.get("stream"):
            lines = [
                f"data: {json.dumps({'choices': [{'delta': {'content': token}}]})}"
                for token in tokens
            ]
            lines.append("data: [DONE]")
            return httpx.Response(200, content="\n".join(lines).encode())

        idx = min(state["n"], len(completes) - 1)
        state["n"] += 1
        return httpx.Response(200, json=completes[idx])

    _install_mock_transport(monkeypatch, handler)
    return state


async def _seed_user(example_module: Any, text: str) -> None:
    await example_module._store.append("default", {"role": "user", "content": text})


# -------------------------------------------------------------------------
# Route tests
# -------------------------------------------------------------------------


class TestRoutes:
    """Verify the HTTP routes render correctly."""

    async def test_index_renders_html(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200
            assert "Ollama Chat" in response.text
            assert "Say something" in response.text

    def test_missing_default_picks_the_smallest_installed_model(self, example_module) -> None:
        example_module._set_model(example_module.DEFAULT_MODEL)
        chosen = example_module._get_model(
            [
                {"name": "qwen3:27b", "size": 18_000_000_000},
                {"name": "llama3.2:1b", "size": 1_300_000_000},
                {"name": "mid", "size": 5_000_000_000},
            ]
        )
        assert chosen == "llama3.2:1b"
        assert example_module._get_model() == "llama3.2:1b"

    def test_default_model_stays_when_it_is_installed(self, example_module) -> None:
        example_module._set_model(example_module.DEFAULT_MODEL)
        chosen = example_module._get_model(
            [
                {"name": "llama3.2:3b", "size": 2_000_000_000},
                {"name": "tiny", "size": 10},
            ]
        )
        assert chosen == "llama3.2:3b"

    def test_an_explicit_model_is_kept_when_it_is_installed(self, example_module) -> None:
        example_module._set_model("qwen3:27b")
        chosen = example_module._get_model(
            [
                {"name": "qwen3:27b", "size": 18_000_000_000},
                {"name": "llama3.2:1b", "size": 1_300_000_000},
            ]
        )
        assert chosen == "qwen3:27b"

    async def test_index_selects_the_smallest_installed_model(
        self, example_app, monkeypatch
    ) -> None:
        import httpx

        payload = {
            "models": [
                {"name": "qwen3:27b", "size": 18_000_000_000},
                {"name": "llama3.2:1b", "size": 1_300_000_000},
            ]
        }
        _install_mock_transport(monkeypatch, lambda _: httpx.Response(200, json=payload))
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert '<option value="llama3.2:1b" selected>' in response.text
            assert '<option value="qwen3:27b"' in response.text

    async def test_index_explains_empty_model_library(self, example_app, monkeypatch) -> None:
        import httpx

        models: list[dict[str, str]] = []
        _install_mock_transport(monkeypatch, lambda _: httpx.Response(200, json={"models": models}))
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert "ollama pull llama3.2:3b" in response.text
            assert '<a href="/">Retry</a>' in response.text
            assert "disabled>Send</button>" in response.text
            models.append({"name": "installed"})
            recovered = await client.get("/")
            assert '<option value="installed" selected>' in recovered.text
            assert "disabled>Send</button>" not in recovered.text

    async def test_index_has_stream_toggle(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'name="stream"' in response.text
            assert "checked" in response.text
            assert 'hx-post="/chat"' in response.text
            assert 'hx-sse:connect="/feed"' in response.text
            assert 'hx-sse:close="done"' in response.text
            assert re.findall(r'/htmx\.org@4\.0\.2/([^" ]+)', response.text) == [
                "dist/htmx.min.js",
                "dist/ext/htmx-2-compat.min.js",
                "dist/ext/hx-sse.min.js",
            ]
            assert "htmx.org@2." not in response.text
            assert "htmx-ext-sse" not in response.text

    async def test_index_model_selector_avoids_js_hx_vals(self, example_app, monkeypatch) -> None:
        import httpx

        models = {"models": [{"name": "example-model"}]}
        _install_mock_transport(monkeypatch, lambda _: httpx.Response(200, json=models))
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert 'id="model-selector"' in response.text
            assert '<option value="example-model"' in response.text
            assert "hx-vals=" not in response.text

    async def test_picker_and_chat_use_the_same_installed_model(self, example_app, monkeypatch):
        import httpx

        sent_models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "first"}, {"name": "second"}]})
            body = json.loads(request.content)
            sent_models.append(body["model"])
            if body.get("stream"):
                payload = {"choices": [{"delta": {"content": "ok"}}]}
                content = f"data: {json.dumps(payload)}\n\ndata: [DONE]\n"
                return httpx.Response(200, content=content.encode())
            return httpx.Response(200, json=_openai_complete(content="ok"))

        _install_mock_transport(monkeypatch, handler)
        form = {"content-type": "application/x-www-form-urlencoded"}
        async with TestClient(example_app) as client:
            for name in ("first", "second"):
                if name == "second":
                    await client.post("/model", body=b"model=second", headers=form)
                page = await client.get("/")
                assert f'<option value="{name}" selected>' in page.text
                await client.post("/chat", body=b"message=Hello", headers=form)
                await client.fragment("/chat/complete")
                assert sent_models[-2:] == [name, name]
                sent_models.clear()

    async def test_index_explains_a_bad_model_list(self, example_app, monkeypatch) -> None:
        import httpx

        _install_mock_transport(monkeypatch, lambda _: httpx.Response(200, json={"models": "nope"}))
        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200
            assert "invalid model list" in response.text
            assert "disabled>Send</button>" in response.text

    async def test_clear_resets_conversation(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post("/clear")
            assert response.status == 200
            assert "cleared" in response.text.lower()

    async def test_switch_model(self, example_app, example_module) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/model",
                body=b"model=qwen3%3A8b",
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            assert response.status == 200
            assert example_module._get_model() == "qwen3:8b"

    async def test_index_falls_back_without_ollama(self, example_app, monkeypatch) -> None:
        """Tell the reader how to start Ollama when discovery cannot reach it."""
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline", request=request)

        _install_mock_transport(monkeypatch, handler)

        async with TestClient(example_app) as client:
            response = await client.get("/")
            assert response.status == 200
            assert "Cannot reach Ollama" in response.text
            assert "ollama serve" in response.text
            assert "disabled>Send</button>" in response.text
            assert " LIVE</span>" not in response.text


# -------------------------------------------------------------------------
# MCP tool tests
# -------------------------------------------------------------------------


class TestMCPTools:
    """Verify all 5 tools work via MCP JSON-RPC (no Ollama needed)."""

    async def test_tools_list_returns_all_five(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post("/mcp", json=_mcp("tools/list"))
            body = json.loads(response.text)
            tools = body["result"]["tools"]
            names = {t["name"] for t in tools}
            assert names == {
                "add_note",
                "list_notes",
                "search_notes",
                "get_current_time",
                "calculate",
            }

    async def test_add_note_via_mcp(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={
                        "name": "add_note",
                        "arguments": {"text": "Buy milk", "tag": "errands"},
                    },
                ),
            )
            body = json.loads(response.text)
            content = json.loads(body["result"]["content"][0]["text"])
            assert content["text"] == "Buy milk"
            assert content["tag"] == "errands"

    async def test_list_notes_via_mcp(self, example_app) -> None:
        async with TestClient(example_app) as client:
            await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "add_note", "arguments": {"text": "Test note"}},
                ),
            )
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "list_notes", "arguments": {}},
                ),
            )
            body = json.loads(response.text)
            notes = json.loads(body["result"]["content"][0]["text"])
            assert any(n["text"] == "Test note" for n in notes)

    async def test_search_notes_via_mcp(self, example_app) -> None:
        async with TestClient(example_app) as client:
            await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "add_note", "arguments": {"text": "Python docs"}},
                ),
            )
            await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "add_note", "arguments": {"text": "Rust guide"}},
                ),
            )
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "search_notes", "arguments": {"query": "python"}},
                ),
            )
            body = json.loads(response.text)
            results = json.loads(body["result"]["content"][0]["text"])
            assert len(results) == 1
            assert results[0]["text"] == "Python docs"

    async def test_get_current_time_via_mcp(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "get_current_time", "arguments": {}},
                ),
            )
            body = json.loads(response.text)
            text = body["result"]["content"][0]["text"]
            assert "UTC" in text

    async def test_calculate_via_mcp(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={"name": "calculate", "arguments": {"expression": "2 + 3 * 4"}},
                ),
            )
            body = json.loads(response.text)
            text = body["result"]["content"][0]["text"]
            assert text == "14"

    async def test_calculate_rejects_unsafe_input(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.post(
                "/mcp",
                json=_mcp(
                    "tools/call",
                    params={
                        "name": "calculate",
                        "arguments": {"expression": "__import__('os')"},
                    },
                ),
            )
            body = json.loads(response.text)
            text = body["result"]["content"][0]["text"]
            assert "Error" in text


# -------------------------------------------------------------------------
# Non-streaming chat tests
# -------------------------------------------------------------------------


@pytest.mark.issue(438)
class TestChatNonStreaming:
    """Test the non-streaming chat path (stream toggle OFF).

    The non-streaming path is a two-step flow:
    1. POST /chat → user bubble + spinner (immediate feedback)
    2. GET /chat/complete → assistant response (deferred)
    """

    async def test_chat_post_returns_pending(self, example_app, example_module) -> None:
        """POST /chat without stream returns the user bubble and a loading status."""
        example_module._set_model("example-model")
        async with TestClient(example_app) as client:
            response = await client.fragment(
                "/chat",
                method="POST",
                body=b"message=Hello",
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            assert response.status == 200
            assert "msg-user" in response.text
            assert "Hello" in response.text
            assert "Loading example-model…" in response.text
            assert "/chat/complete" in response.text

    async def test_chat_complete_renders_a_timeout(
        self, example_app, example_module, monkeypatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        _install_mock_transport(monkeypatch, handler)
        example_module._set_model("qwen3:27b")
        await _seed_user(example_module, "Hello")
        async with TestClient(example_app) as client:
            response = await client.fragment("/chat/complete")
            assert response.status == 200
            assert 'class="msg msg-error"' in response.text
            assert "timed out while loading qwen3:27b" in response.text
            assert "OLLAMA_TIMEOUT" in response.text

    async def test_chat_complete_returns_response(
        self, example_app, example_module, monkeypatch
    ) -> None:
        state = _install_llm_mock(
            monkeypatch,
            completes=[_openai_complete(content="")],
            stream_tokens=["Hello! How can I help?"],
        )
        await _seed_user(example_module, "Hello")

        async with TestClient(example_app) as client:
            response = await client.fragment("/chat/complete")
            assert response.status == 200
            assert "Hello! How can I help?" in response.text
            assert state["n"] == 1

    async def test_chat_empty_message_ignored(self, example_app) -> None:
        async with TestClient(example_app) as client:
            response = await client.fragment(
                "/chat",
                method="POST",
                body=b"message=",
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            assert response.status == 200

    async def test_chat_with_tool_call(self, example_app, example_module, monkeypatch) -> None:
        state = _install_llm_mock(
            monkeypatch,
            completes=[
                _openai_complete(tool_calls=[_tool_call("get_current_time")]),
                _openai_complete(content=""),
            ],
            stream_tokens=["It is currently 12:00 UTC."],
        )
        await _seed_user(example_module, "What time is it")

        async with TestClient(example_app) as client:
            response = await client.fragment("/chat/complete")
            assert response.status == 200
            assert "12:00 UTC" in response.text
            assert state["n"] == 2

    async def test_chat_with_calculate_tool(self, example_app, example_module, monkeypatch) -> None:
        state = _install_llm_mock(
            monkeypatch,
            completes=[
                _openai_complete(tool_calls=[_tool_call("calculate", expression="2 + 2")]),
                _openai_complete(content=""),
            ],
            stream_tokens=["2 + 2 = 4"],
        )
        await _seed_user(example_module, "What is 2 plus 2")

        async with TestClient(example_app) as client:
            response = await client.fragment("/chat/complete")
            assert response.status == 200
            assert "2 + 2 = 4" in response.text
            assert state["n"] == 2

    async def test_chat_tool_results_sent_back(
        self, example_app, example_module, monkeypatch
    ) -> None:
        import httpx

        captured_messages: list[list[dict[str, Any]]] = []
        completes = [
            _openai_complete(tool_calls=[_tool_call("add_note", text="Remember this")]),
            _openai_complete(content=""),
        ]
        state = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": []})
            body = json.loads(request.content)
            if body.get("stream"):
                lines = ['data: {"choices":[{"delta":{"content":"Done!"}}]}', "data: [DONE]"]
                return httpx.Response(200, content="\n".join(lines).encode())
            captured_messages.append(body["messages"])
            idx = min(state["n"], len(completes) - 1)
            state["n"] += 1
            return httpx.Response(200, json=completes[idx])

        _install_mock_transport(monkeypatch, handler)
        await _seed_user(example_module, "Remember this")

        async with TestClient(example_app) as client:
            await client.fragment("/chat/complete")

        assert len(captured_messages) == 2
        second_call_msgs = captured_messages[1]
        tool_msgs = [m for m in second_call_msgs if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "Remember this" in tool_msgs[0]["content"]

    async def test_chat_shows_tools_used(self, example_app, example_module, monkeypatch) -> None:
        _install_llm_mock(
            monkeypatch,
            completes=[
                _openai_complete(tool_calls=[_tool_call("get_current_time")]),
                _openai_complete(content=""),
            ],
            stream_tokens=["It is noon."],
        )
        await _seed_user(example_module, "What time")

        async with TestClient(example_app) as client:
            response = await client.fragment("/chat/complete")
            assert "get_current_time" in response.text


# -------------------------------------------------------------------------
# Streaming chat tests
# -------------------------------------------------------------------------


async def _submit_stream(app: Any, message: str):
    import httpx

    async with (
        TestClient(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        return await client.post(
            "/chat",
            data={"message": message, "stream": "1"},
            headers={
                "HX-Request": "true",
                "HX-Request-Type": "partial",
                "HX-Target": "div#messages",
                "Accept": "text/html, text/event-stream",
            },
        )


class TestChatStreaming:
    """Test the single-request chat stream through the htmx 4 wire contract."""

    async def test_chat_post_streams_user_then_tokens(
        self, example_app, example_module, monkeypatch
    ):
        _install_llm_mock(
            monkeypatch,
            completes=[_openai_complete(content="")],
            stream_tokens=["Hello ", "<world>!"],
        )
        response = await _submit_stream(example_app, "  Hi <Ollama>  ")
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/event-stream"
        events, _ = parse_sse_frames(response.text)
        assert events[-1].event == "done"
        assert [event.event for event in events[:-1]] == [None, None, None, None]
        user = events[0]
        assert "Loading " in user.data
        assert '<div class="msg msg-user">Hi &lt;Ollama&gt;</div>' in user.data
        reply = re.search(r'<span id="(reply-[a-f0-9]+)"></span>', user.data)
        assert reply is not None
        reply_id = reply[1]
        tokens = [event for event in events if f'hx-target="#{reply_id}"' in event.data]
        assert [event.data for event in tokens] == [
            (
                f'<hx-partial hx-target="#{reply_id}" hx-swap="beforeend">'
                f"<span>{html}</span></hx-partial>"
            )
            for html in ("Hello ", "&lt;world&gt;!")
        ]
        assert events[-1].data == f"{reply_id}-cursor"
        assert await example_module._visible_history() == [
            {"role": "user", "content": "Hi <Ollama>"},
            {"role": "assistant", "content": "Hello <world>!"},
        ]

    async def test_chat_post_streams_tools_and_answer(self, example_app, monkeypatch) -> None:
        state = _install_llm_mock(
            monkeypatch,
            completes=[
                _openai_complete(tool_calls=[_tool_call("get_current_time")]),
                _openai_complete(content=""),
            ],
            stream_tokens=["It is ", "noon ", "UTC."],
        )
        response = await _submit_stream(example_app, "What time is it?")
        assert response.status_code == 200
        assert state["n"] == 2
        events, _ = parse_sse_frames(response.text)
        body = "\n".join(event.data for event in events)
        assert "What time is it?" in events[0].data
        assert "used: get_current_time" in body
        assert "noon " in body
        assert "UTC." in body
        assert events[-1].event == "done"

    async def test_chat_post_streams_error_and_done(self, example_app, monkeypatch) -> None:
        import httpx

        _install_mock_transport(monkeypatch, lambda _: httpx.Response(503, json={}))
        response = await _submit_stream(example_app, "Tell me a joke")
        events, _ = parse_sse_frames(response.text)
        user, error, done = events
        assert "Tell me a joke" in user.data
        assert "Ollama returned an error: 503" in error.data
        assert done.event == "done"

    async def test_chat_post_shows_thinking_separately_from_the_answer(
        self, example_app, example_module, monkeypatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})
            body = json.loads(request.content)
            if body.get("stream"):
                lines = [
                    'data: {"choices":[{"delta":{"reasoning":"checking"}}]}',
                    'data: {"choices":[{"delta":{"content":"779"}}]}',
                    "data: [DONE]",
                ]
                return httpx.Response(200, content="\n".join(lines).encode())
            return httpx.Response(200, json=_openai_complete(content=""))

        _install_mock_transport(monkeypatch, handler)
        response = await _submit_stream(example_app, "41 times 19")
        assert "Loading " in response.text
        assert "Thinking…" in response.text
        assert "checking" in response.text
        assert "779" in response.text
        history = await example_module._visible_history()
        assert history[-1] == {"role": "assistant", "content": "779"}

    async def test_chat_post_shows_a_timeout(
        self, example_app, example_module, monkeypatch
    ) -> None:
        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        _install_mock_transport(monkeypatch, handler)
        example_module._set_model("qwen3:27b")
        response = await _submit_stream(example_app, "Hello")
        assert 'class="msg msg-error"' in response.text
        assert "timed out while loading qwen3:27b" in response.text
        assert "OLLAMA_TIMEOUT" in response.text
        events, _ = parse_sse_frames(response.text)
        assert events[-1].event == "done"

    async def test_chat_post_with_blank_message_never_starts_stream(self, example_app) -> None:
        response = await _submit_stream(example_app, "  ")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.text == ""
