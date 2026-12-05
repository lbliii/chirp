"""Tests for MCP client tool merge."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from typing import Any
from unittest.mock import AsyncMock

import pytest

from chirp.tools.client import MCPClient
from chirp.tools.events import ToolEventBus
from chirp.tools.registry import ToolRegistry, compile_tools


def _install_mock_transport(monkeypatch: pytest.MonkeyPatch, responses: list[dict]) -> list[dict]:
    httpx = pytest.importorskip("httpx")
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        method = body.get("method")
        if method == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": responses[0]})
        if method == "tools/call":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": responses[1]})
        return httpx.Response(400, json={"error": "unknown method"})

    transport = httpx.MockTransport(handler)
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)
    return requests


@pytest.mark.parametrize("dependency", ["installed", "missing"])
def test_mcp_transport_import_boundary(dependency: str) -> None:
    if dependency == "installed":
        pytest.importorskip("httpx")

    code = """
import asyncio
import sys
from unittest.mock import patch

from chirp.tools.client import MCPClient

client = MCPClient("http://mcp.test/mcp")
assert "httpx" not in sys.modules
assert "chirp.ai" not in sys.modules

if sys.argv[1] == "installed":
    import httpx

    def handle(request):
        return httpx.Response(200, json={"result": {"tools": [{"name": "search"}]}})

    transport = httpx.MockTransport(handle)
    with patch.object(httpx, "AsyncClient", return_value=httpx.AsyncClient(transport=transport)):
        tools = asyncio.run(client.list_tools())
    assert [tool["name"] for tool in tools] == ["search"]
else:
    from chirp import AIError, ProviderNotInstalledError

    sys.modules["httpx"] = None
    try:
        asyncio.run(client.list_tools())
    except ProviderNotInstalledError as exc:
        assert "MCPClient" in str(exc) and "httpx>=0.27.0" in str(exc), str(exc)
        assert isinstance(exc, AIError)
    else:
        raise AssertionError("Missing httpx must fail at the first MCP call.")

assert "chirp.ai" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", code, dependency], check=True)


@pytest.mark.issue(434)
class TestMCPClient:
    @pytest.mark.asyncio
    async def test_merge_remote_tools(self, monkeypatch: pytest.MonkeyPatch) -> None:
        requests = _install_mock_transport(
            monkeypatch,
            [
                {
                    "tools": [
                        {
                            "name": "search",
                            "description": "Search",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"q": {"type": "string"}},
                            },
                        }
                    ]
                },
                {"content": [{"type": "text", "text": "ok"}]},
            ],
        )
        local = compile_tools([("local", "First registry", lambda: "first")], ToolEventBus())
        destination = compile_tools([("other", "Second registry", lambda: "next")], ToolEventBus())
        client = MCPClient("http://mcp.test/mcp")
        merged = await client.connect(local, prefix="remote")
        assert [t["name"] for t in merged.list_tools()] == ["local", "remote__search"]
        result = await merged.call_tool("remote__search", {"q": "hi"})
        assert result == "ok"

        second = client.merge_into(destination, prefix="catalog")
        assert [t["name"] for t in second.list_tools()] == ["other", "catalog__search"]
        assert second.event_bus is destination.event_bus
        assert await second.call_tool("other", {}) == "next"
        assert await second.call_tool("catalog__search", {"q": "bye"}) == "ok"
        assert [r["method"] for r in requests] == ["tools/list", "tools/call", "tools/call"]
        assert requests[-1]["params"] == {"name": "search", "arguments": {"q": "bye"}}
        assert [t["name"] for t in destination.list_tools()] == ["other"]

        # A consumer can edit the returned JSON schema. Keep other merges independent.
        second.list_tools()[1]["inputSchema"]["properties"].clear()
        collision = compile_tools([("search", "Local search", lambda: "local")], ToolEventBus())
        bare = client.merge_into(collision, prefix="")
        assert await bare.call_tool("search", {"q": "hello"}) == "ok"
        assert await collision.call_tool("search", {}) == "local"
        assert bare.get("search").schema["properties"] == {"q": {"type": "string"}}
        assert merged.get("remote__search").schema["properties"] == {"q": {"type": "string"}}

    async def test_connect_can_discover_no_tools_and_recover_from_a_failed_refresh(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient("http://mcp.test/mcp")
        registry = compile_tools([("local", "Local", lambda: 1)], ToolEventBus())
        with pytest.raises(RuntimeError, match=r"Call connect\(\) before merge_into\(\)"):
            client.merge_into(registry)
        tool = {"name": "show", "description": "", "inputSchema": {"type": "object"}}
        monkeypatch.setattr(
            MCPClient, "list_tools", AsyncMock(side_effect=[[], [tool], OSError("offline")])
        )
        await client.connect(ToolRegistry([], ToolEventBus()))
        empty_merge = client.merge_into(registry)
        assert [t["name"] for t in empty_merge.list_tools()] == ["local"]
        await client.connect(registry)
        with pytest.raises(OSError, match="offline"):
            await client.connect(registry)
        merged = client.merge_into(registry)
        assert [t["name"] for t in merged.list_tools()] == ["local", "remote__show"]
        assert merged.event_bus is registry.event_bus

    async def test_overlapping_connects_merge_their_own_discoveries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def discover(self):
            if started.is_set():
                name = "fast"
            else:
                started.set()
                await release.wait()
                name = "slow"
            return [{"name": name, "description": "", "inputSchema": {"type": "object"}}]

        monkeypatch.setattr(MCPClient, "list_tools", discover)
        client = MCPClient("http://mcp.test/mcp")
        registry = ToolRegistry([], ToolEventBus())
        slow = asyncio.create_task(client.connect(registry, prefix="first"))
        await started.wait()
        try:
            fast = await client.connect(registry, prefix="second")
            assert [t["name"] for t in fast.list_tools()] == ["second__fast"]
            assert "remote__fast" in client.merge_into(registry)
        finally:
            release.set()
            completed = await slow
        assert [t["name"] for t in completed.list_tools()] == ["first__slow"]
        assert [t["name"] for t in client.merge_into(registry).list_tools()] == ["remote__slow"]
