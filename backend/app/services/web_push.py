"""Web push: JobDots notifications in your browser, even when the tab is closed.

What is pushed (each once, only things that happened after you turned notifications on):
* drafts waiting for your approval (one notification per draft, opening Approvals);
* case news: a reply, an interview invite, a likely rejection, an accepted LinkedIn
  invitation, a calendar event added (opening the case);
* a page in the agent browser that needs you (a CAPTCHA, a sign-in, a filled form to submit), opening its case or the Dashboard;
* an expert failing again and again (2+ failures in an hour), once a day per expert.

Messages are encrypted for each browser (RFC 8291, aes128gcm) and signed with your VAPID key
(RFC 8292), both with `cryptography`/PyJWT; no extra dependency. Only the browser push services
listed in PUSH_HOSTS are ever called, so a subscription can't point JobDots elsewhere. Nothing
in a notification is a secret: a title, one line and a link inside the app.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import settings
from app.db import get_db

log = logging.getLogger(__name__)
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
              ".notify.windows.com", "web.push.apple.com", ".push.apple.com")
EVENTS = {"reply": "New reply", "interview": "Interview invite", "rejection": "Likely rejection",
          "linkedin_accepted": "Invitation accepted", "calendar_added": "Added to your calendar"}
KIND = {"send_email": "Email", "send_linkedin_invite": "LinkedIn invitation", "send_linkedin_dm": "LinkedIn message",
        "referral_request": "Referral ask", "create_calendar_event": "Calendar event"}
RECORD_SIZE = 4096
MAX_FAILURES = 5


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _private(text: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(unb64(text), "big"), ec.SECP256R1())


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


# --- RFC 8291 ---------------------------------------------------------------------------------

def encrypt(plaintext: bytes, ua_public: bytes, auth_secret: bytes, *, as_private: ec.EllipticCurvePrivateKey | None = None,
            salt: bytes | None = None) -> bytes:
    """The request body for one push message: aes128gcm header plus a single record."""
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    as_public = _raw_public(as_private.public_key())
    shared = as_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hmac(_hmac(auth_secret, shared), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    if len(plaintext) > RECORD_SIZE - 17 - 86:
        raise ValueError("Push message too long.")
    record = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public + record


# --- keys and VAPID ---------------------------------------------------------------------------

def configured() -> bool:
    return bool(settings.VAPID_PRIVATE_KEY)


def public_key() -> str:
    return b64(_raw_public(_private(settings.VAPID_PRIVATE_KEY).public_key())) if configured() else ""


def new_private_key() -> str:
    return b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))


def vapid_header(endpoint: str, *, now: float | None = None) -> str:
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": settings.VAPID_SUBJECT}
    token = jwt.encode(claims, _private(settings.VAPID_PRIVATE_KEY), algorithm="ES256")
    return f"vapid t={token}, k={public_key()}"


def allowed_endpoint(endpoint: str) -> bool:
    parts = urlsplit(endpoint or "")
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h.lstrip(".") or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


# --- subscriptions ----------------------------------------------------------------------------

def subscribe(user_id: str, endpoint: str, p256dh: str, auth: str, label: str = "") -> None:
    if not allowed_endpoint(endpoint):
        raise ValueError("That isn't a browser push service JobDots knows.")
    if len(unb64(p256dh)) != 65 or len(unb64(auth)) != 16:
        raise ValueError("The browser sent keys JobDots can't use.")
    get_db(user_id).fetch("""insert into public.push_subscription (user_id, endpoint, p256dh, auth, label) values (%s::uuid, %s, %s, %s, %s)
                             on conflict (endpoint) do update set user_id = excluded.user_id, p256dh = excluded.p256dh, auth = excluded.auth,
                             label = excluded.label, failures = 0""", [user_id, endpoint, p256dh, auth, label[:80]])


def unsubscribe(user_id: str, endpoint: str) -> bool:
    return bool(get_db(user_id).fetch("delete from public.push_subscription where user_id = %s::uuid and endpoint = %s returning id",
                                      [user_id, endpoint]))


def subscriptions(user_id: str) -> list[dict]:
    rows = get_db(user_id).fetch("""select endpoint, p256dh, auth, label, created_at, last_ok_at from public.push_subscription
                                    where user_id = %s::uuid order by created_at""", [user_id])
    return [dict(zip(("endpoint", "p256dh", "auth", "label", "created_at", "last_ok_at"), r)) for r in rows]


# --- what to push -----------------------------------------------------------------------------

def pending(user_id: str, *, now: datetime | None = None) -> list[dict]:
    """Notifications not sent yet, for things since notifications were turned on."""
    now = now or datetime.now(timezone.utc)
    db = get_db(user_id)
    since = db.fetch("select min(created_at) from public.push_subscription where user_id = %s::uuid", [user_id])[0][0]
    if since is None:
        return []
    since = max(since, now - timedelta(days=2))
    sent = {r[0] for r in db.fetch("select key from public.push_sent where user_id = %s::uuid and at > %s", [user_id, since - timedelta(days=1)])}
    out = []
    for aid, kind, payload in db.fetch("""select id::text, kind, payload from public.action where user_id = %s::uuid and status = 'reviewed'
                                          and kind = any(%s) and updated_at >= %s order by updated_at limit 20""", [user_id, list(KIND), since]):
        company = (payload or {}).get("company") or ""
        out.append({"key": f"action:{aid}", "title": f"{KIND[kind]} ready for you", "url": "/approvals", "tag": f"action-{aid}",
                    "body": f"{company + ': ' if company else ''}approve, edit or reject it in JobDots."})
    for eid, kind, summary, company, case_id in db.fetch("""select e.id, e.kind, e.summary, c.company, c.id::text from public.case_event e
                                                            join public.job_case c on c.id = e.case_id where e.user_id = %s::uuid
                                                            and e.kind = any(%s) and e.at >= %s order by e.id limit 20""",
                                                         [user_id, list(EVENTS), since]):
        out.append({"key": f"event:{eid}", "title": f"{EVENTS[kind]}{' · ' + company if company else ''}", "body": (summary or "")[:180],
                    "url": f"/cases/{case_id}", "tag": f"event-{eid}"})
    for hid, agent, need, url, case_id in db.fetch("""select id::text, agent, need, url, case_id::text from public.browser_handoff where user_id = %s::uuid
                                             and status = 'waiting' and created_at >= %s order by created_at limit 10""", [user_id, since]):
        from urllib.parse import urlsplit
        name, host = agent.replace('_', ' ').title(), urlsplit(url).hostname
        if need == "review":
            title, body = f"{name} filled a form for you", f"On {host}. Check it and submit it yourself; {name} stopped before Submit."
        else:
            what = {"captcha": "A check that you are human", "login": "A sign-in", "form": "A page without the application form"}.get(need, "A page")
            title, body = f"{name} needs you", f"{what} on {host}. Take over, then hand back."
        out.append({"key": f"handoff:{hid}", "title": title, "body": body, "url": f"/cases/{case_id}" if case_id else "/", "tag": f"handoff-{hid}"})
    for agent, n in db.fetch("""select inputs->>'agent', count(*) from public.agent_runs where user_id = %s::uuid and kind = 'agent'
                                and status = 'failed' and updated_at >= %s group by 1 having count(*) >= 2""",
                             [user_id, max(since, now - timedelta(hours=1))]):
        name = (agent or "An expert").replace("_", " ").title()
        out.append({"key": f"failing:{agent}:{now:%Y-%m-%d}", "title": f"{name} keeps failing", "body": f"{n} failed runs in the last hour.",
                    "url": f"/experts/{agent}?tab=schedules", "tag": f"failing-{agent}"})
    return [n for n in out if n["key"] not in sent]


# --- sending ----------------------------------------------------------------------------------

def send(client: httpx.Client, sub: dict, message: dict) -> int:
    """POST one encrypted message; returns the push service's status code."""
    if not allowed_endpoint(sub["endpoint"]):
        return 400
    body = encrypt(json.dumps(message, separators=(",", ":")).encode(), unb64(sub["p256dh"]), unb64(sub["auth"]))
    response = client.post(sub["endpoint"], content=body, headers={
        "Authorization": vapid_header(sub["endpoint"]), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "TTL": "86400", "Urgency": "high" if message.get("key", "").startswith("action:") else "normal"})
    return response.status_code


