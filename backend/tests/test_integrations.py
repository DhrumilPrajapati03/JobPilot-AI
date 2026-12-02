"""Your own MCP job servers: tool picking, field mapping, the scan path and the address guard."""
import asyncio
import json

import httpx
import pytest

from app.api.v1 import integrations
from app.services import job_boards
from app.services.job_boards import FetchOptions, custom_source, find_jobs
from app.services.mcp_client import MCPClient, MCPError

TOOLS = [{"name": "get_company", "description": "Company profile"},
         {"name": "find_openings", "description": "Search job openings by keywords",
          "inputSchema": {"properties": {"keywords": {"type": "string"}, "limit": {"type": "integer"}}}}]
JOBS = {"results": [{"id": 7, "jobTitle": "Backend Engineer", "companyName": "Northwind Labs", "location": "Remote (Worldwide)",
                     "applyUrl": "https://jobs.example.org/7", "summary": "<p>Build <b>APIs</b> in Python.</p>"},
                    {"id": 8, "title": "", "company": "Blank Co"}]}


def server(calls):
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        calls.append(body)
        method = body.get("method")
        if "id" not in body:
            return httpx.Response(202)
        result = ({"serverInfo": {"name": "Openings Directory"}} if method == "initialize" else
                  {"tools": TOOLS} if method == "tools/list" else
                  {"content": [{"type": "text", "text": json.dumps(JOBS)}]})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})
    return handler


@pytest.fixture
def unpinned(monkeypatch):
    """Tests talk to a mock transport; the real pinned connection is tested separately."""
    async def send(self, body, headers):
        return await self.client.post(self.url, json=body, headers=headers)
    monkeypatch.setattr(MCPClient, "_send", send)


def test_the_search_tool_and_its_query_argument_are_picked():
    assert integrations.pick_tool(TOOLS) == ("find_openings", "keywords")
    assert integrations.pick_tool([{"name": "weather", "description": "Forecast"}]) == ("", "")


def test_jobs_are_found_wherever_the_server_puts_them():
    assert len(find_jobs({"data": {"jobs": [{"title": "A"}]}})) == 1
    assert len(find_jobs([{"title": "A"}, "noise"])) == 1
    assert find_jobs("no jobs today") == []


def test_custom_server_postings_are_mapped_from_common_field_names(unpinned):
    calls = []

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server(calls))) as client:
            opts = FetchOptions(queries=["Backend Engineer"], config={"name": "Openings Directory", "url": "https://mcp.example.org/mcp",
                                                                      "tool": "find_openings", "query_arg": "keywords"})
            return await job_boards._mcp(client, "custom-ab12", opts)
    name, postings = asyncio.run(go())
    assert name == "Openings Directory"
    assert len(postings) == 1                                    # the untitled one is dropped
    p = postings[0]
    assert (p.company, p.title, p.url, p.remote) == ("Northwind Labs", "Backend Engineer", "https://jobs.example.org/7", True)
    assert p.external_id == "custom-ab12:7" and "Build APIs in Python." in p.description
    call = next(c for c in calls if c.get("method") == "tools/call")
    assert call["params"] == {"name": "find_openings", "arguments": {"keywords": "Backend Engineer"}}


def test_custom_source_needs_a_url_and_a_tool():
    assert custom_source("custom-1", {"url": "https://x.example.org/mcp"}) is None


def test_probe_shows_a_sample_before_adding(unpinned):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server([]))) as client:
            return await integrations.probe(integrations.ServerIn(url="https://mcp.example.org/mcp"), client)
    result = asyncio.run(go())
    assert result["ok"] and result["tool"] == "find_openings" and result["query_arg"] == "keywords"
    assert result["sample"] == [{"title": "Backend Engineer", "company": "Northwind Labs", "location": "Remote (Worldwide)"}]


def test_probe_says_when_the_named_tool_is_missing(unpinned):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(server([]))) as client:
            return await integrations.probe(integrations.ServerIn(url="https://mcp.example.org/mcp", tool="search_jobs"), client)
    result = asyncio.run(go())
    assert not result["ok"] and "no tool called search_jobs" in result["detail"]


@pytest.mark.parametrize("url, words", [("http://mcp.example.org/mcp", "HTTPS"), ("https://127.0.0.1/mcp", ""), ("https://10.0.0.5/mcp", "")])
def test_servers_you_add_must_be_https_and_public(url, words):
    async def go():
        async with httpx.AsyncClient() as client:
            await MCPClient(url, client, pinned=True).start()
    with pytest.raises(MCPError) as err:
        asyncio.run(go())
    assert words in str(err.value)
