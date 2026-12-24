"""No signing keys or actual routes: deterministic local callback doubles."""
import base64
import copy
from datetime import datetime, timezone
import hashlib
import hmac

import pytest

from admincenter.keys import canonical
from admincenter.mobile_authority import Unavailable
from admincenter.mobile_status import (AUDIENCE, STATUS_TTL, VerifiedMobileStatus,
                                       issue_mobile_status, verify_mobile_status)
from test_mobile_reader_authority_boundary import env, register, pair, PHONE, OTHER

NONCE = base64.urlsafe_b64encode(b"a" * 16).decode().rstrip("=")
OTHER_NONCE = base64.urlsafe_b64encode(b"b" * 16).decode().rstrip("=")
KEY_ID = "fixture-only"


# Deliberately NOT cryptography or a real signature key. A deterministic
# callback double lets the tests check canonical bytes, bounds and tampering.
def sign(message):
    return hashlib.sha512(b"synthetic-dummy-signature/" + message).digest()


def verify(message, sig):
    return hmac.compare_digest(sign(message), sig)


def issued(authority, raw, nonce=NONCE, device=PHONE, signer=sign):
    return issue_mobile_status(authority, raw, device, nonce, key_id=KEY_ID, signer=signer)


def checked(value, raw, now, nonce=NONCE, device=PHONE, key=KEY_ID, verifier=verify):
    return verify_mobile_status(value, raw, device, nonce, key_id=key, now=now, verifier=verifier)


def resign(value):
    value["sig"] = base64.b64encode(sign(canonical(value["payload"]))).decode()
    return value


def test_status_scope_and_strict_signed_recipient_binding(env):
    accounts, mobile, _, clock = env
    web = register(accounts)
    raw, pending = pair(mobile, web, PHONE)
    value = issued(mobile, raw)
    assert set(value) == {"payload", "sig"}
    p = value["payload"]
    assert set(p) == {"v", "audience", "key_id", "device_id", "grant_tag", "nonce", "checked_at", "access_until"}
    assert p["audience"] == AUDIENCE and p["key_id"] == KEY_ID and p["device_id"] == PHONE
    assert raw not in str(value) and pending not in str(value)
    assert checked(value, raw, clock[0]) == VerifiedMobileStatus(clock[0], clock[0] + STATUS_TTL)
    for wrong in ("ps1_" + "X" * 43, pending, "pm2_" + "Z" * 43, web):
        with pytest.raises(Unavailable):
            issued(mobile, wrong)
        with pytest.raises(Unavailable):
            checked(value, wrong, clock[0])
    for kwargs in ({"device": OTHER}, {"nonce": OTHER_NONCE}, {"key": "other-key"},
                   {"verifier": lambda *_: 1}, {"verifier": lambda *_: False}):
        with pytest.raises(Unavailable):
            checked(value, raw, clock[0], **kwargs)
    for field, altered in (("audience", "courtmon-license/1"), ("v", True),
                           ("device_id", OTHER), ("nonce", OTHER_NONCE),
                           ("grant_tag", "0" * 64), ("key_id", "new-key"),
                           ("checked_at", clock[0]+1), ("access_until", clock[0]+61)):
        changed = copy.deepcopy(value)
        changed["payload"][field] = altered
        with pytest.raises(Unavailable):
            # Reject even if injected callback says this altered payload was signed.
            checked(resign(changed), raw, clock[0])
    for field in ("account_id", "firm_id", "items", "node_id", "scope"):
        changed = copy.deepcopy(value);changed["payload"][field] = "unexpected"
        with pytest.raises(Unavailable):
            checked(resign(changed), raw, clock[0])
    changed = copy.deepcopy(value);changed["sig"] = "A" * 88
    with pytest.raises(Unavailable):
        checked(changed, raw, clock[0])


def test_expiry_payment_bound_revocation_and_replacement(env):
    accounts, mobile, _, clock = env
    web = register(accounts)
    raw, _ = pair(mobile, web, PHONE)
    identity = mobile.authorize(raw, PHONE)
    end = clock[0] + 20
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",
        (datetime.fromtimestamp(end,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),identity.firm_id))
    accounts.db.commit()
    value = issued(mobile, raw)
    assert value["payload"]["access_until"] == end
    assert checked(value, raw, end-1).access_until == end
    with pytest.raises(Unavailable):
        checked(value, raw, end)
    with pytest.raises(Unavailable):
        checked(value, raw, clock[0]-1)
    clock[0] = end
    with pytest.raises(Unavailable):
        issued(mobile, raw)
    mobile.revoke_phone(web, consent=True)
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",
        (datetime.fromtimestamp(end+3600,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),identity.firm_id))
    accounts.db.commit()
    with pytest.raises(Unavailable):
        issued(mobile, raw)
    current, _ = pair(mobile, web, PHONE)
    assert current != raw
    # Same device but new credential: no old status replay.
    old_time = value["payload"]["checked_at"]
    with pytest.raises(Unavailable):
        checked(value, current, old_time)
    assert checked(issued(mobile, current), current, clock[0]).access_until == clock[0]+STATUS_TTL


def test_signer_failure_or_expired_completion_never_returns_status(env):
    accounts, mobile, _, clock = env
    web = register(accounts)
    raw, _ = pair(mobile, web, PHONE)
    with pytest.raises(Unavailable):
        issued(mobile, raw, signer=lambda _: b"short")
    with pytest.raises(Unavailable):
        issued(mobile, raw, nonce="not-canonical")
    def failing(_):
        raise RuntimeError("synthetic private detail")
    with pytest.raises(Unavailable, match="^Mobile status unavailable$"):
        issued(mobile, raw, signer=failing)
    def delayed(message):
        clock[0] += STATUS_TTL
        return sign(message)
    with pytest.raises(Unavailable):
        issued(mobile, raw, signer=delayed)
    # No signing side effect on the existing independent authority.
    assert mobile.authorize(raw, PHONE)
