"""What each expert knows when you chat with it (Day 17 fix): its own working data, read from
the database, so it answers from facts ("I follow these 20 boards") instead of asking you.

`knowledge(user_id, agent, case_id)` returns a short plain-text block for the prompt. Only
your own rows; nothing secret (no tokens, no message bodies).
"""
from __future__ import annotations

from app.db import get_db
from app.experts import artifacts


def _money(band: dict | None) -> str:
    if not band:
        return ""
    from app.experts.comp_analyst import band_text
    return band_text(band)


def _scout(db, user_id: str) -> list[str]:
    from app.services.job_boards import ATS_NAMES, MCP_SOURCES
    rows = db.fetch("""select ats, slug, enabled, origin, company from public.job_sources where user_id = %s::uuid
                       order by origin, ats, slug""", [user_id])
    labels = {(a, s): c for a, s, e, o, c in rows}
    boards = [(a, s, e, o) for a, s, e, o, c in rows]

    def name(a, s):
        if a == "mcp":
            return f"{MCP_SOURCES[s].name if s in MCP_SOURCES else labels.get((a, s)) or 'Your server'} (MCP job server)"
        return f"{ATS_NAMES.get(a, a)}: {s}"
    mine = [name(a, s) for a, s, e, o in boards if e and o == "you"]
    found = [name(a, s) for a, s, e, o in boards if e and o == "search"]
    sources = [name(a, s) for a, s, e, o in boards if e and o == "mcp"]
    off = [name(a, s) for a, s, e, o in boards if not e]
    week = db.fetch("""select count(*), count(*) filter (where fit_score >= 80), round(avg(fit_score))
                       from public.job_postings where user_id = %s::uuid and discovered_at > now() - interval '7 days'""", [user_id])[0]
    top = db.fetch("""select company, title, round(fit_score), coalesce(location, '') from public.job_postings where user_id = %s::uuid
                      and closed_at is null and discovered_at > now() - interval '7 days' order by fit_score desc limit 5""", [user_id])
    routine = db.fetch("select schedule, last_run_at from public.routine where user_id = %s::uuid and key = 'scout_daily_scan'", [user_id])
    out = [f"Boards you added ({len(mine)} on): " + "; ".join(mine) if mine else "You haven't added boards yourself.",
           f"Boards I found by web search ({len(found)} on): " + "; ".join(found) if found else "I haven't found boards on the web yet.",
           "Job sources (MCP servers) I search for your roles: " + ("; ".join(sources) or "none"),
           *([f"Switched off: {'; '.join(off)}"] if off else []),
           f"This week: {week[0]} new postings, {week[1]} scored 80 or more, average score {week[2] or 0}.",
           "Each daily run: I search the web (Brave) for public company job boards (Lever, Greenhouse, Ashby, SmartRecruiters) "
           "hiring for your target roles, remote and in your country, and follow new ones; then I read every board and source "
           "above and score each posting.",
           "I open a case only for matches scoring at least 80, found in the last 3 days, with no eligibility flags, at most 5 a day.",
           "Best recent matches: " + ("; ".join(f"{t} at {c} ({s}, {(l or 'location not given')[:60]})" for c, t, s, l in top) or "none yet")]
    if routine:
        sched, last = routine[0]
        out.append(f"My daily scan runs at {int((sched or {}).get('hour', 0)):02d}:00 local; last ran {last:%d %b %H:%M} UTC." if last
                   else "My daily scan hasn't run yet.")
    out.append("I never search or scrape LinkedIn, Naukri or Indeed (Indeed's MCP needs a sign-in JobDots doesn't have yet).")
    return out


def _case_artifacts(user_id: str, case_id: str, agent: str) -> list[str]:
    if not case_id:
        return []
    kinds = {"researcher": "company_brief", "comp_analyst": "comp_report", "recon": "contact_list", "tailor": "resume_version",
             "email_outreach": "draft", "connector": "invite_set", "dm_outreach": "dm_set", "interview_buddy": "interview_prep"}
    kind = kinds.get(agent)
    a = artifacts.latest(user_id, case_id, kind) if kind else None
    if not a:
        return [f"I haven't made a {kind.replace('_', ' ')} for this case yet."] if kind else []
    c = a["content"]
    if kind == "company_brief":
        return [f"My brief: {c.get('summary', '')}", "Sources: " + "; ".join(s.get("title") or s.get("url") or "" for s in c.get("sources", [])[:6])]
    if kind == "comp_report":
        return [f"Pay: market {_money(c.get('market')) or 'unknown'}; JD band {_money(c.get('jd_range')) or 'not stated'}; "
                f"suggested ask {_money(c.get('suggested')) or 'none'}. Notes: {' '.join(c.get('notes', []))}"]
    if kind == "contact_list":
        return ["People I found: " + "; ".join(f"{p.get('name')} ({p.get('role_class')}, {p.get('channel') or 'no channel'}"
                                               f"{', suggested' if p.get('suggested') else ''})" for p in c.get("people", [])[:10]) or "nobody"]
    if kind == "resume_version":
        return [f"Resume version {a['version']}: {len(c.get('changes', []))} changes, {len(c.get('rejected', []))} refused, status "
                f"{c.get('status')}; missing from your vault: {', '.join(c.get('missing', [])[:8]) or 'nothing'}"]
    if kind == "draft":
        return [f"Email draft to {c.get('to') or 'no recipient yet'}, subject: {c.get('subject')}"]
    if kind == "invite_set":
        return ["Invitations: " + "; ".join(f"{i['name']} ({i['status']})" for i in c.get("invites", [])) or "none"]
    if kind == "dm_set":
        return ["Messages: " + "; ".join(f"{m['name']} ({m['purpose']}, {m['status']})" for m in c.get("messages", [])) or "none"]
    if kind == "interview_prep":
        return [f"Prep pack: {len(c.get('rounds', []))} rounds; gaps: {', '.join(g['term'] for g in c.get('gaps', [])) or 'none'}"]
    return []


def knowledge(user_id: str, agent: str, case_id: str | None = None) -> str:
    db = get_db(user_id)
    lines: list[str] = []
    if agent == "scout":
        lines = _scout(db, user_id)
    elif agent == "inbox":
        rows = db.fetch("""select m.kind, m.from_name, m.from_email, m.subject, m.received_at, c.company from public.inbox_message m
                           left join public.job_case c on c.id = m.case_id where m.user_id = %s::uuid order by m.received_at desc limit 8""",
                        [user_id])
        lines = ["I check Gmail every 30 minutes, only for mail from people and companies you emailed through JobDots, "
                 "plus LinkedIn's 'accepted your invitation' emails."]
        lines += [f"Recent: {k} from {n or e} ({c or 'no case'}): {s} ({at:%d %b})" for k, n, e, s, at, c in rows] or ["Nothing handled yet."]
    elif agent == "supervisor":
        rows = db.fetch("""select company, role, stage from public.job_case where user_id = %s::uuid and not legacy and status = 'open'
                           order by updated_at desc limit 25""", [user_id])
        waiting = db.fetch("""select kind, count(*) from public.action where user_id = %s::uuid and status = 'reviewed' group by kind""", [user_id])
        lines = ["Pipeline per case: research, pay, people, resume, email, LinkedIn invitations, referral asks.",
                 "Cases: " + "; ".join(f"{c} ({r}): {s}" for c, r, s in rows) if rows else "No open cases.",
                 "Waiting for your approval: " + (", ".join(f"{n} {k.replace('_', ' ')}" for k, n in waiting) or "nothing")]
    lines += _case_artifacts(user_id, case_id, agent) if case_id else []
    return "\n".join(f"- {x}" for x in lines if x)
