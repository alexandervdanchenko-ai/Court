"""Synthetic independent SQLite Storage and deterministic failure interleavings."""
from contextlib import contextmanager
from hashlib import sha256

import pytest
from admincenter.accounts import Accounts
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.shared_link_sync import Conflict
from admincenter.storage import Storage
from courtmon import sync
from durable_link_channel_lab import DurableLinkLab
from test_shared_link_sync import A, B, PHONE, PC_A, PC_B, authority, desktop, lab


def packet(channel, *op):
    return sync.seal(channel[0], [channel[1](), list(op)])


def send(channel, body, **kwargs):
    response = sync.unseal(channel[0], channel[2](body, **kwargs))
    assert response["reply_to"] == sha256(body.encode("ascii")).hexdigest()
    return response["result"]


def call(channel, *op):
    return send(channel, packet(channel, *op))


@pytest.fixture
def second(lab):
    store = Storage(lab.accounts.st.path)
    try:
        yield DurableLinkLab(MobileAuthority(Accounts(store, clock=lambda: lab.clock[0]), enabled=True), enabled=True)
    finally:
        store.close_current()


@pytest.mark.parametrize("role", ["phone", "pc"])
def test_replacement_across_independent_storage_denies_retained_generation(lab, second, role):
    first = DurableLinkLab(lab.mobile, enabled=True)
    token, device = (lab.raw, PHONE) if role == "phone" else (lab.token, PC_A)
    old = first.channel(token, device)
    old_body = packet(old, "add", 0, A)
    fresh = second.channel(token, device)
    with pytest.raises(Unavailable):
        send(old, old_body)
    with pytest.raises(Unavailable):
        old[1]()
    assert call(fresh, "read") == {"revision": 0, "links": []}


def test_consumed_nonce_stays_consumed_after_connection_restart(lab, second):
    channel = second.channel(lab.raw, PHONE)
    body = packet(channel, "add", 0, A)
    assert send(channel, body) == {"accepted": 1}
    # Force reopen of independent SQLite connection; no nonce cache in the repo.
    second._authority.accounts.st.close_current()
    with pytest.raises(Conflict):
        send(channel, body)
    assert call(channel, "read") == {"revision": 1, "links": [A]}
    assert call(channel, "add", 0, A) == {"accepted": 1}  # fresh nonce, exact operation retry


def test_failed_operation_consumes_nonce_and_preserves_old_list(lab, second):
    channel = second.channel(lab.raw, PHONE)
    body = packet(channel, "add", 0, A)
    def fail(_):
        raise RuntimeError("synthetic signing failure")
    with pytest.raises(RuntimeError):
        send(channel, body, finish=fail)
    second._authority.accounts.st.close_current()
    with pytest.raises(Conflict):
        send(channel, body)
    assert call(channel, "read") == {"revision": 0, "links": []}


@pytest.mark.parametrize("replace", ["after_consume", "after_commit"])
def test_generation_rechecked_after_each_transaction(lab, second, monkeypatch, replace):
    first = DurableLinkLab(lab.mobile, enabled=True)
    old = first.channel(lab.raw, PHONE)
    body = packet(old, "add", 0, A)
    actual = lab.mobile._transaction
    calls = 0
    fresh = []
    @contextmanager
    def interleave():
        nonlocal calls
        with actual() as db:
            yield db
        calls += 1
        if calls == (1 if replace == "after_consume" else 2):
            fresh.append(second.channel(lab.raw, PHONE))
    monkeypatch.setattr(lab.mobile, "_transaction", interleave)
    with pytest.raises(Unavailable):
        send(old, body)
    assert call(fresh[0], "read")["revision"] == int(replace == "after_commit")
    assert call(fresh[0], "add", 0, A) == {"accepted": 1}


