"""Agent browser hand-offs on the throwaway Postgres: recorded once, handed back as a new run, pushed.
Fictional data only; no browser runs here."""
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.api.v1 import browser  # noqa: E402
from app.core import cases  # noqa: E402
from app.db import get_db  # noqa: E402
from app.experts import handoffs  # noqa: E402
from app.services import web_push as wp  # noqa: E402

PAGE = {"url": "https://northwind.example.org/about", "title": "Just a moment", "needs": "captcha", "shot": "a" * 32 + ".jpg"}


@pytest.fixture()
def owner():
    uid = str(uuid.uuid4())
    get_db().fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    yield uid
    get_db().fetch("delete from auth.users where id = %s::uuid", [uid])


def test_a_hand_off_is_recorded_once_and_handed_back_as_a_new_run(owner):
    case = cases.create_case(owner, company="Northwind Labs", role="Backend Engineer")
    first = handoffs.record(owner, "researcher", case["id"], None, PAGE)
    assert first and handoffs.record(owner, "researcher", case["id"], None, PAGE) is None      # one waiting per page
    [waiting] = handoffs.waiting(owner, "researcher")
    assert (waiting["company"], waiting["need"], waiting["shot"]) == ("Northwind Labs", "captcha", PAGE["shot"])
    assert handoffs.waiting(owner, "recon") == []

    back = handoffs.hand_back(owner, first["id"])
    run = get_db().fetch("select inputs, case_id::text from public.agent_runs where id = %s::uuid", [back["run_id"]])[0]
    assert run[0]["agent"] == "researcher" and run[0]["trigger"] == "hand_back" and run[0]["urls"] == [PAGE["url"]] and run[1] == case["id"]
    assert handoffs.waiting(owner) == [] and handoffs.hand_back(owner, first["id"]) is None   # only once
    assert handoffs.record(owner, "researcher", case["id"], None, PAGE)                        # it can need you again later


def test_dismissed_hand_offs_stop_waiting(owner):
    h = handoffs.record(owner, "researcher", None, None, PAGE)
    assert handoffs.resolve(owner, h["id"], "dismissed")["url"] == PAGE["url"]
    assert handoffs.waiting(owner) == []


def test_hand_offs_are_pushed_and_screenshots_listed(owner):
    wp.subscribe(owner, "https://fcm.googleapis.com/fcm/send/a", wp.b64(wp._raw_public(wp._private("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94").public_key())),
                 "BTBZMqHH6r4Tts7J_aSIgg")
    handoffs.record(owner, "researcher", None, None, PAGE)
    assert [n["title"] for n in wp.pending(owner)] == ["Researcher needs you"]
    get_db().fetch("""insert into public.run_step (user_id, agent, kind, name, summary, detail, tokens)
                      values (%s::uuid, 'researcher', 'tool', 'fetch_public_page', 'Reading northwind.example.org',
                              jsonb_build_object('result', jsonb_build_object('url', %s::text, 'shot', %s::text)), 0)""",
                   [owner, PAGE["url"], PAGE["shot"]])
    [page] = browser.recent_pages(owner, "researcher")
    assert (page["shot"], page["url"]) == (PAGE["shot"], PAGE["url"])
    assert browser.recent_pages(owner, "recon") == []


def test_careers_sources_and_applicant_hand_offs_fit_the_schema(owner):
    from psycopg.types.json import Jsonb
    get_db().fetch("""insert into public.job_sources (user_id, ats, slug, company, config) values (%s::uuid, 'careers', 'page-0123456789ab', 'Northwind', %s)""",
                   [owner, Jsonb({"url": "https://careers.northwind.example.org/jobs", "name": "Northwind"})])
    case = cases.create_case(owner, company="Northwind Labs", role="Backend Engineer", source_url="https://boards.example.org/northwind/7")
    form = {**PAGE, "url": "https://boards.example.org/northwind/7/apply", "needs": "review", "target": "T1",
            "detail": {"counts": {"filled": 4}, "check": ["Expected salary"], "attached_resume": True}}
    h = handoffs.record(owner, "applicant", case["id"], None, form)
    assert handoffs.record(owner, "applicant", case["id"], None, {**form, "target": "T2"}) is None      # refreshed, not doubled
    [waiting] = handoffs.waiting(owner, "applicant")
    assert waiting["need"] == "review" and waiting["detail"]["check"] == ["Expected salary"]
    assert get_db().fetch("select target from public.browser_handoff where id = %s::uuid", [h["id"]])[0][0] == "T2"
    assert handoffs.hand_back(owner, h["id"])["run_id"] is None                                         # a review starts nothing
    with pytest.raises(Exception):
        handoffs.record(owner, "applicant", case["id"], None, {**form, "url": "https://x.example.org/", "needs": "anything"})
