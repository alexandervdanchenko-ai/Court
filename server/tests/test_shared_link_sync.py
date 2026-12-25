"""Synthetic service calls, real SQLite transactions, ephemeral keys, no sockets."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter import keys
from admincenter.accounts import Accounts, OFFLINE_LEASE
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.shared_link_sync import SharedLinks, Conflict
from admincenter.storage import Storage
from courtmon import sync
from courtmon.shared_link_view import complete_view, compare_views
from test_mobile_reader_authority_boundary import (
    register, login, pair, NOW, PC_A, PC_B, PHONE, OTHER,
)

A = "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"
B = "https://www.vsrf.ru/lk/practice/claims/123"


def call(channel, *args):
    key, exchange = channel
    packet = sync.seal(key, list(args))
    reply = sync.unseal(key, exchange(packet))
    assert set(reply) == {"reply_to", "result"}
    assert reply["reply_to"] == sha256(packet.encode("ascii")).hexdigest()
    return reply["result"]


@pytest.fixture
def authority(tmp_path, monkeypatch):
    private = Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys, "load_private", lambda: private)
    store = Storage(tmp_path / "synthetic.sqlite")
    clock = [NOW]
    try:
        yield MobileAuthority(Accounts(store, clock=lambda: clock[0]), enabled=True), clock
    finally:
        store.close_current()


def desktop(accounts, device, transfer=False):
    return login(accounts, kind="desktop", install=device, transfer=transfer)


@pytest.fixture
def lab(authority):
    mobile, clock = authority
    accounts = mobile.accounts
    service = SharedLinks(mobile, enabled=True)
    web = register(accounts)
    pc = desktop(accounts, PC_A)
    assert accounts.desktop_lease(pc, PC_A)["state"] == "active"
    raw, _ = pair(mobile, web, PHONE)
    return SimpleNamespace(service=service, mobile=mobile, accounts=accounts, web=web,
                           clock=clock, raw=raw, token=pc, pc=service.channel(pc, PC_A),
                           phone=service.channel(raw, PHONE))


def test_disabled_no_schema(authority):
    auth, _ = authority
    for args in ({}, {"enabled": 1}, {"enabled": "true"}, {"enabled": False}):
        with pytest.raises(Unavailable):
            SharedLinks(auth, **args)
    assert not auth.db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'shared_link_%'").fetchall()


def test_add_and_complete_view(lab):
    before = complete_view("lab", 0, [], complete=True)
    assert call(lab.pc, "add", 0, A) == {"accepted": 1}
    after = complete_view("lab", **call(lab.phone, "read"), complete=True)
    assert compare_views(before, after).added == (A,)
    assert call(lab.phone, "add", 1, B) == {"accepted": 2}
    assert call(lab.pc, "read") == {"revision": 2, "links": [A, B]}


def test_remove(lab):
    call(lab.pc, "add", 0, A)
    call(lab.phone, "remove", 1, A)
    assert call(lab.pc, "read") == {"revision": 2, "links": []}


def test_tombstone_retains_only_identifiers(lab):
    call(lab.phone, "add", 0, A)
    call(lab.pc, "remove", 1, A)
    rows = lab.accounts.db.execute("SELECT * FROM shared_link_changes ORDER BY revision").fetchall()
    assert rows[0].keys() == ["owner", "revision", "link_id", "removed", "url"]
    assert [(r["revision"], r["removed"], r["url"]) for r in rows] == [(1, 0, None), (2, 1, None)]
    assert rows[0]["link_id"] == rows[1]["link_id"]
    assert len(rows[0]["link_id"]) == 32


def test_readd_old_remove_cannot_erase(lab):
    call(lab.pc, "add", 0, A)
    call(lab.phone, "remove", 1, A)
    call(lab.pc, "add", 2, A)
    assert call(lab.phone, "remove", 1, A) == {"accepted": 2}
    assert call(lab.phone, "read") == {"revision": 3, "links": [A]}


def test_idempotent_retry_no_resurrection(lab):
    packet = sync.seal(lab.pc[0], ["add", 0, A])
    for _ in range(2):
        assert sync.unseal(lab.pc[0], lab.pc[1](packet))["result"] == {"accepted": 1}
    call(lab.phone, "remove", 1, A)
    assert call(lab.pc, "add", 0, A) == {"accepted": 1}
    assert call(lab.pc, "read")["links"] == []


def test_conflicting_versions(lab):
    call(lab.pc, "add", 0, A)
    for change in (("add", 0, B), ("remove", 0, A), ("add", 2, B),
                   ("add", 1, A), ("remove", 1, B)):
        with pytest.raises(Conflict):
            call(lab.phone, *change)
    assert call(lab.phone, "read") == {"revision": 1, "links": [A]}


def test_simultaneous_distinct_writers(lab):
    barrier = Barrier(2)

    def write(channel, url):
        try:
            barrier.wait(timeout=5)
            call(channel, "add", 0, url)
            return url
        except Conflict:
            return None
        finally:
            lab.accounts.st.close_current()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(write, (lab.pc, lab.phone), (A, B)))
    assert results.count(None) == 1
    assert call(lab.phone, "read") == {"revision": 1, "links": list(filter(None, results))}
    loser = (A, B)[results.index(None)]
    call(lab.pc, "add", 1, loser)
    assert call(lab.phone, "read")["links"] == [A, B]


def test_transfer_keeps_phone(lab):
    call(lab.pc, "add", 0, A)
    new = desktop(lab.accounts, PC_B, transfer=True)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "waiting_for_previous"
    with pytest.raises(Unavailable):
        lab.service.channel(new, PC_B)
    with pytest.raises(Unavailable):
        call(lab.pc, "read")
    call(lab.phone, "add", 1, B)
    lab.accounts.desktop_release(lab.token, PC_A)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "active"
    assert call(lab.service.channel(new, PC_B), "read") == call(lab.phone, "read")


def test_expired_mobile(lab):
    lab.accounts.db.execute("UPDATE mobile_authority_sessions SET expires_at=?", (NOW,))
    lab.accounts.db.commit()
    with pytest.raises(Unavailable):
        call(lab.phone, "add", 0, A)
    assert call(lab.pc, "read")["revision"] == 0


def test_expired_desktop_permit(lab):
    lab.clock[0] += OFFLINE_LEASE
    with pytest.raises(Unavailable):
        call(lab.pc, "read")
    assert call(lab.phone, "read")["revision"] == 0


def test_revoke_denies_even_retry(lab):
    call(lab.phone, "add", 0, A)
    lab.mobile.revoke_phone(lab.web, consent=True)
    for args in (("read",), ("add", 0, A), ("remove", 1, A)):
        with pytest.raises(Unavailable):
            call(lab.phone, *args)
    assert call(lab.pc, "read")["links"] == [A]


def test_different_owner_same_device(lab):
    call(lab.pc, "add", 0, A)
    web = register(lab.accounts, "other@example.invalid")
    raw, _ = pair(lab.mobile, web, PHONE)
    other = lab.service.channel(raw, PHONE)
    assert call(other, "read") == {"revision": 0, "links": []}
    call(other, "add", 0, B)
    assert call(lab.phone, "read")["links"] == [A]
    assert call(other, "read")["links"] == [B]


def test_wrong_family_and_device(lab):
    for token, device in ((lab.web, PHONE), ("ps1_" + "Z"*43, PHONE),
                          (lab.raw, OTHER), (lab.token, PC_B)):
        with pytest.raises(Unavailable):
            lab.service.channel(token, device)


def test_tamper_and_cross_channel(lab):
    packet = sync.seal(lab.pc[0], ["add", 0, A])
    with pytest.raises(Unavailable):
        lab.phone[1](packet)
    with pytest.raises(Unavailable):
        lab.pc[1](("A" if packet[0] != "A" else "B") + packet[1:])
    assert call(lab.pc, "read")["revision"] == 0


def test_strict_minimal_payload(lab):
    for field in ("account_id", "case_id", "notes", "participants", "password", "documents"):
        with pytest.raises(ValueError):
            call(lab.pc, "add", 0, A, {field: "PRIVATE"})
    for url in (A + "?participant=PRIVATE", A + "#PRIVATE", "https://example.invalid/", {},
                "https://www.mos-gorsud.ru/mgs/services/cases/civil/details/" + A[-36:] + "?x=PRIVATE"):
        with pytest.raises(ValueError):
            call(lab.pc, "add", 0, url)
    with pytest.raises(ValueError):
        call(lab.pc, "add", False, A)
    assert call(lab.phone, "read") == {"revision": 0, "links": []}


def test_tombstone_write_failure_rolls_back(lab):
    call(lab.pc, "add", 0, A)
    lab.accounts.db.execute("""CREATE TEMP TRIGGER fail_marker BEFORE INSERT
        ON shared_link_changes WHEN NEW.removed=1
        BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="synthetic write failure"):
        call(lab.phone, "remove", 1, A)
    assert call(lab.pc, "read") == {"revision": 1, "links": [A]}