def test_new_pc_preserves_phone_and_logout_revokes_phone(lab, second):
    first = DurableLinkLab(lab.mobile, enabled=True)
    pc = first.channel(lab.token, PC_A)
    phone = second.channel(lab.raw, PHONE)
    assert call(pc, "add", 0, A) == {"accepted": 1}
    new = desktop(lab.accounts, PC_B, transfer=True)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "waiting_for_previous"
    with pytest.raises(Unavailable):
        first.channel(new, PC_B)
    with pytest.raises(Unavailable):
        call(pc, "read")
    assert call(phone, "add", 1, B) == {"accepted": 2}
    lab.accounts.desktop_release(lab.token, PC_A)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "active"
    current_pc = first.channel(new, PC_B)
    assert call(current_pc, "read") == call(phone, "read")
    lab.mobile.logout_phone(lab.raw, PHONE)
    with pytest.raises(Unavailable):
        phone[1]()
    assert call(current_pc, "read")["revision"] == 2


def test_nonce_expiry_and_foreign_nonce_no_data(lab, second):
    first = DurableLinkLab(lab.mobile, enabled=True)
    pc = first.channel(lab.token, PC_A)
    phone = second.channel(lab.raw, PHONE)
    foreign = pc[1]()
    with pytest.raises(Conflict):
        send(phone, sync.seal(phone[0], [foreign, ["read"]]))
    expired = packet(phone, "read")
    lab.clock[0] += 60
    with pytest.raises(Conflict):
        send(phone, expired)
    assert call(phone, "read") == {"revision": 0, "links": []}


def test_schema_damage_fails_closed_without_reinitializing(lab, second):
    phone = second.channel(lab.raw, PHONE)
    lab.accounts.db.execute("DROP INDEX lab_link_generation_expiry")
    lab.accounts.db.commit()
    with pytest.raises(Unavailable):
        phone[1]()
    with pytest.raises(Unavailable):
        DurableLinkLab(lab.mobile, enabled=True)


def test_persistent_metadata_has_no_raw_session_device_key_or_case_data(lab, second):
    phone = second.channel(lab.raw, PHONE)
    call(phone, "add", 0, A)
    row = lab.accounts.db.execute("SELECT * FROM lab_link_generation").fetchone()
    assert row.keys() == ['owner','role','generation','session_digest','device_digest','issued','expires','nonce_digest','nonce_issued']
    assert all(type(row[name]) is bytes and len(row[name]) == 32 for name in ('generation','session_digest','device_digest'))
    assert row['nonce_digest'] is None and row['nonce_issued'] is None
    assert phone[0] not in tuple(row) and lab.raw not in tuple(row) and PHONE not in tuple(row) and A not in tuple(row)


def test_concurrent_same_nonce_one_winner(lab, second):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    channel = second.channel(lab.raw, PHONE)
    body = packet(channel, "add", 0, A)
    barrier = Barrier(2)
    def run(_):
        try:
            barrier.wait(timeout=10)
            try:
                return send(channel, body)
            except Conflict:
                return "spent"
        finally:
            second._authority.accounts.st.close_current()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, range(2)))
    assert results.count({"accepted": 1}) == 1 and results.count("spent") == 1
    assert call(channel, "read") == {"revision": 1, "links": [A]}


def test_concurrent_cross_storage_issue_only_one_generation(lab, second):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    first = DurableLinkLab(lab.mobile, enabled=True)
    barrier = Barrier(2)
    def run(service):
        try:
            barrier.wait(timeout=10)
            return service.channel(lab.raw, PHONE)
        finally:
            service._authority.accounts.st.close_current()
    with ThreadPoolExecutor(2) as pool:
        handles = list(pool.map(run, (first, second)))
    results = []
    for handle in handles:
        try:
            results.append(call(handle, "read"))
        except Unavailable:
            results.append("retired")
    assert results.count({"revision": 0, "links": []}) == 1 and results.count("retired") == 1


def test_expired_generation_replaced_and_old_handle_stays_denied(lab, second):
    old = second.channel(lab.raw, PHONE)
    lab.clock[0] += 900
    with pytest.raises(Unavailable):
        old[1]()
    fresh = second.channel(lab.raw, PHONE)
    assert call(fresh, "read") == {"revision": 0, "links": []}
    with pytest.raises(Unavailable):
        old[1]()
