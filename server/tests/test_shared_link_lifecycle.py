"""Retained handles and deterministic interleavings. Only synthetic sessions."""
import pytest

from admincenter.mobile_authority import Unavailable
from admincenter.shared_link_sync import SharedLinks
from test_shared_link_sync import A, PHONE, PC_A, authority, call, lab, pair


@pytest.mark.parametrize("role", ["pc", "phone"])
def test_same_session_reissued_rejects_retained_handle(lab, role):
    old = getattr(lab, role)
    token, device = (lab.raw, PHONE) if role == "phone" else (lab.token, PC_A)
    fresh = SharedLinks(lab.mobile, enabled=True).channel(token, device)
    with pytest.raises(Unavailable):
        call(old, "add", 0, A)
    assert call(fresh, "read") == {"revision": 0, "links": []}


def test_new_pair_denies_prior_session(lab):
    new, _ = pair(lab.mobile, lab.web, PHONE)
    with pytest.raises(Unavailable):
        call(lab.phone, "read")
    assert call(lab.service.channel(new, PHONE), "read")["revision"] == 0


def test_old_nonce_cursor_and_challenge_cannot_displace_new(lab, monkeypatch):
    from shared_link_http_lab import LinkHTTP
    import shared_link_page_lab as pages
    from test_shared_link_http import Peer
    from test_shared_link_sync import B

    monkeypatch.setattr(pages, "PAGE_ITEMS", 1)
    http = LinkHTTP(pages.PagedLinks(lab.mobile, enabled=True), lab.accounts.now, enabled=True)
    old = Peer(http, lab.raw, PHONE)
    call(lab.pc, "add", 0, A)
    call(lab.pc, "add", 1, B)
    cursor = old.call("page/1", None)["next"]
    stale = old.body("page/1", cursor)
    fresh = Peer(http, lab.raw, PHONE)
    active = fresh.body("read")
    with pytest.raises(Unavailable):
        old.body("read")
    assert old.post(stale).status_code == 403
    assert fresh.post(active).status_code == 200
    assert fresh.post(active).status_code == 409
    fresh.call("page/1", cursor, status=409)


def test_failed_foreign_issue_does_not_evict_or_cross_roles(lab):
    with pytest.raises(Unavailable):
        lab.service.channel(lab.raw, PC_A)
    assert call(lab.phone, "add", 0, A) == {"accepted": 1}
    fresh = lab.service.channel(lab.token, PC_A)
    assert call(lab.phone, "read") == call(fresh, "read")


def test_logout_invalidates_retained_channel(lab):
    lab.mobile.logout_phone(lab.raw, PHONE)
    with pytest.raises(Unavailable):
        call(lab.phone, "read")
    assert call(lab.pc, "read")["revision"] == 0


def test_concurrent_issue_one_winner(lab):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    gate = Barrier(2)

    def issue(_):
        try:
            gate.wait(timeout=5)
            return lab.service.channel(lab.raw, PHONE)
        finally:
            lab.accounts.st.close_current()

    with ThreadPoolExecutor(2) as pool:
        handles = list(pool.map(issue, range(2)))
    successes = []
    for handle in handles:
        try:
            successes.append(call(handle, "read"))
        except Unavailable:
            pass
    assert successes == [{"revision": 0, "links": []}]


@pytest.mark.parametrize("stage", ["before_begin", "after_commit", "logout_after_commit"])
def test_replacement_during_http_exchange(lab, monkeypatch, stage):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event, get_ident
    from shared_link_http_lab import LinkHTTP
    from test_shared_link_http import Peer

    http = LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    old = Peer(http, lab.raw, PHONE)
    body = old.body("add", 0, A)
    paused, resume = Event(), Event()
    main = get_ident()
    transaction = lab.mobile._transaction

    def stop():
        paused.set()
        assert resume.wait(10)

    @contextmanager
    def instrumented():
        if get_ident() != main and stage == "before_begin":
            stop()
        with transaction() as db:
            yield db
        if get_ident() != main and stage != "before_begin":
            stop()

    def send():
        try:
            return old.post(body).status_code
        finally:
            lab.accounts.st.close_current()

    monkeypatch.setattr(lab.mobile, "_transaction", instrumented)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(send)
        try:
            assert paused.wait(5)
            if stage == "logout_after_commit":
                lab.mobile.logout_phone(lab.raw, PHONE)
            else:
                fresh = Peer(http, lab.raw, PHONE)
        finally:
            resume.set()
        assert future.result(timeout=5) == 403
    if stage == "logout_after_commit":
        assert call(lab.pc, "read") == {"revision": 1, "links": [A]}
        return
    assert fresh.call("read")["revision"] == int(stage == "after_commit")
    assert fresh.call("add", 0, A) == {"accepted": 1}
    assert fresh.call("read") == {"revision": 1, "links": [A]}


def test_expired_nonce_during_signing_rolls_back(lab, monkeypatch):
    from shared_link_http_lab import LinkHTTP
    from test_shared_link_http import Peer

    http = LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    peer = Peer(http, lab.raw, PHONE)
    signer = http._sign

    class Slow:
        def sign(self, data):
            lab.clock[0] += 60
            return signer.sign(data)

    monkeypatch.setattr(http, "_sign", Slow())
    peer.call("add", 0, A, status=409)
    assert call(lab.pc, "read")["revision"] == 0


def test_expired_channel_cleanup_and_new_issue(lab, monkeypatch):
    from admincenter import shared_link_sync as service
    import shared_link_http_lab as transport
    from test_shared_link_http import Peer

    now = [1000]
    monkeypatch.setattr(service, "monotonic", lambda: now[0])
    monkeypatch.setattr(transport, "monotonic", lambda: now[0])
    http = transport.LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    phone = Peer(http, lab.raw, PHONE)
    retained = http._channels[phone.scope][1]
    phone.call("read")
    pending = phone.body("read")
    now[0] += service._CHANNEL_SECONDS
    assert phone.post(pending).status_code == 403
    assert not http._channels and not http._pending and not http._rates
    with pytest.raises(Unavailable):
        retained("ignored")
    assert Peer(http, lab.raw, PHONE).call("read")["revision"] == 0