def test_permit_expires_before_commit(lab, monkeypatch):
    original = sync.seal

    def delayed(key, value):
        packet = original(key, value)
        if isinstance(value, dict) and "reply_to" in value:
            lab.clock[0] += OFFLINE_LEASE
        return packet

    with monkeypatch.context() as patch:
        patch.setattr(sync, "seal", delayed)
        with pytest.raises(Unavailable):
            call(lab.pc, "add", 0, A)
    assert call(lab.phone, "read") == {"revision": 0, "links": []}


def test_expired_subscription_blocks_both(lab):
    lab.accounts.db.execute("UPDATE firms SET paid_until='2001-01-01 00:00:00'")
    lab.accounts.db.commit()
    for channel in (lab.pc, lab.phone):
        with pytest.raises(Unavailable):
            call(channel, "read")
        with pytest.raises(Unavailable):
            call(channel, "add", 0, A)


def test_wire_rejects_noncanonical_container_and_objects(lab):
    key, exchange = lab.pc
    packet = sync.seal(key, ["add", 0, A])
    for invalid in (packet + " ", packet + "!", "X" * 8193, b"wrong"):
        with pytest.raises(Unavailable):
            exchange(invalid)
    with pytest.raises(ValueError):
        exchange(sync.seal(key, {"op": "add", "base": 0, "url": A, "owner": 2}))
    assert call(lab.phone, "read")["revision"] == 0
