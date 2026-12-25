"""Offline cross-device pagination, including large and interrupted reads."""
import sqlite3

import pytest

from admincenter.keys import canonical
from admincenter.shared_link_sync import Conflict, Unavailable, _link
from courtmon.shared_link_view import complete_view
from shared_link_http_lab import LinkHTTP
import shared_link_page_lab as pages
from test_shared_link_http import Peer
from test_shared_link_sync import A, B, PHONE, PC_A, authority, lab, pair, register

OP = "page/1"


@pytest.fixture
def clients(lab):
    http = LinkHTTP(pages.PagedLinks(lab.mobile, enabled=True), lab.accounts.now, enabled=True)
    return Peer(http, lab.token, PC_A), Peer(http, lab.raw, PHONE)


@pytest.fixture
def split(clients, monkeypatch):
    pc, phone = clients
    monkeypatch.setattr(pages, "PAGE_ITEMS", 1)
    pc.call("add", 0, A)
    pc.call("add", 1, B)
    return pc, phone


def test_gate_and_empty_legacy(lab, clients):
    with pytest.raises(Unavailable):
        pages.PagedLinks(lab.mobile)
    pc, phone = clients
    old = Peer(LinkHTTP(lab.service, lab.accounts.now, enabled=True), lab.raw, PHONE)
    old.call(OP, None, status=400)
    assert pc.call("read") == old.call("read") == {"links": [], "revision": 0}
    # The legacy channel just superseded this same phone session.
    with pytest.raises(Unavailable):
        phone.body(OP, None)
    phone = Peer(phone.http, lab.raw, PHONE)
    assert pages.read_complete(lambda c: phone.call(OP, c), "test").view.links == ()
    phone.call(OP, None, {"owner": 1}, status=400)


def test_cursor_tamper_other_session_owner_and_replay(lab, split):
    pc, phone = split
    first = phone.call(OP, None)
    cursor = first["next"]
    assert first["complete"] is False and first["links"] == [A]
    assert len(cursor) == 64 and lab.raw not in cursor
    pc.call(OP, cursor, status=409)
    web = register(lab.accounts, "separate@example.invalid")
    token, _ = pair(lab.mobile, web, PHONE)
    foreign = Peer(pc.http, token, PHONE)
    foreign.call(OP, cursor, status=409)
    assert foreign.call(OP, None)["links"] == []
    phone.call(OP, ("0" if cursor[0] != "0" else "1") + cursor[1:], status=409)
    body = phone.body(OP, cursor)
    response = phone.post(body)
    last = phone.verify(body, response)
    assert last["complete"] and last["next"] is None and last["links"] == [B]
    assert last["snapshot"] == first["snapshot"] and last["offset"] == 1
    assert phone.post(body).status_code == 409
    phone.call(OP, cursor, status=409)


def test_reprovisioning_invalidates_same_credential(lab, split):
    _, phone = split
    cursor = phone.call(OP, None)["next"]
    fresh = Peer(phone.http, lab.raw, PHONE)
    fresh.call(OP, cursor, status=409)


@pytest.mark.parametrize("advance", [-1, pages.TTL])
def test_cursor_clock_boundary(lab, split, advance):
    _, phone = split
    cursor = phone.call(OP, None)["next"]
    lab.clock[0] += advance
    phone.call(OP, cursor, status=409)
    lab.clock[0] -= advance
    phone.call(OP, cursor, status=409)


def test_revocation_between_pages(lab, split):
    _, phone = split
    cursor = phone.call(OP, None)["next"]
    lab.mobile.revoke_phone(lab.web, consent=True)
    phone.call(OP, cursor, status=403)


def test_restart_even_if_same_membership(split):
    pc, phone = split
    cursor = phone.call(OP, None)["next"]
    pc.call("remove", 2, A)
    pc.call("add", 3, A)
    phone.call(OP, cursor, status=409)
    observed = []

    def fetch(c):
        page = phone.call(OP, c)
        observed.extend(page["links"])
        return page

    delta = pages.read_complete(fetch, "test")
    assert observed == [B, A]  # transport order is live add revision
    assert delta.view == complete_view("test", 4, [A, B], complete=True)


def test_same_revision_rewrite_or_corruption(lab, split):
    _, phone = split
    db = lab.accounts.db
    owner = lab.mobile.authorize(lab.raw, PHONE).account_id
    cursor = phone.call(OP, None)["next"]
    url = B + "4"
    db.execute("UPDATE shared_link_changes SET url=?,link_id=? WHERE revision=1",
               (url, _link(owner, url)))
    db.commit()
    phone.call(OP, cursor, status=409)
    cursor = phone.call(OP, None)["next"]
    db.execute("UPDATE shared_link_changes SET link_id=zeroblob(32) WHERE revision=1")
    db.commit()
    phone.call(OP, cursor, status=403)


