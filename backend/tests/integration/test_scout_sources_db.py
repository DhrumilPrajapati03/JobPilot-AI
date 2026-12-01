"""Day 18 on the throwaway Postgres: Scout's web search follows new company boards (origin
'search') within its caps, the migration accepts MCP sources, and Scout's chat knowledge names
both. Search and scan are faked; companies are fictional."""
import asyncio
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.db import get_db  # noqa: E402
from app.experts import runtime, scout, spec  # noqa: E402
from app.experts.chat_knowledge import knowledge  # noqa: E402
from app.services import board_search, brave, discovery  # noqa: E402
from app.services.brave import Result  # noqa: E402


@pytest.fixture()
def owner():
    uid = str(uuid.uuid4())
    db = get_db()
    db.fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    spec.sync_builtins(db)
    yield uid
    db.fetch("delete from auth.users where id = %s::uuid", [uid])


def ctx_for(owner, agent):
    return runtime.ExpertContext(owner, spec.load_spec(get_db(), agent), None, {})


def fake_search(pages):
    asked = []

    async def search(query, **kw):
        asked.append((query, kw.get("goggles"), kw.get("freshness")))
        return pages.get(query, [])
    return search, asked


def sources(uid):
    return get_db().fetch("select ats, slug, origin, enabled from public.job_sources where user_id = %s::uuid order by ats, slug", [uid])


def test_web_search_follows_new_boards_once(owner):
    get_db().fetch("insert into public.job_sources (user_id, ats, slug, company) values (%s::uuid, 'lever', 'acme', 'Acme')", [owner])
    search, asked = fake_search({'"ML Engineer" remote': [Result("https://jobs.lever.co/acme/1", "ML Engineer"),     # already followed
                                                          Result("https://jobs.ashbyhq.com/globex/2", "ML Engineer")],
                                 '"ML Engineer" India': [Result("https://job-boards.greenhouse.io/initech/jobs/3", "ML Engineer"),
                                                         Result("https://jobs.ashbyhq.com/globex/4", "ML Engineer")]})
    out = asyncio.run(board_search.discover(owner, ["ML Engineer"], "India", searches=5, new_boards=10, search=search))
    assert [(b["ats"], b["slug"]) for b in out["added"]] == [("ashby", "globex"), ("greenhouse", "initech")]
    assert out["searches"] == 2 and all(g == brave.JOB_BOARDS_ONLY and f == "pm" for _, g, f in asked)
    assert sources(owner) == [("ashby", "globex", "search", True), ("greenhouse", "initech", "search", True),
                              ("lever", "acme", "you", True)]
    again = asyncio.run(board_search.discover(owner, ["ML Engineer"], "India", searches=5, new_boards=10, search=search))
    assert again["added"] == []


def test_new_boards_stop_at_the_cap(owner):
    search, asked = fake_search({'"ML Engineer" remote': [Result(f"https://jobs.lever.co/co{i}/1", "x") for i in range(5)]})
    out = asyncio.run(board_search.discover(owner, ["ML Engineer"], "India", searches=5, new_boards=2, search=search))
    assert len(out["added"]) == 2 and len(asked) == 1                         # stopped searching once full


def test_mcp_sources_are_allowed_and_known_to_scout(owner):
    get_db().fetch("""insert into public.job_sources (user_id, ats, slug, company, origin) values
                      (%s::uuid, 'mcp', 'jobicy', 'Jobicy', 'mcp'), (%s::uuid, 'ashby', 'globex', 'Globex', 'search')""", [owner, owner])
    k = knowledge(owner, "scout")
    assert "Jobicy (MCP job server)" in k and "found by web search (1 on): Ashby: globex" in k


def test_scout_searches_before_scanning_within_the_daily_cap(owner, monkeypatch):
    order = []

    async def scan(db, user_id, **kw):
        order.append("scan")
        return {"new": 0}

    async def discover(user_id, roles, country, *, searches, new_boards, search=None):
        order.append(("search", searches, new_boards))
        return {"searches": searches, "added": [{"ats": "ashby", "slug": "globex", "company": "Globex"}], "errors": []}
    monkeypatch.setattr(discovery, "scan_user", scan)
    monkeypatch.setattr(brave, "configured", lambda: True)
    monkeypatch.setattr(board_search, "discover", discover)
    first = asyncio.run(runtime.run_expert(ctx_for(owner, "scout")))
    assert order == [("search", 6, 10), "scan"] and first["boards_added"] == 1
    steps = [s for (s,) in get_db().fetch("select summary from public.run_step where user_id = %s::uuid and agent = 'scout' order by at, id",
                                           [owner])]
    assert any("Following 1 new board found on the web: Globex" in s for s in steps)
    order.clear()
    asyncio.run(runtime.run_expert(ctx_for(owner, "scout")))                  # today's 6 searches are used up
    assert order == ["scan"] and scout.searches_today(owner, "-infinity") == 6


def test_scout_shows_every_job_as_a_table_and_never_ids(owner, monkeypatch):
    from app.experts import chat
    db = get_db()
    for title, score, flags in (("Senior ML Engineer", 91, "[]"), ("AI Engineer", 55, "[]"),
                                ("ML Engineer", 0, '["Located in Springfield, outside your preferred locations"]')):
        db.fetch("""insert into public.job_postings (user_id, ats, external_id, company, title, url, description, fit_score, skip_flags,
                    matching_details, status) values (%s::uuid, 'lever', %s, 'Acme', %s, 'https://jobs.lever.co/acme/1', 'ML.', %s, %s::jsonb,
                    '{"components": {"title": 100, "skills": 80}, "weights": {"title": 0.4, "skills": 0.6}}'::jsonb, 'new')""",
                 [owner, title, title, score, flags])

    class Model:
        async def ainvoke(self, prompt):
            return chat.Turn(reply="Here they are. Case 204712c2-ca5d-4d2e-9f7b-80006f9be85e is open.", show_jobs=True)
    monkeypatch.setattr(chat.llm, "with_structured", lambda llm_, schema: Model())
    monkeypatch.setattr("app.experts.researcher.chat_model", lambda s: object())
    out = asyncio.run(chat.reply(owner, spec.load_spec(db, "scout"), "show me everything you found"))
    assert "204712c2" not in out["text"]
    card = out["card"]
    assert card["kind"] == "jobs" and card["total"] == 3 and card["counts"] == {"strong": 1, "below": 1, "blocked": 1}
    assert [(j["score"], j["verdict"]) for j in card["jobs"]] == [(91, "strong"), (55, "below"), (0, "blocked")]
    assert card["jobs"][2]["match"] == 88 and "Springfield" in card["jobs"][2]["blocked"][0]
    assert chat.thread(owner, "scout")["messages"][-1]["card"]["total"] == 3                # kept with the reply
