"""Scout reading careers pages and Applicant filling forms, both in the agent browser (browser faked)."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.experts import applicant, handoffs
from app.services import agent_browser, careers_pages, job_boards

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def browser_on(monkeypatch):
    monkeypatch.setattr(agent_browser.settings, "AGENT_BROWSER_URL", "http://browser:9223")


# --- careers pages -------------------------------------------------------------------------------

LISTING = {
    "url": "https://careers.northwind.example.org/jobs",
    "jsonld": [json.dumps({"@context": "https://schema.org", "@graph": [
        {"@type": "JobPosting", "title": "Data Engineer", "url": "https://careers.northwind.example.org/jobs/4411",
         "hiringOrganization": {"name": "Northwind"}, "jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": "IN"}}},
        {"@type": "Organization", "name": "Northwind"}]})],
    "links": [
        {"href": "https://careers.northwind.example.org/jobs/4411", "text": "Data Engineer", "near": "Data Engineer Pune, India"},
        {"href": "https://careers.northwind.example.org/jobs/5120", "text": "Machine Learning Engineer", "near": "Machine Learning Engineer Remote India"},
        {"href": "https://careers.northwind.example.org/jobs", "text": "All jobs", "near": ""},
        {"href": "https://careers.northwind.example.org/about", "text": "About us", "near": ""},
        {"href": "https://careers.northwind.example.org/jobs?page=2", "text": "Next", "near": ""},
        {"href": "https://northwind.myworkdayjobs.com/en-US/ext/job/Pune/Analyst_R-778", "text": "Business Analyst", "near": "Business Analyst Pune"},
        {"href": "https://unrelated.example.net/jobs/1", "text": "Someone else's job", "near": ""},
        {"href": "mailto:jobs@northwind.example.org", "text": "Email jobs", "near": ""},
    ],
}


def test_openings_take_structured_data_first_then_job_links():
    found = careers_pages.openings(LISTING, LISTING["url"])
    titles = [f["title"] for f in found]
    assert titles == ["Data Engineer", "Machine Learning Engineer", "Business Analyst"]
    assert found[0]["near"] == "Pune, IN"                           # from JobPosting data, not the link text


def test_where_reads_a_place_and_remote_from_the_text_near_a_link():
    assert careers_pages.where("Machine Learning Engineer Remote India", "Machine Learning Engineer") == ("Remote India", True)
    assert careers_pages.where("Data Engineer Pune, India", "Data Engineer") == ("Pune, India", None)
    assert careers_pages.where("", "Anything") == ("", None)


def test_careers_addresses_are_cleaned_and_risky_ones_refused():
    assert careers_pages.careers_url("careers.northwind.example.org/jobs#open") == "https://careers.northwind.example.org/jobs"
    assert careers_pages.company_from("https://careers.northwind-labs.example.org/") == "Northwind Labs"
    for bad in ("https://www.linkedin.com/company/northwind/jobs", "http://10.0.0.4/jobs", "http://printer.local/jobs"):
        with pytest.raises(job_boards.BoardError):
            careers_pages.careers_url(bad)


def test_a_scan_reads_the_listing_then_job_pages_worth_scoring(browser_on, monkeypatch):
    opened = []

    async def read(user_id, url):
        opened.append(url)
        if url == LISTING["url"]:
            return {**LISTING, "needs": "", "text": "", "title": "Jobs"}
        detail = {"@type": "JobPosting", "title": "Data Engineer", "description": "<p>Build <b>pipelines</b>.</p>", "datePosted": "2026-11-20",
                  "jobLocation": {"address": {"addressLocality": "Pune"}}}
        return {"url": url, "needs": "", "text": "Plain page text", "jsonld": [json.dumps(detail)] if url.endswith("4411") else []}
    monkeypatch.setattr(agent_browser, "read_page", read)
    keep = lambda title, ident: title != "Business Analyst"
    company, postings, blocked = asyncio.run(careers_pages.fetch("u1", "page-abc", {"url": LISTING["url"], "name": "Northwind"}, keep))
    assert company == "Northwind" and blocked is None and len(postings) == 3
    assert opened == [LISTING["url"], "https://careers.northwind.example.org/jobs/4411", "https://careers.northwind.example.org/jobs/5120"]
    de = postings[0]
    assert de.ats == "careers" and de.external_id.startswith("page-abc:") and "pipelines" in de.description and de.posted_at == "2026-11-20"
    assert postings[1].remote is True and postings[1].description == "Plain page text"
    assert postings[2].description == ""                             # not worth scoring: no extra page opened


def test_a_blocked_careers_page_becomes_a_scout_hand_off(browser_on, monkeypatch):
    saved = []

    async def read(user_id, url):
        return {"url": url, "title": "Just a moment", "text": "", "links": [], "jsonld": [], "shot": "c" * 32 + ".jpg", "needs": "captcha", "target": "T1"}
    monkeypatch.setattr(agent_browser, "read_page", read)
    monkeypatch.setattr(handoffs, "record", lambda *a: saved.append(a) or {"id": "h1"})
    opts = job_boards.FetchOptions(config={"url": LISTING["url"], "name": "Northwind"}, user_id="u1")
    with pytest.raises(job_boards.BoardError, match="Needs you: a check that you're human on careers.northwind.example.org"):
        asyncio.run(job_boards._careers(None, "page-abc", opts))
    assert saved[0][:4] == ("u1", "scout", None, None) and saved[0][4]["target"] == "T1"


def test_careers_pages_need_the_browser(monkeypatch):
    monkeypatch.setattr(agent_browser.settings, "AGENT_BROWSER_URL", "")
    with pytest.raises(job_boards.BoardError, match="agent browser"):
        asyncio.run(careers_pages.fetch("u1", "page-abc", {"url": LISTING["url"]}, None))


# --- Applicant ---------------------------------------------------------------------------------

def test_the_form_engine_is_the_extensions_own():
    ours = (ROOT / "backend/app/static/form-engine.js").read_bytes().replace(b"\r\n", b"\n")
    theirs = (ROOT / "extension/content/form-engine.js").read_bytes().replace(b"\r\n", b"\n")
    assert ours == theirs, "copy extension/content/form-engine.js to backend/app/static/ again"


def test_the_fill_plan_leaves_out_consents_empty_answers_and_other_files():
    answers = [
        {"key": "a", "label": "Name", "value": "Asha Rao", "kind": "profile"},
        {"key": "b", "label": "I agree to the privacy policy", "value": "Yes", "kind": "legal"},
        {"key": "c", "label": "Notice period", "value": "", "kind": "screening"},
        {"key": "d", "label": "Resume", "value": "__resume__", "type": "file"},
        {"key": "e", "label": "Cover letter", "value": "letter.pdf", "type": "file"},
        {"key": "f", "label": "Expected salary", "value": "18 LPA", "flagged": True, "required": True},
    ]
    plan = applicant.fill_plan(answers)
    assert [p["key"] for p in plan] == ["a", "d", "f"]
    assert plan[2]["flagged"] and plan[2]["required"]


class Log:
    def __init__(self):
        self.steps = []

    async def add(self, kind, name, summary, detail=None, **_):
        self.steps.append((name, summary))


class Tools:
    async def call(self, name, label, **kw):
        return {"id": "c1", "source_url": "https://boards.example.org/northwind/jobs/7"}


def run_ctx(**inputs):
    return SimpleNamespace(user_id="u1", case_id="c1", run_id="r1", inputs=inputs, log=Log(), tools=Tools())


def test_applicant_opens_the_form_and_asks_the_answerer(browser_on, monkeypatch):
    queued = []

    async def open_form(user_id, url="", target=""):
        return {"target": "T9", "url": url, "title": "Apply", "shot": "d" * 32 + ".jpg", "needs": "", "questions": [{"key": "f1:jp-1", "label": "Name"}]}
    monkeypatch.setattr(agent_browser, "open_form", open_form)
    import app.experts.runtime as runtime
    monkeypatch.setattr(runtime, "enqueue_expert", lambda *a, **kw: queued.append((a, kw)) or {"id": "run2"})
    out = asyncio.run(applicant.run(run_ctx(task="browser_fill")))
    assert out == {"questions": 1, "answerer_run": "run2"}
    (args, kw), = queued
    assert args == ("u1", "answerer") and kw["then"] == "browser_fill" and kw["target"] == "T9" and kw["case_id"] == "c1"


def test_a_page_without_the_form_is_handed_to_you(browser_on, monkeypatch):
    saved = []

    async def open_form(user_id, url="", target=""):
        return {"target": "T9", "url": url, "title": "Job", "shot": "", "needs": "form", "questions": []}
    monkeypatch.setattr(agent_browser, "open_form", open_form)
    monkeypatch.setattr(handoffs, "record", lambda *a: saved.append(a))
    assert asyncio.run(applicant.run(run_ctx(task="browser_fill"))) == {"handed_off": "form"}
    assert saved[0][1] == "applicant" and saved[0][4]["needs"] == "form"


def test_applicant_fills_then_stops_for_your_review(browser_on, monkeypatch):
    from app.experts import artifacts
    saved, filled = [], []
    answers = [{"key": "f1:jp-1", "label": "Name", "value": "Asha Rao"}, {"key": "f1:jp-2", "label": "Salary", "value": "18 LPA", "flagged": True},
               {"key": "f1:jp-3", "label": "Consent", "value": "Yes", "kind": "legal"}]
    monkeypatch.setattr(artifacts, "latest", lambda *a: {"content": {"answers": answers}})

    async def fill_form(user_id, target, plan, resume):
        filled.append((target, [p["key"] for p in plan], resume))
        return {"results": [{"key": "f1:jp-1", "outcome": "filled"}, {"key": "f1:jp-2", "outcome": "review"}], "shot": "e" * 32 + ".jpg", "url": "https://boards.example.org/apply"}
    monkeypatch.setattr(agent_browser, "fill_form", fill_form)
    monkeypatch.setattr(applicant, "record_fill", lambda *a: {"summary": "Applicant filled the form"})
    monkeypatch.setattr(handoffs, "record", lambda *a: saved.append(a))
    out = asyncio.run(applicant.run(run_ctx(task="browser_fill_answers", target="T9")))
    assert out == {"filled": 1, "to_check": 1}
    assert filled == [("T9", ["f1:jp-1", "f1:jp-2"], None)]          # the consent is never ticked; no resume asked for
    page = saved[0][4]
    assert page["needs"] == "review" and page["target"] == "T9" and page["detail"]["check"] == ["Salary"]


def test_applicant_only_works_from_a_case_with_the_browser(monkeypatch):
    from app.services.runs import PermanentRunError
    monkeypatch.setattr(agent_browser.settings, "AGENT_BROWSER_URL", "")
    with pytest.raises(PermanentRunError, match="agent browser"):
        asyncio.run(applicant.run(run_ctx(task="browser_fill")))
    with pytest.raises(PermanentRunError):
        asyncio.run(applicant.run(run_ctx(task="something else")))


def test_handing_back_reruns_the_right_expert(monkeypatch):
    import app.experts.runtime as runtime
    queued = []
    monkeypatch.setattr(runtime, "enqueue_expert", lambda *a, **kw: queued.append((a, kw)) or {"id": "run3"})
    for need, agent in (("form", "applicant"), ("captcha", "scout"), ("login", "researcher"), ("review", "applicant")):
        monkeypatch.setattr(handoffs, "resolve", lambda *a, n=need, g=agent: {"agent": g, "case_id": "c1", "url": "https://x.example.org/a", "need": n, "target": "T1"})
        handoffs.hand_back("u1", "h1")
    assert [(a[1], kw.get("task"), kw.get("target"), kw.get("urls")) for a, kw in queued] == [
        ("applicant", "browser_fill", "T1", None), ("scout", None, None, None), ("researcher", None, None, ["https://x.example.org/a"])]


def test_job_rows_without_links_are_read_cell_by_cell():
    page = {"rows": [
        {"index": 4, "href": "", "text": "Job Title | Team | Location"},
        {"index": 5, "href": "", "text": "Senior Product ManagerHYBRID | Technology | Bengaluru, India"},
        {"index": 6, "href": "", "text": "Data Analyst | Payments | Remote"},
        {"index": 7, "href": "", "text": "Bengaluru (31)"},
        {"index": 8, "href": "", "text": "Pune (7) | Delhi (6)"},
        {"index": 9, "href": "/jobs/9", "text": "Senior Product ManagerHYBRID | Technology | Bengaluru, India"},
    ]}
    rows = careers_pages.from_rows(page)
    assert [(r["index"], r["title"], r["place"], r["remote"]) for r in rows] == [
        (5, "Senior Product Manager", "Bengaluru, India", None), (6, "Data Analyst", "Remote", True)]


def test_a_clicked_row_must_land_on_that_job():
    assert agent_browser._same_job("Senior Product Manager", "Senior Product Manager - Bengaluru. About the role")
    assert not agent_browser._same_job("Senior Product Manager", "Senior Manager - Category. Grow the category")


def test_link_less_rows_are_clicked_open_when_worth_scoring(browser_on, monkeypatch):
    clicked = []
    listing = {"url": "https://careers.northwind.example.org/open-roles", "needs": "", "text": "", "links": [], "jsonld": [],
               "rows": [{"index": 2, "href": "", "text": "Data Engineer | Platform | Pune, India"},
                        {"index": 3, "href": "", "text": "Office Manager | Workplace | Pune, India"}]}

    async def read(user_id, url):
        return listing

    async def rows(user_id, url, picks):
        clicked.append(picks)
        return [{"url": "https://jobs.example.org/northwind/77-data-engineer", "title": "Data Engineer", "text": "Build pipelines.", "jsonld": []}]
    monkeypatch.setattr(agent_browser, "read_page", read)
    monkeypatch.setattr(agent_browser, "read_rows", rows)
    _, postings, _ = asyncio.run(careers_pages.fetch("u1", "page-abc", {"url": listing["url"]}, lambda t, i: "Engineer" in t))
    assert clicked == [[(2, "Data Engineer")]]
    assert postings[0].url.endswith("77-data-engineer") and postings[0].description == "Build pipelines." and postings[0].location == "Pune, India"
    assert postings[1].url == listing["url"] and postings[1].description == ""


def test_a_job_page_s_apply_link_is_followed_to_the_form():
    page = {"url": "https://jobs.example.org/northwind/77", "links": [
        {"href": "https://jobs.example.org/northwind", "text": "All jobs"},
        {"href": "https://www.linkedin.com/company/northwind/apply", "text": "Apply with LinkedIn"},
        {"href": "https://jobs.example.org/northwind/77/apply", "text": "Apply for this job"}]}
    assert agent_browser._apply_link(page) == "https://jobs.example.org/northwind/77/apply"
    assert agent_browser._apply_link({**page, "links": page["links"][:2]}) == ""
    elsewhere = {**page, "links": [{"href": "https://unrelated.example.net/apply", "text": "Apply now"}]}
    assert agent_browser._apply_link(elsewhere) == ""
