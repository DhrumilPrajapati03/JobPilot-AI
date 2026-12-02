"""The live dashboard on the throwaway Postgres: hand-offs read from run triggers, the step
stream after a given id, and the gauges. Fictional data only."""
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from psycopg.types.json import Jsonb  # noqa: E402

from app.core import cases  # noqa: E402
from app.db import get_db  # noqa: E402
from app.experts import live, spec  # noqa: E402


@pytest.fixture()
def owner():
    uid = str(uuid.uuid4())
    db = get_db()
    db.fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    spec.sync_builtins(db)
    yield uid
    db.fetch("delete from auth.users where id = %s::uuid", [uid])


def run(uid, agent, trigger, key, case_id=None):
    return get_db().fetch("""insert into public.agent_runs (user_id, kind, idempotency_key, inputs, status, case_id)
                             values (%s::uuid, 'agent', %s, %s, 'succeeded', %s::uuid) returning id::text""",
                          [uid, key, Jsonb({"agent": agent, "trigger": trigger}), case_id])[0][0]


def test_live_shows_hand_offs_steps_and_gauges(owner):
    case = cases.create_case(owner, company="Acme", role="ML Engineer")
    run(owner, "supervisor", "case_created", f"k1-{owner}", case["id"])
    research = run(owner, "researcher", "routed", f"k2-{owner}", case["id"])
    run(owner, "supervisor", "expert_done", f"supervisor:{case['id']}:after:{research}", case["id"])
    run(owner, "scout", "routine", f"k3-{owner}")                                       # not a hand-off
    db = get_db()
    for kind, summary, tokens, detail in (("tool", "Reading acme.example", 0, {}), ("llm", "Wrote the brief", 900, {"model": "m/big"})):
        db.fetch("""insert into public.run_step (run_id, user_id, case_id, agent, kind, name, summary, detail, tokens)
                    values (%s::uuid, %s::uuid, %s::uuid, 'researcher', %s, 'x', %s, %s, %s)""",
                 [research, owner, case["id"], kind, summary, Jsonb(detail), tokens])
    d = live.live(owner)
    assert {(f["from"], f["to"]) for f in d["flows"]} == {("scout", "supervisor"), ("supervisor", "researcher"), ("researcher", "supervisor")}
    assert [s["summary"] for s in d["stream"]] == ["Reading acme.example", "Wrote the brief"] and d["stream"][0]["company"] == "Acme"
    assert live.live(owner, after=d["stream"][-1]["id"])["stream"] == []                    # only new steps after the last id
    g = d["gauges"]
    assert g["tokens_day"] == 900 and g["models"] == [{"model": "m/big", "calls": 1, "tokens": 900}] and g["finished_hour"] == 4
