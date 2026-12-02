"""The live view of the experts (Dashboard): what each one is doing, who handed work to whom,
a stream of their steps, and the gauges (tokens, spend, runs, models).

`live(user_id, after)` is polled every couple of seconds; `after` is the last step id the page
has, so each poll returns only new steps. Only your own rows; step summaries are the same
plain words the threads show, never secrets or message bodies.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from app.db import get_db

FLOW_MINUTES = 30
STREAM_LIMIT = 80
_AFTER = re.compile(r":after:([0-9a-f-]{36})")


def _flows(db, user_id: str) -> list[dict]:
    """Hand-offs in the last FLOW_MINUTES: Scout or Inbox to Supervisor, Supervisor to an expert,
    and an expert reporting back to Supervisor. Newest first."""
    rows = db.fetch("""select r.id::text, r.inputs->>'agent', r.inputs->>'trigger', r.idempotency_key, r.status, r.created_at, c.company
                       from public.agent_runs r left join public.job_case c on c.id = r.case_id
                       where r.user_id = %s::uuid and r.kind = 'agent' and r.created_at > now() - make_interval(mins => %s)
                       order by r.created_at desc limit 60""", [user_id, FLOW_MINUTES])
    finished = {m.group(1) for *_, key, _s, _a, _c in rows if (m := _AFTER.search(key or ""))}
    agent_of = dict(db.fetch("select id::text, inputs->>'agent' from public.agent_runs where id = any(%s::uuid[])",
                             [list(finished)])) if finished else {}
    flows = []
    for _rid, agent, trigger, key, status, at, company in rows:
        if trigger == "routed":
            source = "supervisor"
        elif trigger == "case_created":
            source = "scout"
        elif trigger == "expert_done" and (m := _AFTER.search(key or "")):
            source = agent_of.get(m.group(1)) or ""
        elif trigger in ("form_questions",):
            source = "applicant" if agent == "answerer" else ""
        else:
            continue
        if source and agent and source != agent:
            flows.append({"from": source, "to": agent, "status": status, "at": at, "company": company})
    return flows


def _stream(db, user_id: str, after: int) -> list[dict]:
    rows = db.fetch("""select s.id, s.at, s.agent, s.kind, s.summary, s.case_id::text, c.company from public.run_step s
                       left join public.job_case c on c.id = s.case_id
                       where s.user_id = %s::uuid and s.id > %s and s.kind <> 'tool_result'
                       order by s.id desc limit %s""", [user_id, after, STREAM_LIMIT])
    return [{"id": i, "at": at, "agent": agent, "kind": kind, "summary": summary, "case_id": case_id, "company": company}
            for i, at, agent, kind, summary, case_id, company in reversed(rows)]


def _gauges(db, user_id: str) -> dict:
    now = datetime.now(timezone.utc)
    day, hour = now - timedelta(hours=24), now - timedelta(hours=1)
    tokens = db.fetch("""select coalesce(sum(tokens) filter (where at > %s), 0), coalesce(sum(tokens) filter (where at > %s), 0),
                                count(*) filter (where at > %s)
                         from public.run_step where user_id = %s::uuid and at > %s""", [day, hour, hour, user_id, day])[0]
    runs = dict(db.fetch("""select status, count(*) from public.agent_runs where user_id = %s::uuid
                            and (status in ('queued','running','retry_wait') or updated_at > %s) group by status""", [user_id, hour]))
    models = db.fetch("""select detail->>'model', count(*), coalesce(sum(tokens), 0) from public.run_step
                         where user_id = %s::uuid and kind = 'llm' and at > %s and detail ? 'model'
                         group by 1 order by 3 desc limit 6""", [user_id, day])
    spend = None
    try:
        from app.core import budgets
        month = budgets.month_status(user_id)
        spend = {"usd_used": round(month.used["usd"], 4), "usd_limit": month.limits["usd"]}
    except Exception:
        spend = None
    return {"tokens_day": int(tokens[0]), "tokens_hour": int(tokens[1]), "steps_hour": int(tokens[2]),
            "working": int(runs.get("running", 0)), "waiting": int(runs.get("queued", 0) + runs.get("retry_wait", 0)),
            "finished_hour": int(runs.get("succeeded", 0)), "failed_hour": int(runs.get("failed", 0)),
            "models": [{"model": m, "calls": int(n), "tokens": int(t)} for m, n, t in models], "spend": spend}


def live(user_id: str, after: int = 0) -> dict:
    db = get_db(user_id)
    return {"flows": _flows(db, user_id), "stream": _stream(db, user_id, max(0, after)), "gauges": _gauges(db, user_id),
            "at": datetime.now(timezone.utc)}
