"""Expert memory, per-expert model choice and reactions on the throwaway Postgres (model faked).
Fictional data only."""
import asyncio
import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.db import get_db  # noqa: E402
from app.experts import chat, memory, spec  # noqa: E402


@pytest.fixture()
def owner(monkeypatch):
    uid = str(uuid.uuid4())
    db = get_db()
    db.fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    spec.sync_builtins(db)
    monkeypatch.setattr(memory, "model_options", lambda: ["m/big", "m/small"])
    yield uid
    db.fetch("delete from auth.users where id = %s::uuid", [uid])


def test_memories_are_kept_shared_searched_and_forgotten(owner):
    mine = memory.add(owner, "tailor", "Keep my resume to one page")
    shared = memory.add(owner, "", "Prefers remote roles in Europe too")
    assert memory.add(owner, "tailor", "keep my resume to one page") is None                  # no duplicates
    assert {m["text"] for m in memory.list_memories(owner, "tailor")} == {mine["text"], shared["text"]}
    assert [m["text"] for m in memory.list_memories(owner, "scout")] == [shared["text"]]        # shared with every expert
    assert [m["text"] for m in memory.list_memories(owner, "tailor", "resume")] == [mine["text"]]
    assert memory.recall(owner, "tailor", "how long should my resume be")[0] == mine["text"]  # most relevant first
    assert memory.forget(owner, mine["id"]) and not memory.forget(owner, mine["id"])


def test_chat_remembers_lasting_wishes_only(owner, monkeypatch):
    seen = []

    class Model:
        def __init__(self, turn):
            self.turn = turn

        async def ainvoke(self, prompt):
            seen.append(prompt[0].content)
            return self.turn
    monkeypatch.setattr("app.experts.researcher.chat_model", lambda s: object())

    def say(text, turn):
        monkeypatch.setattr(chat.llm, "with_structured", lambda llm_, schema: Model(turn))
        return asyncio.run(chat.reply(owner, spec.load_spec(get_db(), "tailor"), text))
    out = say("Always keep my resume to one page", chat.Turn(reply="Noted.", remember="Wants a one-page resume"))
    assert out["card"] == {"kind": "memory", "text": "Wants a one-page resume"}
    say("What did you change?", chat.Turn(reply="Two bullets.", remember="Likes bullets"))       # a question, not a wish
    assert [m["text"] for m in memory.list_memories(owner, "tailor")] == ["Wants a one-page resume"]
    assert "Wants a one-page resume" in seen[-1]                                                # the expert sees it next time
    reply_id = chat.thread(owner, "tailor")["messages"][-1]["id"]
    get_db().fetch("update public.expert_message set reaction = 'up' where id = %s", [reply_id])
    assert chat.thread(owner, "tailor")["messages"][-1]["reaction"] == "up"


def test_model_choice_applies_to_runs_and_chat(owner):
    tailor = spec.load_spec(get_db(), "tailor")
    assert memory.apply(tailor, owner).model == tailor.model                                   # default chain until you choose
    memory.set_model(owner, "tailor", "m/small")
    assert memory.apply(tailor, owner).model.model == "m/small" and memory.apply(tailor, owner).model.provider == "groq"
    with pytest.raises(ValueError):
        memory.set_model(owner, "tailor", "m/unknown")
    scout = spec.load_spec(get_db(), "scout")
    memory.set_model(owner, "scout", "m/big")
    assert memory.apply(scout, owner).model.provider == "none"                                 # Scout uses no model


def test_routine_hour_can_move(owner):
    from types import SimpleNamespace

    from app.api.v1 import experts as api
    from app.experts import routines
    routines.ensure_defaults(owner)
    rid = get_db().fetch("select id::text from public.routine where user_id = %s::uuid and key = 'scout_daily_scan'", [owner])[0][0]
    user = SimpleNamespace(id=owner)
    out = asyncio.run(api.toggle_routine(rid, api.RoutineIn(hour=7), user))
    assert out["schedule"]["hour"] == 7 and out["enabled"] is not None
    out = asyncio.run(api.toggle_routine(rid, api.RoutineIn(enabled=False), user))
    assert out["enabled"] is False and out["schedule"]["hour"] == 7                         # pausing keeps the time
