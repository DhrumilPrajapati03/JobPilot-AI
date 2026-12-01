"""A small MCP client (Streamable HTTP) for job-search servers Scout reads (Day 18).

Speaks JSON-RPC 2.0 over one POST endpoint: `initialize`, `notifications/initialized`, then
`tools/list` and `tools/call`. Replies may be plain JSON or a server-sent event stream; both
are handled. A session id the server returns (`Mcp-Session-Id`) is sent back on later calls.

Read-only use only: Scout calls search and detail tools; nothing here sends or applies.
No credentials are stored in code; servers that need sign-in are configured separately.
"""
from __future__ import annotations

import itertools
import json

import httpx

PROTOCOL = "2025-03-26"


class MCPError(RuntimeError):
    pass


class MCPClient:
    def __init__(self, url: str, client: httpx.AsyncClient, *, headers: dict | None = None):
        self.url, self.client = url, client
        self.headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **(headers or {})}
        self.session: str | None = None
        self._ids = itertools.count(1)
        self._ready = False

    async def _post(self, body: dict) -> dict | None:
        headers = dict(self.headers)
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        try:
            response = await self.client.post(self.url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise MCPError(f"Couldn't reach the MCP server ({type(exc).__name__}).") from exc
        if response.status_code in (401, 403):
            raise MCPError("The MCP server needs you to sign in first.")
        if response.status_code >= 400:
            raise MCPError(f"The MCP server returned HTTP {response.status_code}.")
        self.session = response.headers.get("mcp-session-id") or self.session
        if "id" not in body:                       # a notification: no reply expected
            return None
        text = response.text
        if "event-stream" in response.headers.get("content-type", ""):
            data = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
            text = data[-1] if data else ""
        try:
            reply = json.loads(text)
        except ValueError as exc:
            raise MCPError("The MCP server sent something that isn't JSON-RPC.") from exc
        if reply.get("error"):
            raise MCPError(f"The MCP server refused: {reply['error'].get('message', 'error')}")
        return reply.get("result") or {}

    async def start(self) -> dict:
        info = await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "initialize",
                                 "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                                            "clientInfo": {"name": "jobdots-scout", "version": "1.0"}}})
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._ready = True
        return info or {}

    async def tools(self) -> list[dict]:
        if not self._ready:
            await self.start()
        return (await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "tools/list", "params": {}}) or {}).get("tools", [])

    async def call(self, name: str, arguments: dict) -> object:
        """Call a tool; returns its JSON content when the tool returns JSON text, else the text."""
        if not self._ready:
            await self.start()
        result = await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": "tools/call",
                                   "params": {"name": name, "arguments": arguments}}) or {}
        if result.get("isError"):
            raise MCPError(f"The tool {name} failed: " + " ".join(c.get("text", "") for c in result.get("content", []))[:200])
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except ValueError:
            return joined
