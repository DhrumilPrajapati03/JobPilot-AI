"""Chat with an expert (Day 17): one thread per expert, with its work shown live in the thread.

You write to an expert in plain words. It answers in its role, knowing your open cases, what
it did lately and what's waiting for you. When you ask it to do something it can do, its
reply starts the real run (the same runs as the case buttons), and the thread shows that
run's steps as they happen.

What a chat can start is fixed by code (`CAN`), not by the model: each expert can only run
itself, on one of your cases (or none, for Scout and Inbox). Supervisor can also open a case
from a pasted job description. Everything a run produces still goes through the Reviewer,
policy.yaml and your approval.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone

from pydantic import BaseModel

from app.core import cases
from app.db import get_db
from app.services import llm

# What each expert can start from chat: "case" (needs a case), "none" (no case), "jd" (new case from a JD).
CAN = {"supervisor": {"case", "jd"}, "scout": {"none"}, "researcher": {"case"}, "comp_analyst": {"case"}, "recon": {"case"},
       "tailor": {"case"}, "email_outreach": {"case"}, "connector": {"case"}, "dm_outreach": {"case", "none"},
       "answerer": set(), "applicant": set(), "reviewer": set(), "inbox": {"none"}, "interview_buddy": {"case"}}
HOW = {"answerer": "I answer application forms from the side panel: open a form, then 'Read this form's questions'.",
       "applicant": "I fill forms from the side panel: 'Fill the form' after the Answerer has answered.",
       "reviewer": "I check every draft before you see it; I don't run on my own."}

PROMPT = """You are {name}, one of the experts in JobDots, a job-search assistant for one person.
Your role: {role}. {description}
Talk like a capable colleague: short, specific, plain words, no emojis. Keep replies under 70
words: two or three sentences, no long lists. Never write ids or codes of any kind. Answer from
the facts below only; if you don't know, say what you'd need.{cards}
Only start work (run=true) when the person clearly asks for it now; questions get answers, not runs.
Work you do on a schedule already happens by itself: say so instead of running again.
If the person asks you to do your work and you can, set run=true and choose the case it is for
(case_id from the list) {extra}. If you can't do it from chat, say how instead.
Never claim to have sent, applied or contacted anyone: other steps and the person's approval do that.

What you know (your own data; answer from it, never ask the person for it):
{knowledge}

What you remember about the person (follow it):
{memories}
If the person tells you something lasting about how they want you to work or what they want
(always, never, prefer, remember), put it in remember as one short sentence about them, for
example "Wants remote roles in Europe too". Otherwise leave remember empty.

What you did recently:
{steps}

Open cases (id | company | role | stage):
{cases}

Waiting for the person's approval: {waiting}"""


class Turn(BaseModel):
    reply: str = ""
    run: bool = False
    case_id: str = ""
    jd_text: str = ""
    show_jobs: bool = False
    remember: str = ""


# Typed cards an expert can attach to its reply (rendered by the app, not written as prose).
CARDS = {"scout": "\nWhen the person wants to see jobs (found, matches, low scores, all of them), set show_jobs=true and "
                  "write one or two sentences only: a table under your reply lists every job with its score and why."}
_ID = re.compile(r"\(?\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b\)?,?\s*", re.I)
_JOBS_ASK = re.compile(r"\b(show|list|see|which|what)\b.*\b(jobs?|found|matches|postings|roles|scores?)\b", re.I)


def clean_reply(text: str) -> str:
    """No ids in what you read, ever."""
    return re.sub(r"[ \t]{2,}", " ", _ID.sub("", text or "")).strip()


def _context(user_id: str, agent: str) -> tuple[str, str, int]:
    db = get_db(user_id)
    steps = db.fetch("""select summary, at from public.run_step where user_id = %s::uuid and agent = %s
                        and kind in ('note','artifact','tool','llm','blocked') order by at desc limit 12""", [user_id, agent])
    open_cases = db.fetch("""select id::text, company, role, stage from public.job_case where user_id = %s::uuid and not legacy
                             and status = 'open' order by updated_at desc limit 25""", [user_id])
    waiting = db.fetch("select count(*) from public.action where user_id = %s::uuid and status = 'reviewed'", [user_id])[0][0]
    return ("\n".join(f"- {s} ({a:%d %b %H:%M})" for s, a in reversed(steps)) or "(nothing yet)",
            "\n".join(" | ".join(str(x) for x in r) for r in open_cases) or "(no open cases)", waiting)


