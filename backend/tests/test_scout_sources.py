"""Day 18: Scout's new sources. The MCP client, the Jobicy job source (MCP) and the web search
that finds company job boards. Network is faked; companies are fictional."""
import asyncio
import json

import httpx
import pytest

from app.services import board_search, job_boards
from app.services.brave import JOB_BOARDS_ONLY, Result
from app.services.job_boards import BoardError, FetchOptions, parse_board
from app.services.mcp_client import MCPClient, MCPError


def jobicy_server(calls, *, sse=False, fail_detail=False):
    """A fake MCP server: initialize, then search_jobs and get_job."""
    jobs = [{"id": 11, "url": "https://jobicy.com/jobs/11-ml-engineer", "jobTitle": "Machine Learning Engineer",
             "companyName": "Acme Robotics", "jobGeo": "Anywhere", "jobExcerpt": "Short excerpt.",
             "pubDate": "2026-11-30T10:00:00+00:00", "salaryMin": "90000", "salaryMax": "120000",
             "salaryCurrency": "USD", "salaryPeriod": "yearly"},
            {"id": 12, "url": "https://jobicy.com/jobs/12-account-exec", "jobTitle": "Account Executive",
             "companyName": "Globex", "jobGeo": "USA", "jobExcerpt": "Sell things."}]

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        calls.append((body.get("method"), body.get("params", {}).get("name"), request.headers.get("mcp-session-id")))
        if "id" not in body:
            return httpx.Response(202)
        if body["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26", "serverInfo": {"name": "fake"}}
        elif body["params"]["name"] == "search_jobs":
            result = {"content": [{"type": "text", "text": json.dumps({"jobs": jobs})}]}
        elif fail_detail:
            result = {"isError": True, "content": [{"type": "text", "text": "no such job"}]}
        else:
            job = next(j for j in jobs if str(j["id"]) == body["params"]["arguments"]["id"])
            result = {"content": [{"type": "text", "text": json.dumps({"job": {**job, "jobDescription":
                      "<p>Build ML systems in <b>Python</b> and PyTorch. Full description here.</p>"}})}]}
        reply = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        headers = {"mcp-session-id": "s-1"}
        if sse:
            return httpx.Response(200, text=f"event: message\ndata: {json.dumps(reply)}\n\n",
                                  headers={**headers, "content-type": "text/event-stream"})
        return httpx.Response(200, json=reply, headers=headers)
    return handler


def run_jobicy(handler, opts):
    job_boards._cache.clear()

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await job_boards.fetch_board("mcp", "jobicy", client, opts)
    return asyncio.run(go())


def test_mcp_client_reads_sse_and_sends_the_session_back():
    calls = []

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(jobicy_server(calls, sse=True))) as client:
            return await MCPClient("https://mcp.example.invalid/mcp", client).call("search_jobs", {"query": "x"})
    out = asyncio.run(go())
    assert [j["companyName"] for j in out["jobs"]] == ["Acme Robotics", "Globex"]
    assert [c[0] for c in calls] == ["initialize", "notifications/initialized", "tools/call"]
    assert calls[0][2] is None and calls[2][2] == "s-1"                       # session id echoed after initialize


def test_mcp_client_turns_errors_into_plain_words():
    def refuse(request):
        return httpx.Response(401)

    async def go(handler, tool):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await MCPClient("https://mcp.example.invalid/mcp", client).call(tool, {"id": "11"})
    with pytest.raises(MCPError, match="sign in"):
        asyncio.run(go(refuse, "search_jobs"))
    with pytest.raises(MCPError, match="get_job failed: no such job"):
        asyncio.run(go(jobicy_server([], fail_detail=True), "get_job"))


def test_jobicy_postings_get_full_text_only_when_worth_scoring():
    calls = []
    company, postings = run_jobicy(jobicy_server(calls), FetchOptions(keep=lambda title, _id: "engineer" in title.lower(),
                                                                      queries=["Machine Learning Engineer"]))
    assert company == "Jobicy" and len(postings) == 2
    ml, sales = postings
    assert ml.ats == "mcp" and ml.external_id == "jobicy:11" and ml.remote is True and ml.location == "Remote, Anywhere"
    assert "PyTorch" in ml.description and "Salary: USD 90000 to 120000 yearly" in ml.description
    assert sales.description == "Sell things."                               # not worth its full text
    assert [c[1] for c in calls if c[0] == "tools/call"] == ["search_jobs", "get_job"]