def test_disconnect_restart_and_atomic_cache(split):
    _, phone = split
    prior = complete_view("test", 1, [A], complete=True)
    cache = prior

    def lost(c):
        page = phone.call(OP, c)
        if c:
            raise ConnectionError("response lost")
        return page

    with pytest.raises(ConnectionError):
        cache = pages.read_complete(lost, "test", prior).view
    assert cache is prior
    assert pages.read_complete(lambda c: phone.call(OP, c), "test", prior).added == (B,)


@pytest.mark.parametrize("failure", ["offset", "duplicate", "snapshot", "total", "revision", "partial"])
def test_no_mixed_or_duplicate_cache(split, failure):
    _, phone = split
    prior = complete_view("test", 1, [A], complete=True)

    def fetch(c):
        page = phone.call(OP, c)
        if c:
            if failure == "duplicate":
                page["links"] = [A]
            elif failure == "partial":
                page["complete"] = False
            elif failure == "snapshot":
                page["snapshot"] = "0"*32
            else:
                page[failure] += 1
        return page

    with pytest.raises(Conflict):
        pages.read_complete(fetch, "test", prior)
    assert prior.links == (A,)


def test_rollback_consumes_continuation(lab, split):
    _, phone = split
    db = lab.accounts.db
    cursor = phone.call(OP, None)["next"]
    before = db.total_changes
    db.set_authorizer(lambda action, name, *_: sqlite3.SQLITE_DENY
                      if action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT"
                      else sqlite3.SQLITE_OK)
    try:
        phone.call(OP, cursor, status=503)
    finally:
        db.set_authorizer(None)
    assert not db.in_transaction and db.total_changes == before
    phone.call(OP, cursor, status=409)
    assert pages.read_complete(lambda c: phone.call(OP, c), "test").view.revision == 2


def test_byte_budget_stops_before_large_next_link(clients, monkeypatch):
    pc, phone = clients
    pc.call("add", 0, A)
    pc.call("add", 1, B)
    monkeypatch.setattr(pages, "PAGE_BYTES", 400)
    first = phone.call(OP, None)
    assert first["links"] == [A] and first["next"]
    assert phone.call(OP, first["next"])["links"] == [B]
    monkeypatch.setattr(pages, "PAGE_BYTES", 128)
    phone.call(OP, None, status=503)


def test_16579_links_no_duplicate_or_persistent_cursor(lab, clients):
    _, phone = clients
    owner = lab.mobile.authorize(lab.raw, PHONE).account_id
    db = lab.accounts.db

    def url(i):
        return ("https://www.mos-gorsud.ru/rs/" + "a"*80 + "/services/cases/" + "b"*80
                + f"/details/11111111-2222-3333-4444-{i:012x}")

    n = 16579
    db.executemany("INSERT INTO shared_link_changes VALUES(?,?,?,?,?)",
                   ((owner, i, _link(owner, url(i)), 0, url(i)) for i in range(1, n+1)))
    db.commit()
    before = db.total_changes, db.execute("PRAGMA page_count").fetchone()[0]
    phone.call("read", status=503)
    sizes = []

    def fetch(c):
        page = phone.call(OP, c)
        assert page["total"] == page["revision"] == n
        assert len(page["links"]) <= pages.PAGE_ITEMS
        size = len(canonical({"reply_to": "0"*64, "result": page}))
        assert size <= pages.PAGE_BYTES
        sizes.append(size)
        return page

    view = pages.read_complete(fetch, "test").view
    assert len(sizes) > 1 and len(view.links) == n
    assert all(v == url(i) for i, v in enumerate(view.links, 1))
    assert before == (db.total_changes, db.execute("PRAGMA page_count").fetchone()[0])


def test_changed_membership_keeps_prior_cache(split):
    pc, phone = split
    prior = pages.read_complete(lambda c: phone.call(OP, c), "test").view
    cache = prior

    def fetch(c):
        if c is None:
            result = phone.call(OP, None)
            pc.call("remove", 2, B)
            return result
        response = phone.post(phone.body(OP, c))
        assert response.status_code == 409
        raise Conflict("Restart read")

    with pytest.raises(Conflict):
        cache = pages.read_complete(fetch, "test", prior).view
    assert cache is prior and cache.links == (A, B)
    assert pages.read_complete(lambda c: phone.call(OP, c), "test", prior).removed == (B,)


def test_one_slot_per_channel_and_parallel_consumption(split, lab):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from test_shared_link_sync import call

    # Exercise the inner channel directly, independently of HTTP nonce replay.
    channel = pages.PagedLinks(lab.mobile, enabled=True).channel(lab.raw, PHONE)
    stale = call(channel, OP, None)["next"]
    cursor = call(channel, OP, None)["next"]
    with pytest.raises(Conflict):
        call(channel, OP, stale)
    barrier = Barrier(2)

    def advance(_):
        try:
            barrier.wait(timeout=5)
            return call(channel, OP, cursor)["complete"]
        except Conflict:
            return False
        finally:
            lab.accounts.st.close_current()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(advance, range(2))) == [False, True]
