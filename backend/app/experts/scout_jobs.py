"""Everything Scout found and scored, strong or weak (Day 18 follow-up).

`found(user_id)` lists recent postings with two numbers and the words that explain them:
* `match`: how well the role fits your resume and target roles (title and skills), before any rule;
* `score`: the final score Scout uses, which is 0 when an eligibility rule blocked the role;
* `blocked`: the rules that held it back (not remote, outside India, and so on), in plain words;
* `verdict`: "strong" (opens a case), "below" (under your bar) or "blocked".
Only your own rows; nothing secret.
"""
from __future__ import annotations

from app.db import get_db

MAX_ROWS = 400


def _source(ats: str, slug: str | None, origin: str | None) -> str:
    from app.services.job_boards import ATS_NAMES, MCP_SOURCES
    if ats == "mcp":
        return MCP_SOURCES[slug].name if slug in MCP_SOURCES else "Job source"
    name = ATS_NAMES.get(ats, ats)
    return f"{name}, found on the web" if origin == "search" else name


def _match(details: dict) -> int | None:
    parts, weights = details.get("components") or {}, details.get("weights") or {}
    total = sum(float(parts[k]) * float(w) for k, w in weights.items() if parts.get(k) is not None and w)
    used = sum(float(w) for k, w in weights.items() if parts.get(k) is not None and w)
    return round(total / used) if used else None


def threshold(user_id: str) -> int:
    from app.services.discovery import load_preferences
    prefs = load_preferences(get_db(user_id), user_id)
    return round(max(prefs.min_match_score, prefs.auto_draft_min_score))


def found(user_id: str, days: int = 14, limit: int = MAX_ROWS) -> dict:
    bar = threshold(user_id)
    rows = get_db(user_id).fetch("""
        select p.id::text, p.company, p.title, coalesce(p.location, ''), p.remote, p.url, coalesce(p.fit_score, 0),
               p.skip_flags, p.matching_details, p.matched_skills, p.missing_skills, p.discovered_at, p.closed_at is not null,
               p.ats, s.slug, s.origin, c.id::text
        from public.job_postings p
        left join public.job_sources s on s.id = p.source_id
        left join public.job_case c on c.user_id = p.user_id and c.posting_id = p.id
        where p.user_id = %s::uuid and p.discovered_at > now() - make_interval(days => %s)
        order by p.fit_score desc nulls last, p.discovered_at desc limit %s""", [user_id, days, limit])
    jobs = []
    for (pid, company, title, location, remote, url, score, flags, details, matched, missing, at, closed,
         ats, slug, origin, case_id) in rows:
        flags = [f for f in (flags or []) if isinstance(f, str)]
        score = round(float(score))
        jobs.append({"id": pid, "company": company or "", "title": title or "", "location": location, "remote": remote,
                     "url": url or "", "score": score, "match": _match(details or {}), "blocked": flags,
                     "verdict": "blocked" if flags else "strong" if score >= bar else "below",
                     "matched": list(matched or [])[:5], "missing": list(missing or [])[:5], "found_at": at,
                     "closed": closed, "source": _source(ats, slug, origin), "case_id": case_id})
    jobs.sort(key=lambda j: (j["score"], j["match"] or 0), reverse=True)
    counts = {v: sum(1 for j in jobs if j["verdict"] == v) for v in ("strong", "below", "blocked")}
    return {"threshold": bar, "days": days, "total": len(jobs), "counts": counts, "jobs": jobs}


def card(user_id: str, rows: int = 12) -> dict:
    """A snapshot for a chat reply: the counts and the best rows, strong or not."""
    data = found(user_id, days=7)
    shown = sorted(data["jobs"], key=lambda j: (j["score"], j["match"] or 0), reverse=True)[:rows]
    return {"kind": "jobs", "threshold": data["threshold"], "days": 7, "total": data["total"], "counts": data["counts"],
            "jobs": [{**j, "found_at": j["found_at"].isoformat() if j["found_at"] else None} for j in shown]}
