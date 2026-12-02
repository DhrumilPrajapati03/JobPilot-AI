"""Integrations: every connection JobDots uses and whether it works, plus your own MCP job servers.

Status only, never secret values: a key is "present" or "missing". Google, Telegram, the model
provider, Brave and Hunter are set up outside the app (scripts and .env); job sources and MCP
servers are added here. An MCP server you add must be HTTPS and public; every call to it is
re-checked and pinned to the checked address (see MCPClient pinned mode). Scout only calls its
search tool, read-only, with your target role as the query.
"""
from __future__ import annotations

import asyncio
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.db import get_db
from app.services.auth import CurrentUser, get_current_user
from app.services.job_boards import MCP_SOURCES, custom_source, find_jobs
from app.services.mcp_client import MCPClient, MCPError

router = APIRouter()
MAX_CUSTOM = 5
_SEARCH_WORDS = ("search", "find", "list", "query", "jobs")
_QUERY_ARGS = ("query", "q", "keywords", "keyword", "search", "role", "title", "term")


def _google(db, user_id: str, now: datetime) -> dict:
    rows = db.fetch("select status, scopes, expires_hint from public.connection where user_id = %s::uuid and provider = 'google'", [user_id])
    if not rows:
        return {"status": "off", "detail": "Not connected. Run python scripts/connect_google.py connect."}
    status, scopes, expires = rows[0]
    missing = [name for s, name in (("gmail.send", "sending"), ("gmail.readonly", "reading"), ("calendar.events", "calendar"))
               if not any(x.endswith(s) for x in scopes or [])]
    if status != "active":
        return {"status": "broken", "detail": "The connection expired. Reconnect with scripts/connect_google.py."}
    if missing:
        return {"status": "partial", "detail": f"Connected, but without {', '.join(missing)}. Reconnect to grant it."}
    if expires and expires - now < timedelta(days=1):
        return {"status": "partial", "detail": f"Works until {expires:%d %b} (Google testing mode). Reconnect before then."}
    return {"status": "on", "detail": "Gmail sending, reading and Calendar."}


def _browser() -> dict:
    from app.services import agent_browser
    if not agent_browser.configured() or not settings.BROWSER_VIEW_PASSWORD:
        return {"status": "off", "detail": "Not set up. Run python scripts/setup_agent_browser.py, then docker compose --profile browser up -d --build."}
    try:
        up = asyncio.run(agent_browser.status())["reachable"]
    except Exception:
        up = False
    return {"status": "on", "detail": "Running. Watch it from an expert's page."} if up else         {"status": "broken", "detail": "Not running. Start it: docker compose --profile browser up -d. Experts read pages without it meanwhile."}


def overview(user_id: str) -> dict:
    db, now = get_db(user_id), datetime.now(timezone.utc)
    from app.experts.memory import model_options
    models = model_options()
    services = [
        {"key": "google", "name": "Google", "does": "Inbox reads replies, emails go out after you approve, interviews land on your calendar.",
         **_google(db, user_id, now)},
        {"key": "telegram", "name": "Telegram", "does": "Approve drafts and get alerts on your phone.",
         **({"status": "on", "detail": "Linked to your chat."} if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID
            else {"status": "off", "detail": "Not linked. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env."})},
        {"key": "models", "name": "Groq models", "does": "The experts think and write with these.",
         **({"status": "on", "detail": f"{len(models)} models available: " + ", ".join(m.split('/')[-1] for m in models)} if settings.GROQ_API_KEY
            else {"status": "off", "detail": "No GROQ_API_KEY in .env: experts can't write."})},
        {"key": "brave", "name": "Brave Search", "does": "Scout finds job boards on the web; Recon and Comp Analyst search.",
         **({"status": "on", "detail": "Key present."} if settings.BRAVE_API_KEY else {"status": "off", "detail": "No BRAVE_API_KEY in .env."})},
        {"key": "browser", "name": "Agent browser", "does": "Researcher reads pages in a real browser you can watch and take over.",
         **_browser()},
        {"key": "hunter", "name": "Hunter", "does": "Recon checks work email addresses.",
         **({"status": "on", "detail": "Key present."} if settings.HUNTER_API_KEY else {"status": "off", "detail": "No HUNTER_API_KEY in .env: Recon guesses patterns only."})},
    ]
    rows = db.fetch("""select id::text, slug, company, enabled, config, last_scanned_at, last_error, job_count from public.job_sources
                       where user_id = %s::uuid and ats = 'mcp' order by created_at""", [user_id])
    servers = []
    for sid, slug, company, enabled, config, scanned, error, count in rows:
        config = config or {}
        builtin = MCP_SOURCES.get(slug)
        servers.append({"id": sid, "name": builtin.name if builtin else config.get("name") or company, "url": builtin.url if builtin else config.get("url", ""),
                        "tool": config.get("tool", "search_jobs" if builtin else ""), "builtin": builtin is not None, "enabled": enabled,
                        "last_scanned_at": scanned, "error": (error or "").splitlines()[0][:200] if error else "", "jobs": count or 0})
    return {"services": services, "mcp": servers, "max_custom": MAX_CUSTOM}


