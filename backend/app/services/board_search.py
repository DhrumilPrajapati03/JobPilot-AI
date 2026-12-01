"""Scout's web search (Day 18): finds companies hiring for your roles on public job boards.

Brave searches only the company job-board hosts JobDots can read in full (Lever, Greenhouse,
Ashby, SmartRecruiters) for your target roles, remote and in your country, posted in the last
month. Each board a result links to becomes a followed source (origin 'search'), so the daily
scan reads that company's whole job list and scores it like any board you added yourself.

Queries hold role titles and a place only: never your name, email or anything personal.
Searches and new boards are capped (policy caps scout_searches_per_day and
scout_new_boards_per_day), and boards found this way stop at MAX_SEARCH_BOARDS in total.
"""
from __future__ import annotations

import re

from app.db import get_db
from app.services import brave
from app.services.job_boards import BoardError, _company_from_slug, parse_board

SEARCHABLE = {"greenhouse", "lever", "ashby", "smartrecruiters"}
# Path words that look like a slug but aren't a company.
NOT_COMPANIES = {"embed", "v1", "api", "jobs", "job", "search", "careers", "boards", "job_board", "postings", "apply"}
MAX_SEARCH_BOARDS = 80
MAX_ROLES = 3
_SAFE = re.compile(r"[^\w .+#/&-]")


def queries(roles: list[str], country: str | None) -> list[str]:
    """Search phrases, best first: each role remote, then each role in your country."""
    clean = []
    for role in roles:
        role = " ".join(_SAFE.sub(" ", role or "").split())[:60]
        if role and role.lower() not in {r.lower() for r in clean}:
            clean.append(role)
    clean = clean[:MAX_ROLES]
    place = " ".join(_SAFE.sub(" ", country or "").split())[:40]
    return [f'"{r}" remote' for r in clean] + ([f'"{r}" {place}' for r in clean] if place and place.lower() != "remote" else [])


_TITLE_COMPANY = {"greenhouse": re.compile(r"\bat ([^|–-]{2,60}?)\s*$"), "ashby": re.compile(r"@ ([^|–-]{2,60}?)\s*$"),
                  "lever": re.compile(r"^([^|–-]{2,60}?) [-–] "), "smartrecruiters": re.compile(r"\bat ([^|–-]{2,60}?)\s*$")}


def company_from_title(ats: str, title: str) -> str:
    """The company in a board page's title ("Job Application for X at Acme", "Acme - X", "X @ Acme"), or ""."""
    m = _TITLE_COMPANY[ats].search(title or "") if ats in _TITLE_COMPANY else None
    return m.group(1).strip() if m else ""


def boards_in(results) -> list[tuple[str, str]]:
    """The (ats, slug) of each company board the results link to, in order, once each."""
    return list(_boards_with_names(results))


def _boards_with_names(results) -> dict[tuple[str, str], str]:
    seen: dict[tuple[str, str], str] = {}
    for r in results:
        try:
            ats, slug = parse_board(r.url)
        except BoardError:
            continue
        if ats in SEARCHABLE and slug not in NOT_COMPANIES and len(slug) >= 2 and (ats, slug) not in seen:
            seen[(ats, slug)] = company_from_title(ats, r.title)
    return seen


async def discover(user_id: str, roles: list[str], country: str | None, *, searches: int, new_boards: int,
                   search=None) -> dict:
    """Search, then follow the new boards found. Returns what was searched and added."""
    search = search or brave.web_search
    db = get_db(user_id)
    followed = {(a, s) for a, s in db.fetch("select ats, slug from public.job_sources where user_id = %s::uuid", [user_id])}
    from_search = db.fetch("select count(*) from public.job_sources where user_id = %s::uuid and origin = 'search'", [user_id])[0][0]
    room = max(0, min(new_boards, MAX_SEARCH_BOARDS - from_search))
    found: list[tuple[str, str]] = []
    names: dict[tuple[str, str], str] = {}
    used, errors = 0, []
    for q in queries(roles, country)[:max(0, searches)]:
        if len(found) >= room:
            break
        used += 1
        try:
            results = await search(q, goggles=brave.JOB_BOARDS_ONLY, count=20, freshness="pm", extra_snippets=False)
        except brave.SearchError as exc:
            errors.append(str(exc))
            break
        for board, name in _boards_with_names(results).items():
            if board not in followed and board not in found:
                found.append(board)
                names[board] = name
    added = []
    for ats, slug in found[:room]:
        # Greenhouse reports its real name on the first scan, which fills a blank one.
        company = names.get((ats, slug)) or ("" if ats == "greenhouse" else _company_from_slug(slug))
        row = db.fetch("""insert into public.job_sources (user_id, ats, slug, company, enabled, origin)
                          values (%s::uuid, %s, %s, %s, true, 'search')
                          on conflict (user_id, ats, slug) do nothing returning id::text""",
                       [user_id, ats, slug, company])
        if row:
            added.append({"id": row[0][0], "ats": ats, "slug": slug, "company": company or _company_from_slug(slug)})
    return {"searches": used, "added": added, "errors": errors,
            "full": from_search + len(added) >= MAX_SEARCH_BOARDS}
