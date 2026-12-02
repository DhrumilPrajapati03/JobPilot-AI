"""Web push: RFC 8291 encryption against the RFC's own example, VAPID signing, and the push-host allowlist."""
import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.services import web_push as wp

# RFC 8291, Appendix A.
RFC = {
    "plaintext": b"When I grow up, I want to be a watermelon",
    "as_private": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw",
    "ua_private": "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94",
    "ua_public": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
    "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    "salt": "DGv6ra1nlYgDCS1FRnbzlw",
    "body": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
            "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN",
}


def decrypt(body: bytes, ua_private, auth: bytes) -> bytes:
    """The browser's side, written from the RFC, to check messages JobDots builds."""
    from cryptography.hazmat.primitives.asymmetric import ec
    salt, keylen = body[:16], body[20]
    as_public, record = body[21:21 + keylen], body[21 + keylen:]
    ua_public = wp._raw_public(ua_private.public_key())
    shared = ua_private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ikm = wp._hmac(wp._hmac(auth, shared), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = wp._hmac(salt, ikm)
    plain = AESGCM(wp._hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]).decrypt(wp._hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12], record, None)
    return plain.rstrip(b"\x00")[:-1]


def test_encryption_matches_the_rfc_example():
    body = wp.encrypt(RFC["plaintext"], wp.unb64(RFC["ua_public"]), wp.unb64(RFC["auth"]),
                      as_private=wp._private(RFC["as_private"]), salt=wp.unb64(RFC["salt"]))
    assert wp.b64(body) == RFC["body"]


def test_a_browser_can_read_what_jobdots_sends():
    ua = wp._private(RFC["ua_private"])
    message = json.dumps({"title": "Email ready for you", "url": "/approvals"}).encode()
    body = wp.encrypt(message, wp._raw_public(ua.public_key()), b"0123456789abcdef")
    assert decrypt(body, ua, b"0123456789abcdef") == message


def test_vapid_token_is_signed_for_the_push_service(monkeypatch):
    monkeypatch.setattr(wp.settings, "VAPID_PRIVATE_KEY", wp.new_private_key())
    header = wp.vapid_header("https://fcm.googleapis.com/fcm/send/abc", now=1_000_000)
    token, key = header.removeprefix("vapid t=").split(", k=")
    assert key == wp.public_key() and len(wp.unb64(key)) == 65
    public = wp._private(wp.settings.VAPID_PRIVATE_KEY).public_key()
    claims = jwt.decode(token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com", options={"verify_exp": False})
    assert claims["exp"] == 1_000_000 + 12 * 3600 and claims["sub"].startswith("mailto:")


@pytest.mark.parametrize("endpoint, ok", [
    ("https://fcm.googleapis.com/fcm/send/abc", True), ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("https://wns2-par02p.notify.windows.com/w/?token=x", True), ("https://web.push.apple.com/abc", True),
    ("http://fcm.googleapis.com/fcm/send/abc", False), ("https://evil.example.org/fcm.googleapis.com", False),
    ("https://fcm.googleapis.com.evil.example.org/x", False), ("https://127.0.0.1/x", False)])
def test_only_browser_push_services_are_called(endpoint, ok):
    assert wp.allowed_endpoint(endpoint) is ok


def test_send_posts_an_encrypted_signed_message(monkeypatch):
    monkeypatch.setattr(wp.settings, "VAPID_PRIVATE_KEY", wp.new_private_key())
    ua = wp._private(RFC["ua_private"])
    seen = {}

    def handler(request: httpx.Request):
        seen.update(headers=request.headers, body=request.content)
        return httpx.Response(201)
    sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "p256dh": wp.b64(wp._raw_public(ua.public_key())), "auth": RFC["auth"]}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert wp.send(client, sub, {"key": "action:1", "title": "Email ready for you"}) == 201
    assert seen["headers"]["content-encoding"] == "aes128gcm" and seen["headers"]["urgency"] == "high"
    assert json.loads(decrypt(seen["body"], ua, wp.unb64(RFC["auth"])))["title"] == "Email ready for you"
