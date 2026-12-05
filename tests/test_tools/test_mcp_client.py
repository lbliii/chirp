"""Tests for MCP client tool merge."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

import pytest

from chirp.tools.client import MCPClient
from chirp.tools.events import ToolEventBus
from chirp.tools.registry import ToolRegistry


def _install_mock_transport(monkeypatch: pytest.MonkeyPatch, responses: list[dict]) -> None:
    httpx = pytest.importorskip("httpx")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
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
        _install_mock_transport(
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
        bus = ToolEventBus()
        local = ToolRegistry([], bus)
        client = MCPClient("http://mcp.test/mcp")
        merged = await client.connect(local, prefix="remote")
        names = [t["name"] for t in merged.list_tools()]
        assert "remote__search" in names
        result = await merged.call_tool("remote__search", {"q": "hi"})
        assert result == "ok"