def test_jobicy_keeps_the_excerpt_when_details_fail():
    _, postings = run_jobicy(jobicy_server([], fail_detail=True), FetchOptions(queries=["Engineer"]))
    assert postings[0].description.startswith("Short excerpt.")


def test_jobicy_needs_target_roles():
    with pytest.raises(BoardError, match="target roles"):
        run_jobicy(jobicy_server([]), FetchOptions())


@pytest.mark.parametrize("value, ats, expected", [
    ("jobicy", None, ("mcp", "jobicy")),
    ("Jobicy", "mcp", ("mcp", "jobicy")),
    ("jobicy", "lever", ("lever", "jobicy")),                                  # a Lever board that happens to share the name
])
def test_parse_job_sources(value, ats, expected):
    assert parse_board(value, ats) == expected


def test_unknown_mcp_source_is_refused():
    with pytest.raises(BoardError, match="Jobicy"):
        parse_board("somewhere", "mcp")


def test_search_phrases_hold_roles_and_places_only():
    qs = board_search.queries(["ML Engineer", "ml engineer", 'AI "Engineer"', "Data Scientist", "Fourth Role"], "India")
    assert qs == ['"ML Engineer" remote', '"AI Engineer" remote', '"Data Scientist" remote',
                  '"ML Engineer" India', '"AI Engineer" India', '"Data Scientist" India']
    assert board_search.queries(["ML Engineer"], None) == ['"ML Engineer" remote']
    assert "$site=jobs.lever.co" in JOB_BOARDS_ONLY and JOB_BOARDS_ONLY.startswith("$discard")


@pytest.mark.parametrize("ats, title, name", [
    ("greenhouse", "Job Application for ML Engineer at Initech Labs", "Initech Labs"),
    ("ashby", "Senior ML Engineer @ Globex", "Globex"),
    ("lever", "Acme Robotics - Senior ML Engineer", "Acme Robotics"),
    ("greenhouse", "Machine Learning Engineer", ""),
])
def test_company_names_come_from_result_titles(ats, title, name):
    assert board_search.company_from_title(ats, title) == name
    assert job_boards._company_from_slug("acme%20research") == "Acme Research"


def test_boards_are_read_from_result_links():
    results = [Result("https://jobs.lever.co/acme/1234-ml-engineer", "ML Engineer - Acme"),
               Result("https://jobs.lever.co/acme/5678-data", "Data - Acme"),
               Result("https://job-boards.greenhouse.io/initech/jobs/42", "AI Engineer"),
               Result("https://jobs.ashbyhq.com/globex/abcd", "Engineer"),
               Result("https://boards.greenhouse.io/embed/job_app?token=1", "embed page"),
               Result("https://example.invalid/careers", "Not a board")]
    assert board_search.boards_in(results) == [("lever", "acme"), ("greenhouse", "initech"), ("ashby", "globex")]


@pytest.mark.parametrize("title, fits", [
    ("Electrical Engineering Specialist – AI Trainer", False),
    ("CAD Engineer - AI Trainer", False),
    ("AI Trainer (ML Engineering)", False),
    ("Senior AI Engineer", True),
    ("Machine Learning Engineer", True),
    ("Applied Scientist II", True),
])
def test_ai_training_gigs_and_other_disciplines_are_not_ai_engineering(title, fits):
    from app.models.user import WorkPreferences
    from app.services.job_matching import MIN_TITLE_MATCH, build_profile, title_match
    profile = build_profile({"skills": {"primary": ["Python"]}, "headline": "ML Engineer"},
                            WorkPreferences(preferred_roles=["AI Engineer", "ML Engineer", "Applied Scientist"]))
    assert (title_match(title, profile) >= MIN_TITLE_MATCH) is fits


def test_chat_replies_never_show_ids():
    from app.experts.chat import clean_reply
    text = "Open cases: 204712c2-ca5d-4d2e-9f7b-80006f9be85e (Acme – ML Engineer), 31380d93-d0c0-43f6-826c-105865fccd1b (Globex)."
    assert "Acme" in clean_reply(text) and "Globex" in clean_reply(text)
    assert not any(len(w) == 36 and w.count("-") == 4 for w in clean_reply(text).split())
