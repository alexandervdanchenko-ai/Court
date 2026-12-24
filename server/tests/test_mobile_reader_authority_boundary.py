"""Cross-authority compatibility, in-memory only; no route, signing or feature enablement."""
from datetime import datetime, timezone
from pathlib import Path
import json

import pytest

from admincenter.accounts import Accounts, AuthError, DesktopTransferRequired, _token
from admincenter.mobile_authority import MobileAuthority, Unavailable, PAIR_TTL, SESSION_TTL
from admincenter.personal_relay import PersonalRelay, TOKEN_RE, digest
from admincenter.storage import Storage

FIXTURE = json.loads((Path(__file__).resolve().parents[2] /
    "tests/fixtures/mobile_authority_wire_boundary.json").read_text(encoding="utf-8"))
NOW = FIXTURE["clock"]
PHONE = FIXTURE["device_id"]
OTHER = "synthetic_other_phone"
PC_A, PC_B = "synthetic_desktop_a", "synthetic_desktop_b"
EMAIL = "synthetic@example.invalid"
PASSWORD = "synthetic-password-for-test"
IP = "192.0.2.1"


@pytest.fixture
def env():
    store = Storage(":memory:")
    clock = [NOW]
    owner = Accounts(store, clock=lambda: clock[0])
    try:
        # Only the explicitly isolated test constructor is exercised; no Flask
        # application, production migration, route registration or signers.
        yield owner, MobileAuthority(owner, enabled=True), PersonalRelay(owner), clock
    finally:
        store.close_current()


def login(accounts, email=EMAIL, *, kind="web", install=None, transfer=False):
    raw, limited = accounts.login(email, PASSWORD, IP, kind=kind,
                                  install_id=install, transfer=transfer)
    assert raw and not limited
    return raw


def register(accounts, email=EMAIL):
    recipient, token = accounts.challenge(email, "register", IP)
    assert recipient == email
    accounts.complete_challenge(token, PASSWORD, "register", IP)
    return login(accounts, email)


def pair(authority, web, device):
    offer = authority.begin_pair(web, device, consent=True)
    assert set(offer) == {"pairing_token", "device_id", "expires_at"}
    assert offer["device_id"] == device and offer["expires_at"] == authority.accounts.now() + PAIR_TTL
    assert offer["pairing_token"].startswith("mp2_")
    result = authority.complete_pair(offer["pairing_token"], device)
    assert set(result) == {"token", "device_id", "expires_at"}
    assert result["token"].startswith("pm2_") and result["device_id"] == device
    assert result["expires_at"] == authority.accounts.now() + SESSION_TTL
    with pytest.raises(Unavailable):
        authority.complete_pair(offer["pairing_token"], device)
    return result["token"], offer["pairing_token"]


def test_legacy_reader_and_independent_phone_are_not_interchangeable(env):
    accounts, mobile, relay, clock = env
    web = register(accounts)
    desktop = login(accounts, kind="desktop", install=PC_A)
    raw, offer = pair(mobile, web, PHONE)
    identity = mobile.authorize(raw, PHONE)

    # Model one already-issued legacy v3 reader, without signing a permit or
    # enabling its HTTP route. Its session/node association is the real schema.
    legacy = "ps1_" + "L" * 43
    accounts.db.execute("INSERT INTO personal_relay_tokens(token_hash,account_id,session_hash,"
        "scope,device_id,node_id,expires_at) VALUES(?,?,?,?,?,?,?)",
        (digest(legacy), identity.account_id, _token(desktop), "mobile_read", PHONE,
         "synthetic-node", clock[0] + 300))
    accounts.db.commit()
    old = relay.authorize(digest(legacy), PHONE, "GET", "/api/sync/snapshot")
    assert old["bound_node"] == "synthetic-node"
    assert set(old["access"]) == {"checked_at", "subscription_until", "access_until"}
    assert TOKEN_RE.fullmatch(legacy)
    for wrong in (raw, offer, web, desktop):
        assert not TOKEN_RE.fullmatch(wrong)
        with pytest.raises(PermissionError):
            relay.authorize(digest(wrong), PHONE, "GET", "/api/sync/snapshot")
    for wrong in (legacy, offer, web, desktop, "pq1_" + "Q" * 43, "pl1_" + "P" * 43):
        with pytest.raises(Unavailable):
            mobile.authorize(wrong, PHONE)
    assert accounts.session(raw) is None
    with pytest.raises(AuthError):
        accounts.desktop_payment_owner(raw, PC_A)
    with pytest.raises(Unavailable):
        mobile.authorize(raw, OTHER)

    # Ordinary second-PC login is denied; explicit transfer retires the old
    # desktop-linked snapshot reader but NOT independently paired phone.
    with pytest.raises(DesktopTransferRequired):
        login(accounts, kind="desktop", install=PC_B)
    assert mobile.authorize(raw, PHONE) == identity
    login(accounts, kind="desktop", install=PC_B, transfer=True)
    with pytest.raises(PermissionError):
        relay.authorize(digest(legacy), PHONE, "GET", "/api/sync/snapshot")
    assert mobile.authorize(raw, PHONE) == identity


def _proposed_status_fixture_only(identity, now):
    """Semantic wire proposal only: NOT a signed status or runtime serializer."""
    assert identity.access_until > now
    return {"v": 1, "audience": "courtmonitor-commercial-mobile",
            "device_id": identity.device_id, "checked_at": now,
            "access_until": min(now + FIXTURE["proposed_status_ttl_seconds"], identity.access_until)}


def test_unsigned_status_fixture_mapping_is_account_device_and_expiry_bound(env):
    accounts, mobile, relay, clock = env
    web = register(accounts)
    raw, _ = pair(mobile, web, PHONE)
    other_web = register(accounts, "second@example.invalid")
    other_raw, _ = pair(mobile, other_web, OTHER)
    identity = mobile.authorize(raw, PHONE)
    other_identity = mobile.authorize(other_raw, OTHER)
    assert identity.account_id != other_identity.account_id
    assert identity.firm_id != other_identity.firm_id
    status = _proposed_status_fixture_only(identity, clock[0])
    assert status == FIXTURE["proposed_status_payload_only_no_signature"]
    # This is deliberately not the legacy v3 reader's access+items envelope;
    # there is no case, node, account, firm, desktop or payment grant.
    assert set(status) == {"v", "audience", "device_id", "checked_at", "access_until"}
    assert status["access_until"] <= identity.access_until
    with pytest.raises(Unavailable):
        mobile.authorize(raw, OTHER)
    end = clock[0] + 20
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",
        (datetime.fromtimestamp(end, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), identity.firm_id))
    accounts.db.commit()
    assert _proposed_status_fixture_only(mobile.authorize(raw, PHONE), clock[0])["access_until"] == end
    clock[0] = end
    with pytest.raises(Unavailable):
        mobile.authorize(raw, PHONE)
    # Revocation still works while unpaid, remains revoked when paid again,
    # and does not invalidate another account or the other phone.
    mobile.revoke_phone(web, consent=True)
    future = end + 86400
    accounts.db.execute("UPDATE firms SET paid_until=? WHERE id=?",
        (datetime.fromtimestamp(future, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), identity.firm_id))
    accounts.db.commit()
    with pytest.raises(Unavailable):
        mobile.authorize(raw, PHONE)
    assert mobile.authorize(other_raw, OTHER) == other_identity
