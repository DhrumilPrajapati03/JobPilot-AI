"""Hand-offs from the agent browser: a page an expert couldn't get past alone.

An expert reading a page that asks for a CAPTCHA or a sign-in records a hand-off, leaves the
tab open and carries on without that page. You take over in the live view, then either hand
back (the expert runs again for the same case and reads the page you unblocked) or dismiss it.
"""
from __future__ import annotations

from app.db import get_db

NEED = {"captcha": "a check that you're human", "login": "a sign-in"}
_COLS = ("id", "agent", "case_id", "url", "title", "need", "shot", "status", "created_at", "company")


def record(user_id: str, agent: str, case_id: str | None, run_id: str | None, page: dict) -> dict | None:
    """Save a waiting hand-off; None when the same page is already waiting for you."""
    rows = get_db(user_id).fetch("""insert into public.browser_handoff (user_id, agent, case_id, run_id, url, title, need, shot)
                                    values (%s::uuid, %s, %s::uuid, %s::uuid, %s, %s, %s, %s)
                                    on conflict (user_id, agent, url) where status = 'waiting' do nothing returning id::text""",
                                 [user_id, agent, case_id, run_id, page["url"][:2000], page.get("title", "")[:300], page["needs"], page.get("shot", "")])
    return {"id": rows[0][0]} if rows else None


def waiting(user_id: str, agent: str | None = None) -> list[dict]:
    rows = get_db(user_id).fetch("""select h.id::text, h.agent, h.case_id::text, h.url, h.title, h.need, h.shot, h.status, h.created_at, c.company
                                    from public.browser_handoff h left join public.job_case c on c.id = h.case_id
                                    where h.user_id = %s::uuid and h.status = 'waiting' and (%s::text is null or h.agent = %s)
                                    order by h.created_at desc limit 20""", [user_id, agent, agent])
    return [dict(zip(_COLS, r)) for r in rows]


def resolve(user_id: str, handoff_id: str, status: str) -> dict | None:
    rows = get_db(user_id).fetch("""update public.browser_handoff set status = %s, resolved_at = now()
                                    where user_id = %s::uuid and id = %s::uuid and status = 'waiting'
                                    returning agent, case_id::text, url""", [status, user_id, handoff_id])
    return dict(zip(("agent", "case_id", "url"), rows[0])) if rows else None


def hand_back(user_id: str, handoff_id: str) -> dict | None:
    """Mark it handed back and run the expert again for the same case and page."""
    from app.experts.runtime import enqueue_expert
    done = resolve(user_id, handoff_id, "handed_back")
    if done is None:
        return None
    run = enqueue_expert(user_id, done["agent"], case_id=done["case_id"], trigger="hand_back", urls=[done["url"]])
    return {"run_id": run["id"], **done}