def deliver(user_id: str, messages: list[dict] | None = None, *, client: httpx.Client | None = None, record: bool = True) -> dict:
    """Send pending notifications (or the given ones) to every browser. Each is recorded first, so
    nothing is sent twice even if a browser is unreachable."""
    if not configured():
        return {"sent": 0, "browsers": 0}
    db = get_db(user_id)
    subs = subscriptions(user_id)
    messages = pending(user_id) if messages is None else messages
    if not subs or not messages:
        return {"sent": 0, "browsers": len(subs)}
    own = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=False, trust_env=False)
    sent = 0
    try:
        for message in messages:
            if record and not db.fetch("""insert into public.push_sent (user_id, key) values (%s::uuid, %s)
                                          on conflict do nothing returning key""", [user_id, message["key"]]):
                continue
            for sub in subs:
                try:
                    status = send(client, sub, message)
                except httpx.HTTPError as exc:
                    log.info("Push to one browser failed (%s)", type(exc).__name__)
                    status = 0
                if status in (404, 410):                    # the browser unsubscribed or the subscription expired
                    db.fetch("delete from public.push_subscription where endpoint = %s", [sub["endpoint"]])
                elif 200 <= status < 300:
                    sent += 1
                    db.fetch("update public.push_subscription set last_ok_at = now(), failures = 0 where endpoint = %s", [sub["endpoint"]])
                else:
                    db.fetch("""delete from public.push_subscription where endpoint = %s and failures + 1 >= %s""", [sub["endpoint"], MAX_FAILURES])
                    db.fetch("update public.push_subscription set failures = failures + 1 where endpoint = %s", [sub["endpoint"]])
    finally:
        if own:
            client.close()
    return {"sent": sent, "browsers": len(subs)}