def thread(user_id: str, agent: str, after: int = 0, limit: int = 60) -> dict:
    """Messages (newest last) and, for each run a reply started or a routine ran, its live steps."""
    db = get_db(user_id)
    rows = db.fetch("""select id, role, text, case_id::text, run_id::text, created_at, card, reaction from public.expert_message
                       where user_id = %s::uuid and agent = %s and id > %s order by id desc limit %s""", [user_id, agent, after, limit])
    messages = [dict(zip(("id", "role", "text", "case_id", "run_id", "at", "card", "reaction"), r)) for r in reversed(rows)]
    for m in messages:
        if m["role"] == "expert":
            m["text"] = clean_reply(m["text"])
    # Work the expert did on its own (routines, Supervisor hand-offs) also belongs in its thread.
    own = db.fetch("""select r.id::text, r.created_at, r.case_id::text from public.agent_runs r where r.user_id = %s::uuid
                      and r.kind = 'agent' and r.inputs->>'agent' = %s and r.created_at > now() - interval '7 days'
                      and not exists (select 1 from public.expert_message m where m.run_id = r.id)
                      order by r.created_at desc limit 15""", [user_id, agent])
    run_ids = [m["run_id"] for m in messages if m["run_id"]] + [r[0] for r in own]
    runs = {}
    if run_ids:
        for rid, status, last_error, updated in db.fetch("""select id::text, status, last_error, updated_at from public.agent_runs
                                                          where id = any(%s::uuid[])""", [run_ids]):
            runs[rid] = {"id": rid, "status": status, "error": (last_error or "").splitlines()[0][:240] if last_error else "",
                         "updated_at": updated, "steps": []}
        for rid, kind, summary, at in db.fetch("""select run_id::text, kind, summary, at from public.run_step where run_id = any(%s::uuid[])
                                                and kind <> 'tool_result' order by at, id""", [run_ids]):
            if rid in runs and len(runs[rid]["steps"]) < 40:
                runs[rid]["steps"].append({"kind": kind, "summary": summary, "at": at})
    companies = dict(db.fetch("select id::text, company from public.job_case where user_id = %s::uuid", [user_id]))
    activity = [{"run_id": rid, "at": at, "case_id": cid, "company": companies.get(cid)} for rid, at, cid in own]
    for m in messages:
        m["company"] = companies.get(m["case_id"]) if m["case_id"] else None
    return {"messages": messages, "runs": runs, "activity": activity}


def _save(user_id: str, agent: str, role: str, text: str, case_id: str | None = None, run_id: str | None = None,
          card: dict | None = None) -> dict:
    from psycopg.types.json import Jsonb
    row = get_db(user_id).fetch("""insert into public.expert_message (user_id, agent, role, text, case_id, run_id, card)
                                   values (%s::uuid, %s, %s, %s, %s::uuid, %s::uuid, %s) returning id""",
                                [user_id, agent, role, text[:4000], case_id, run_id, Jsonb(card) if card else None])
    return {"id": row[0][0]}


async def start(user_id: str, agent: str, case_id: str | None, jd_text: str = "") -> tuple[str | None, str | None]:
    """Start the expert's real run. Returns (run_id, case_id)."""
    from app.experts.runtime import enqueue_expert
    if agent == "supervisor" and jd_text.strip() and len(jd_text.strip()) >= 200:
        from app.agents.jd_parser import JDParserAgent
        analysis = await JDParserAgent().parse(jd_text=jd_text)
        case = await asyncio.to_thread(cases.create_case, user_id, company=analysis.company or "Unknown company",
                                       role=analysis.role or "", jd_text=jd_text, actor="user")
        case_id = case["id"]
    inputs = {"task": "poll"} if agent == "inbox" else {"task": "after_accept"} if agent == "dm_outreach" and not case_id else {}
    run = await asyncio.to_thread(enqueue_expert, user_id, agent, case_id=case_id, trigger="chat", **inputs)
    return run["id"], case_id


