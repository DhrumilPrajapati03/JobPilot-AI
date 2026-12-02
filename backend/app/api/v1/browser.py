"""The agent browser: is it up, what it's showing, its screenshots, and hand-offs waiting for you."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from app.config import settings
from app.db import get_db
from app.experts import handoffs
from app.services import agent_browser
from app.services.auth import CurrentUser, get_current_user

router = APIRouter()


def recent_pages(user_id: str, agent: str | None, limit: int = 8) -> list[dict]:
    """Pages experts read through the browser lately, newest first, with their screenshots."""
    rows = get_db(user_id).fetch("""select s.agent, s.summary, s.at, coalesce(s.detail->'result'->>'shot', s.detail->>'shot'),
                                           coalesce(s.detail->'result'->>'url', s.detail->>'url'), s.run_id::text
                                    from public.run_step s where s.user_id = %s::uuid and (%s::text is null or s.agent = %s)
                                      and coalesce(s.detail->'result'->>'shot', s.detail->>'shot') is not null
                                    order by s.at desc limit %s""", [user_id, agent, agent, limit])
    return [dict(zip(("agent", "summary", "at", "shot", "url", "run_id"), r)) for r in rows]


@router.get("")
async def browser_status(agent: str | None = Query(default=None, max_length=40), user: CurrentUser = Depends(get_current_user)):
    state = await agent_browser.status()
    pages, waiting = await asyncio.gather(asyncio.to_thread(recent_pages, user.id, agent), asyncio.to_thread(handoffs.waiting, user.id, agent))
    view = {"view_url": settings.BROWSER_VIEW_URL, "password": settings.BROWSER_VIEW_PASSWORD} if state["reachable"] and settings.BROWSER_VIEW_PASSWORD else {}
    return {**state, **view, "recent": pages, "handoffs": waiting}


@router.get("/shot/{name}")
async def screenshot(name: str, user: CurrentUser = Depends(get_current_user)):
    path = agent_browser.shot_path(user.id, name)
    if path is None:
        raise HTTPException(404, "That screenshot is gone (JobDots keeps the latest 300).")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/handoffs/{handoff_id}/back")
async def hand_back(handoff_id: str, user: CurrentUser = Depends(get_current_user)):
    done = await asyncio.to_thread(handoffs.hand_back, user.id, handoff_id)
    if done is None:
        raise HTTPException(404, "That hand-off was already handled.")
    return done


@router.post("/handoffs/{handoff_id}/dismiss")
async def dismiss(handoff_id: str, user: CurrentUser = Depends(get_current_user)):
    if await asyncio.to_thread(handoffs.resolve, user.id, handoff_id, "dismissed") is None:
        raise HTTPException(404, "That hand-off was already handled.")
    return {"ok": True}
