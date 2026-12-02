"""Day 17 on the throwaway Postgres (model faked): chatting with an expert stores both sides,
starts only that expert's own run on one of your cases, and the thread shows the run's steps.
Fictional data only."""
import asyncio
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.core import cases  # noqa: E402
from app.db import get_db  # noqa: E402
from app.experts import chat, spec  # noqa: E402


class Model:
    def __init__(self, turn):
        self.turn, self.prompts = turn, []

    async def ainvoke(self, prompt):
        self.prompts.append(prompt)
        return self.turn


@pytest.fixture()
def owner(monkeypatch):
    uid = str(uuid.uuid4())
    db = get_db()
    db.fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    spec.sync_builtins(db)

    def use(turn):
        model = Model(turn)
        monkeypatch.setattr(chat.llm, "with_structured", lambda llm_, schema: model)
        monkeypatch.setattr("app.experts.researcher.chat_model", lambda s: object())
        return model
    yield uid, use
    db.fetch("delete from auth.users where id = %s::uuid", [uid])


def say(uid, agent, text, case_id=None):
    return asyncio.run(chat.reply(uid, spec.load_spec(get_db(), agent), text, case_id))


def test_asking_an_expert_starts_its_run_and_the_thread_shows_it(owner):
    uid, use = owner
    case = cases.create_case(uid, company="Acme", role="ML Engineer", jd_text="Acme builds RAG.")
    model = use(chat.Turn(reply="I'll research Acme again.", run=True, case_id=case["id"]))
    out = say(uid, "researcher", "Research Acme again")
    assert out["run_id"] and out["case_id"] == case["id"]
    assert "Acme" in model.prompts[0][0].content and "Researcher" in model.prompts[0][0].content     # knows your cases and its role
    run = get_db().fetch("select inputs from public.agent_runs where id = %s::uuid", [out["run_id"]])[0][0]
    assert run["agent"] == "researcher" and run["trigger"] == "chat"
    get_db().fetch("""insert into public.run_step (run_id, user_id, case_id, agent, kind, name, summary)
                      values (%s::uuid, %s::uuid, %s::uuid, 'researcher', 'tool', 'read_case', 'Reading the case')""",
                   [out["run_id"], uid, case["id"]])
    t = chat.thread(uid, "researcher")
    assert [m["role"] for m in t["messages"]] == ["user", "expert"] and t["messages"][1]["company"] == "Acme"
    assert t["runs"][out["run_id"]]["status"] == "queued" and t["runs"][out["run_id"]]["steps"][0]["summary"] == "Reading the case"


def test_what_a_chat_can_never_start(owner):
    uid, use = owner
    use(chat.Turn(reply="Sure, I'll fill it.", run=True))
    out = say(uid, "applicant", "Apply to Acme for me")
    assert out["run_id"] is None and "Which case?" in out["text"]                   # Applicant needs a case to fill a form
    use(chat.Turn(reply="Doing it.", run=True, case_id=str(uuid.uuid4())))       # a case that isn't yours
    out = say(uid, "tailor", "Tailor it")
    assert out["run_id"] is None and "Which case?" in out["text"]
    assert get_db().fetch("select count(*) from public.agent_runs where user_id = %s::uuid", [uid])[0][0] == 0


def test_scout_and_inbox_run_without_a_case(owner):
    uid, use = owner
    use(chat.Turn(reply="Scanning now.", run=True))
    out = say(uid, "inbox", "Check Gmail now")
    inputs = get_db().fetch("select inputs from public.agent_runs where id = %s::uuid", [out["run_id"]])[0][0]
    assert inputs["agent"] == "inbox" and inputs["task"] == "poll" and out["case_id"] is None


def test_experts_answer_from_their_own_data(owner):
    from app.experts.chat_knowledge import knowledge
    uid, use = owner
    get_db().fetch("""insert into public.job_sources (user_id, ats, slug, enabled) values (%s::uuid, 'lever', 'acme', true),
                      (%s::uuid, 'greenhouse', 'globex', false)""", [uid, uid])
    k = knowledge(uid, "scout")
    assert "Lever: acme" in k and "Switched off: Greenhouse: globex" in k and "at least 80" in k
    model = use(chat.Turn(reply="I follow Lever: acme."))
    say(uid, "scout", "which boards are you scanning?")
    assert "Lever: acme" in model.prompts[0][0].content                              # the expert sees its own boards
    case = cases.create_case(uid, company="Acme", role="ML Engineer")
    assert "haven't made a company brief" in knowledge(uid, "researcher", case["id"])
