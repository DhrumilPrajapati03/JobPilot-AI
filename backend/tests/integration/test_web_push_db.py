"""Web push on the throwaway Postgres: what is pushed, only once, and dead browsers are dropped.
Fictional data only; the push service is faked."""
import os
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("JOBDOTS_TEST_DATABASE_URL"),
                                reason="needs the throwaway database from scripts/check_database.py")

from app.core import actions, cases  # noqa: E402
from app.core.policy import load_policy  # noqa: E402
from app.db import get_db  # noqa: E402
from app.services import web_push as wp  # noqa: E402

POLICY = load_policy("""
version: 1
action_modes: {send_email: ask_first}
caps: {emails_per_day: 5, linkedin_invites_per_day: 1, linkedin_invites_per_week: 1, linkedin_dms_per_day: 1,
       max_people_per_company: 5, min_hours_accept_to_dm: 24, no_contact_if_touched_within_days: 14,
       quiet_hours: "", timezone: UTC}
""")
KEYS = {"p256dh": wp.b64(wp._raw_public(wp._private("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94").public_key())), "auth": "BTBZMqHH6r4Tts7J_aSIgg"}


@pytest.fixture()
def owner(monkeypatch):
    uid = str(uuid.uuid4())
    get_db().fetch("insert into auth.users(id, email) values (%s::uuid, %s)", [uid, f"{uid}@example.invalid"])
    monkeypatch.setattr(wp.settings, "VAPID_PRIVATE_KEY", wp.new_private_key())
    yield uid
    get_db().fetch("delete from auth.users where id = %s::uuid", [uid])


def fake(statuses):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(statuses.get(str(request.url), 201))
    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_nothing_before_notifications_were_turned_on(owner):
    case = cases.create_case(owner, company="Northwind Labs", role="Backend Engineer")
    cases.add_event(owner, case["id"], "reply", actor="agent", summary="The recruiter wrote back")
    assert wp.pending(owner) == []                                         # no browser yet
    get_db().fetch("update public.case_event set at = now() - interval '1 hour' where case_id = %s::uuid", [case["id"]])
    wp.subscribe(owner, "https://fcm.googleapis.com/fcm/send/a", **KEYS)
    assert wp.pending(owner) == []                                         # older than the subscription


def test_drafts_and_news_are_pushed_once_and_dead_browsers_dropped(owner):
    wp.subscribe(owner, "https://fcm.googleapis.com/fcm/send/a", **KEYS, label="Laptop")
    wp.subscribe(owner, "https://updates.push.services.mozilla.com/wpush/v2/b", **KEYS)
    case = cases.create_case(owner, company="Northwind Labs", role="Backend Engineer")
    draft = actions.propose(owner, "send_email", {"to": "hr@example.invalid", "company": "Northwind Labs"}, agent="email_outreach",
                            idempotency_key="k1", case_id=case["id"], policy=POLICY)
    actions.review(owner, draft["id"], ok=True)
    cases.add_event(owner, case["id"], "interview", actor="agent", summary="Invite for a call on Tuesday")
    titles = {n["title"] for n in wp.pending(owner)}
    assert titles == {"Email ready for you", "Interview invite · Northwind Labs"}

    client, calls = fake({"https://updates.push.services.mozilla.com/wpush/v2/b": 410})
    result = wp.deliver(owner, client=client)
    assert result == {"sent": 2, "browsers": 2} and len(calls) == 4
    assert [s["label"] for s in wp.subscriptions(owner)] == ["Laptop"]    # the gone one is removed
    assert wp.pending(owner) == []
    assert wp.deliver(owner, client=client)["sent"] == 0                  # never twice


def test_unknown_push_hosts_are_refused(owner):
    with pytest.raises(ValueError):
        wp.subscribe(owner, "https://collector.example.org/push", **KEYS)
    assert wp.unsubscribe(owner, "https://collector.example.org/push") is False


def test_a_failing_expert_is_pushed_once_a_day(owner):
    wp.subscribe(owner, "https://fcm.googleapis.com/fcm/send/a", **KEYS)
    db = get_db()
    for _ in range(2):
        db.fetch("""insert into public.agent_runs (user_id, kind, status, inputs, idempotency_key)
                    values (%s::uuid, 'agent', 'failed', '{"agent": "recon"}', %s)""", [owner, str(uuid.uuid4())])
    now = datetime.now(timezone.utc) + timedelta(seconds=1)
    assert [n["title"] for n in wp.pending(owner, now=now)] == ["Recon keeps failing"]
