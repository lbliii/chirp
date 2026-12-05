"""MCP client — consume remote toolsets and merge into a local registry."""

from __future__ import annotations

import json
from copy import deepcopy
from threading import Lock
from typing import Any

from chirp.errors import ProviderNotInstalledError
from chirp.tools.registry import McpToolInfo, ToolDef, ToolRegistry


class MCPClient:
    """HTTP JSON-RPC client for a remote MCP server's tool surface.

    Remote requests require `httpx>=0.27.0`. The first request raises
    `ProviderNotInstalledError` if the transport is missing.
    """

    __slots__ = ("_discovery_lock", "_headers", "_remote_tools", "_url")

    def __init__(
        self,
        url: str,
        /,
        *,
        headers: dict[str, str] | None = None,
        auth_token: str | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._headers = dict(headers or {})
        if auth_token:
            self._headers.setdefault("Authorization", f"Bearer {auth_token}")
        self._headers.setdefault("Content-Type", "application/json")
        self._discovery_lock = Lock()
        self._remote_tools: tuple[McpToolInfo, ...] | None = None

    async def list_tools(self) -> list[McpToolInfo]:
        result = await self._rpc("tools/list", {})
        tools = result.get("tools") or []
        return [
            McpToolInfo(
                name=t["name"],
                description=t.get("description", ""),
                inputSchema=t.get("inputSchema") or {"type": "object", "properties": {}},
            )
            for t in tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        result = await self._rpc(
            "tools/call",
            {"name": name, "arguments": arguments},
        )
        content = result.get("content") or []
        if not content:
            return result
        block = content[0]
        if block.get("type") == "text":
            text = block.get("text", "")
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return result

    def merge_into(self, registry: ToolRegistry, *, prefix: str = "remote") -> ToolRegistry:
        """Merge tools from the last successful connection into the supplied registry."""
        with self._discovery_lock:
            remote_tools = self._remote_tools
        if remote_tools is None:
            msg = "Call connect() before merge_into()"
            raise RuntimeError(msg)
        return self._merge_tools(registry, prefix, remote_tools)

    async def connect(self, registry: ToolRegistry, *, prefix: str = "remote") -> ToolRegistry:
        """Fetch remote tools and build a merged registry."""
        remote_tools = tuple(await self.list_tools())
        merged = self._merge_tools(registry, prefix, remote_tools)
        with self._discovery_lock:
            self._remote_tools = remote_tools
        return merged

    def _merge_tools(
        self, registry: ToolRegistry, prefix: str, remote_tools: tuple[McpToolInfo, ...]
    ) -> ToolRegistry:
        def _make_handler(name: str):
            async def handler(**kwargs: Any) -> Any:
                return await self.call_tool(name, kwargs)

            return handler

        extras: list[ToolDef] = []
        for info in remote_tools:
            remote_name = info["name"]
            local_name = f"{prefix}__{remote_name}" if prefix else remote_name
            extras.append(
                ToolDef(
                    name=local_name,
                    description=info["description"],
                    handler=_make_handler(remote_name),
                    schema=deepcopy(info["inputSchema"]),
                )
            )

        return registry.with_tools(extras)

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            import httpx
        except ModuleNotFoundError as exc:
            if exc.name != "httpx":
                raise
            msg = "MCPClient requires httpx for remote tool requests. Install 'httpx>=0.27.0'."
            raise ProviderNotInstalledError(msg) from exc

        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with httpx.AsyncClient() as client:
            response = await client.post(
                self._url,
                json=payload,
                headers=self._headers,
                timeout=60.0,
            )
        if response.status_code != 200:
            msg = f"MCP request failed: HTTP {response.status_code}"
            raise RuntimeError(msg)
        data = response.json()
        if "error" in data:
            err = data["error"]
            msg = err.get("message", "MCP error")
            raise RuntimeError(msg)
        result = data.get("result")
        if not isinstance(result, dict):
            msg = "Invalid MCP response"
            raise TypeError(msg)
        return result