async def reply(user_id: str, spec, text: str, case_hint: str | None = None) -> dict:
    """Store your message, answer it, and start the work when asked. Returns the expert's message."""
    agent = spec.id
    await asyncio.to_thread(_save, user_id, agent, "user", text, case_hint)
    steps, open_cases, waiting = await asyncio.to_thread(_context, user_id, agent)
    can = CAN.get(agent, {"case"} if spec.owner == "user" and spec.status == "active" else set())
    extra = ("or put a pasted job description in jd_text to open a new case" if "jd" in can else
             "or leave case_id empty when the work isn't for one case" if "none" in can else
             "" if can else "; you can't start work from chat")
    from app.experts import memory
    from app.experts.chat_knowledge import knowledge
    try:
        remembered = "\n".join(f"- {m}" for m in await asyncio.to_thread(memory.recall, user_id, agent, text))
    except Exception:
        remembered = ""
    try:
        known = await asyncio.to_thread(knowledge, user_id, agent, case_hint)
    except Exception:
        known = ""
    system = PROMPT.format(name=spec.name, role=spec.role, description=spec.description or "", extra=extra, steps=steps,
                           cases=open_cases, waiting=waiting, knowledge=known or "(nothing beyond the lists below)",
                           cards=CARDS.get(agent, ""), memories=remembered or "(nothing yet)")
    if case_hint:
        system += f"\n\nThe person is asking about case {case_hint}."
    from app.experts.researcher import chat_model
    try:
        with llm.usage_meter():
            turn = await llm.with_structured(chat_model(spec), Turn).ainvoke([llm.SystemMessage(system), llm.HumanMessage(text[:6000])])
    except Exception as exc:
        turn = Turn(reply=f"I couldn't think that through just now ({type(exc).__name__}). Try again in a minute.")
    run_id, case_id = None, None
    if turn.run and can:
        known = {line.split(" | ")[0] for line in open_cases.splitlines()}
        wanted = (turn.case_id or case_hint or "").strip()
        if "jd" in can and turn.jd_text.strip():
            run_id, case_id = await start(user_id, agent, None, turn.jd_text)
        elif "case" in can and wanted in known:
            run_id, case_id = await start(user_id, agent, wanted)
        elif "none" in can and not wanted:
            run_id, case_id = await start(user_id, agent, None)
        elif "case" in can:
            turn.reply = (turn.reply + "\n\nWhich case? Pick one above the box and ask again.").strip()
    elif turn.run and not can:
        turn.reply = HOW.get(agent, turn.reply)
    card = None
    if agent == "scout" and (turn.show_jobs or _JOBS_ASK.search(text)) and not run_id:
        from app.experts import scout_jobs
        card = await asyncio.to_thread(scout_jobs.card, user_id)
    turn.reply = clean_reply(turn.reply)
    if card:                                   # the table says it; the reply is one plain sentence
        first = re.split(r"(?<=[.!?])\s|\n", turn.reply.strip(), maxsplit=1)[0] if turn.reply.strip() else ""
        c = card["counts"]
        turn.reply = first if first and "|" not in first and len(first) <= 220 else (
            f"I scored {card['total']} jobs in the last {card['days']} days: {c['strong']} strong, {c['below']} below your bar, "
            f"{c['blocked']} held back by your rules.")
    if not turn.reply:
        turn.reply = "On it." if run_id else "Here's what I found." if card else "Could you say a bit more?"
    if turn.remember.strip() and memory.sounds_lasting(text):
        kept = await asyncio.to_thread(memory.add, user_id, agent, turn.remember.strip()[:300], "chat")
        if kept and card is None:
            card = {"kind": "memory", "text": kept["text"]}
    saved = await asyncio.to_thread(_save, user_id, agent, "expert", turn.reply, case_id, run_id, card)
    return {"id": saved["id"], "text": turn.reply, "run_id": run_id, "case_id": case_id, "card": card,
            "at": datetime.now(timezone.utc).isoformat()}