@router.get("")
async def list_integrations(user: CurrentUser = Depends(get_current_user)):
    return await asyncio.to_thread(overview, user.id)


class ServerIn(BaseModel):
    url: str = Field(min_length=8, max_length=300)
    name: str = Field(default="", max_length=60)
    tool: str = Field(default="", max_length=80)
    query_arg: str = Field(default="", max_length=40)


def pick_tool(tools: list[dict]) -> tuple[str, str]:
    """The tool that searches jobs and the argument that takes the role, best guess."""
    def score(t: dict) -> int:
        text = f"{t.get('name', '')} {t.get('description', '')}".lower()
        return sum(w in text for w in _SEARCH_WORDS) + 2 * ("job" in text)
    ranked = sorted(tools, key=score, reverse=True)
    if not ranked or score(ranked[0]) == 0:
        return "", ""
    tool = ranked[0]
    props = list(((tool.get("inputSchema") or {}).get("properties") or {}).keys())
    arg = next((a for a in _QUERY_ARGS if a in props), next((p for p in props if isinstance(p, str)), ""))
    return tool.get("name", ""), arg


async def probe(body: ServerIn, client: httpx.AsyncClient | None = None) -> dict:
    """Connect, list the tools, and try one search so you see what Scout would get."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=20)
    try:
        server = MCPClient(body.url.strip(), client, pinned=True)
        info = await server.start()
        tools = await server.tools()
        tool, arg = pick_tool(tools)
        if body.tool.strip():                      # you named the tool: take its query argument from its schema
            tool, arg = body.tool.strip(), pick_tool([t for t in tools if t.get("name") == body.tool.strip()])[1]
        arg = body.query_arg.strip() or arg
        names = [t.get("name", "") for t in tools][:30]
        if not tool:
            return {"ok": False, "server": (info.get("serverInfo") or {}).get("name", ""), "tools": names, "tool": "", "query_arg": "",
                    "sample": [], "detail": "This server has no tool that looks like a job search. Pick one by name."}
        if tool not in names:
            return {"ok": False, "server": (info.get("serverInfo") or {}).get("name", ""), "tools": names, "tool": tool, "query_arg": arg,
                    "sample": [], "detail": f"The server has no tool called {tool}."}
        source = custom_source("custom-test", {"url": body.url, "tool": tool, "query_arg": arg or "query"})
        found = find_jobs(await server.call(tool, {arg or "query": "software engineer"}))
        sample = [p for p in (source.posting(j) for j in found[:20]) if p.title][:5]
        return {"ok": bool(sample), "server": (info.get("serverInfo") or {}).get("name", ""), "tools": names, "tool": tool, "query_arg": arg or "query",
                "sample": [{"title": p.title, "company": p.company, "location": p.location} for p in sample],
                "detail": f"Found {len(found)} jobs for a test search." if sample else
                          "Connected, but a test search returned no jobs JobDots can read."}
    except MCPError as exc:
        return {"ok": False, "server": "", "tools": [], "tool": "", "query_arg": "", "sample": [], "detail": str(exc)}
    finally:
        if own:
            await client.aclose()


@router.post("/mcp/test")
async def test_server(body: ServerIn, user: CurrentUser = Depends(get_current_user)):
    return await probe(body)


@router.post("/mcp", status_code=201)
async def add_server(body: ServerIn, user: CurrentUser = Depends(get_current_user)):
    """Test the server, then add it as a job source Scout searches on every scan."""
    result = await probe(body)
    if not result["ok"]:
        raise HTTPException(400, result["detail"])
    db = get_db(user.id)
    rows = await asyncio.to_thread(db.fetch, "select config->>'url' from public.job_sources where user_id = %s::uuid and ats = 'mcp' and slug like 'custom-%%'", [user.id])
    if any(r[0] == body.url.strip() for r in rows):
        raise HTTPException(409, "You already added this server.")
    if len(rows) >= MAX_CUSTOM:
        raise HTTPException(400, f"You can add up to {MAX_CUSTOM} servers. Remove one first.")
    from psycopg.types.json import Jsonb
    name = body.name.strip() or result["server"] or "Your MCP server"
    config = {"name": name, "url": body.url.strip(), "tool": result["tool"], "query_arg": result["query_arg"]}
    row = await asyncio.to_thread(db.fetch, """insert into public.job_sources (user_id, ats, slug, company, enabled, origin, config)
                                                values (%s::uuid, 'mcp', %s, %s, true, 'you', %s) returning id::text""",
                                  [user.id, f"custom-{secrets.token_hex(4)}", name, Jsonb(config)])
    return {"id": row[0][0], **config}


@router.delete("/mcp/{source_id}", status_code=204)
async def remove_server(source_id: str, user: CurrentUser = Depends(get_current_user)):
    gone = await asyncio.to_thread(get_db(user.id).fetch, """delete from public.job_sources where user_id = %s::uuid and id = %s::uuid
                                                             and ats = 'mcp' and slug like 'custom-%%' returning id""", [user.id, source_id])
    if not gone:
        raise HTTPException(404, "No server of yours with that id. Built-in sources can be paused, not removed.")


# --- web push ---------------------------------------------------------------------------------

class PushIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000)
    p256dh: str = Field(min_length=40, max_length=200)
    auth: str = Field(min_length=10, max_length=60)
    label: str = Field(default="", max_length=80)


class PushOut(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000)


@router.get("/push")
async def push_status(user: CurrentUser = Depends(get_current_user)):
    from app.services import web_push
    subs = await asyncio.to_thread(web_push.subscriptions, user.id) if web_push.configured() else []
    return {"configured": web_push.configured(), "public_key": web_push.public_key(),
            "browsers": [{"endpoint": s["endpoint"], "label": s["label"], "since": s["created_at"], "last_ok_at": s["last_ok_at"]} for s in subs]}


@router.post("/push", status_code=201)
async def push_subscribe(body: PushIn, user: CurrentUser = Depends(get_current_user)):
    from app.services import web_push
    if not web_push.configured():
        raise HTTPException(503, "Notifications aren't set up: run python scripts/make_push_key.py, then restart.")
    try:
        await asyncio.to_thread(web_push.subscribe, user.id, body.endpoint, body.p256dh, body.auth, body.label)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/push/off")
async def push_unsubscribe(body: PushOut, user: CurrentUser = Depends(get_current_user)):
    from app.services import web_push
    return {"removed": await asyncio.to_thread(web_push.unsubscribe, user.id, body.endpoint)}


@router.post("/push/test")
async def push_test(user: CurrentUser = Depends(get_current_user)):
    from app.services import web_push
    message = {"key": f"test:{secrets.token_hex(4)}", "title": "JobDots notifications work", "url": "/integrations",
               "body": "You'll hear here when a draft needs you, a recruiter replies or an expert keeps failing.", "tag": "test"}
    result = await asyncio.to_thread(web_push.deliver, user.id, [message], record=False)
    if not result["browsers"]:
        raise HTTPException(400, "Turn notifications on in this browser first.")
    return result
