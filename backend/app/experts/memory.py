"""What each expert remembers about you, and your settings per expert.

Memory: short facts, habits and guidelines ("Prefers remote roles in Europe too", "Never email
on Fridays"). You add and delete them on the expert's page; an expert also saves one from chat
when you state something lasting ("remember", "always", "never", "I prefer"). A memory with
agent '' belongs to every expert. When an expert answers, it sees its own and everyone's
memories, ranked by relevance to what you asked (Postgres full-text search).

Settings: the model an expert thinks with, chosen from the models this install can use;
'' keeps the default chain (which falls back between models when one is at its limit).
"""
from __future__ import annotations

import re

from app.db import get_db

MAX_MEMORIES = 150
MAX_IN_PROMPT = 20
_LASTING = re.compile(r"\b(remember|always|never|from now on|i prefer|i don'?t want|i want|don'?t ever|make sure)\b", re.I)


def _row(r) -> dict:
    return dict(zip(("id", "agent", "text", "source", "created_at"), r))


def list_memories(user_id: str, agent: str, q: str = "") -> list[dict]:
    db = get_db(user_id)
    if q.strip():
        rows = db.fetch("""select id, agent, text, source, created_at from public.expert_memory
                           where user_id = %s::uuid and agent in (%s, '')
                             and (to_tsvector('simple', text) @@ plainto_tsquery('simple', %s) or text ilike %s)
                           order by created_at desc limit 200""", [user_id, agent, q, f"%{q.strip()}%"])
    else:
        rows = db.fetch("""select id, agent, text, source, created_at from public.expert_memory
                           where user_id = %s::uuid and agent in (%s, '') order by created_at desc limit 200""", [user_id, agent])
    return [_row(r) for r in rows]


def add(user_id: str, agent: str, text: str, source: str = "you") -> dict | None:
    """Save a memory; None when the same one exists or the expert is full."""
    text = " ".join((text or "").split())[:500]
    if not text:
        return None
    db = get_db(user_id)
    same = db.fetch("""select 1 from public.expert_memory where user_id = %s::uuid and agent in (%s, '') and lower(text) = lower(%s)""",
                    [user_id, agent, text])
    count = db.fetch("select count(*) from public.expert_memory where user_id = %s::uuid and agent = %s", [user_id, agent])[0][0]
    if same or count >= MAX_MEMORIES:
        return None
    row = db.fetch("""insert into public.expert_memory (user_id, agent, text, source) values (%s::uuid, %s, %s, %s)
                      returning id, agent, text, source, created_at""", [user_id, agent, text, source])
    return _row(row[0])


def forget(user_id: str, memory_id: int) -> bool:
    return bool(get_db(user_id).fetch("delete from public.expert_memory where user_id = %s::uuid and id = %s returning id",
                                      [user_id, memory_id]))


def recall(user_id: str, agent: str, about: str) -> list[str]:
    """The memories an expert should see when answering `about`: the most relevant first,
    then the newest, at most MAX_IN_PROMPT."""
    rows = get_db(user_id).fetch("""
        select text from public.expert_memory where user_id = %s::uuid and agent in (%s, '')
        order by ts_rank(to_tsvector('simple', text), plainto_tsquery('simple', %s)) desc, created_at desc limit %s""",
                                 [user_id, agent, about or "", MAX_IN_PROMPT])
    return [r[0] for r in rows]


def sounds_lasting(text: str) -> bool:
    """Whether a message states something worth remembering (the model still decides what)."""
    return bool(_LASTING.search(text or ""))


# --- settings ---------------------------------------------------------------------------------

def model_options() -> list[str]:
    from app.config import settings
    from app.services import llm
    if llm.default_provider() != "groq":
        return []
    names = llm.groq_models("quality") + ([settings.GROQ_LIGHT_MODEL] if settings.GROQ_LIGHT_MODEL else [])
    return list(dict.fromkeys(n for n in names if n))


def get_model(user_id: str, agent: str) -> str:
    rows = get_db(user_id).fetch("select model from public.expert_setting where user_id = %s::uuid and agent = %s", [user_id, agent])
    return rows[0][0] if rows else ""


def set_model(user_id: str, agent: str, model: str) -> str:
    if model and model not in model_options():
        raise ValueError("That model isn't available here.")
    get_db(user_id).fetch("""insert into public.expert_setting (user_id, agent, model) values (%s::uuid, %s, %s)
                             on conflict (user_id, agent) do update set model = excluded.model, updated_at = now()""",
                          [user_id, agent, model])
    return model


def apply(spec, user_id: str):
    """The spec with your settings applied (a copy); experts that use no model are unchanged."""
    if spec is None or spec.model.provider == "none":
        return spec
    try:
        model = get_model(user_id, spec.id)
    except Exception:
        return spec
    if not model or model not in model_options():
        return spec
    return spec.model_copy(update={"model": spec.model.model_copy(update={"provider": "groq", "model": model})})
