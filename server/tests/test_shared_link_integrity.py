"""Corrupt only synthetic SQLite fixtures, never repair or disclose the damage."""
import sqlite3

import pytest

from admincenter import shared_link_sync as links
from admincenter.mobile_authority import Unavailable
from test_shared_link_sync import A, B, PHONE, authority, call, lab, pair, register

TABLE = "shared_link_changes"
INDEX = "CREATE UNIQUE INDEX shared_link_live ON shared_link_changes(owner,link_id) WHERE url IS NOT NULL"


def snapshot(db):
    return tuple(db.iterdump())


@pytest.mark.parametrize("damage", ["check", "pk", "fk", "partial", "nonunique", "missing", "extra"])
def test_untrusted_schema_untouched(authority, damage):
    auth, _ = authority
    db = auth.db
    ddl = links._SCHEMA
    if damage == "check":
        ddl = ddl.replace(" CHECK(revision>0)", "")
    if damage == "pk":
        ddl = ddl.replace("PRIMARY KEY(owner,revision)", "PRIMARY KEY(revision)")
    if damage == "fk":
        ddl = ddl.replace(" REFERENCES personal_accounts(id) ON DELETE CASCADE", "")
    db.execute(ddl)
    if damage != "missing":
        index = INDEX
        if damage == "partial":
            index = index.replace("IS NOT NULL", "IS NULL")
        if damage == "nonunique":
            index = index.replace("UNIQUE ", "")
        db.execute(index)
    if damage == "extra":
        db.execute("CREATE TRIGGER unsolicited AFTER INSERT ON shared_link_changes BEGIN SELECT 1; END")
    before = snapshot(db)
    with pytest.raises(Unavailable):
        links.SharedLinks(auth, enabled=True)
    assert snapshot(db) == before


def test_reopen_and_recheck_after_provisioning(lab):
    db = lab.accounts.db
    call(lab.pc, "add", 0, A)
    links.SharedLinks(lab.mobile, enabled=True)
    db.execute("DROP INDEX shared_link_live")
    before = snapshot(db)
    for action in (lambda: links.SharedLinks(lab.mobile, enabled=True),
                   lambda: lab.service.channel(lab.raw, PHONE),
                   lambda: call(lab.pc, "read"), lambda: call(lab.phone, "remove", 1, A)):
        with pytest.raises(Unavailable):
            action()
    assert snapshot(db) == before


@pytest.mark.parametrize("update", [
    "revision=3", "revision=1.5", "revision='bad'", "url=NULL",
    "url='https://invalid.example/PRIVATE'", "link_id=zeroblob(32)",
    "link_id='12345678901234567890123456789012'", "removed=1,url=NULL",
])
def test_bad_row_blocks_reads_writes_and_receipts(lab, update):
    db = lab.accounts.db
    call(lab.pc, "add", 0, A)
    db.execute("UPDATE shared_link_changes SET " + update)
    db.commit()
    before = snapshot(db)
    for args in (("read",), ("add", 0, A), ("add", 1, B), ("remove", 1, A)):
        with pytest.raises(Unavailable) as error:
            call(lab.phone, *args)
        assert "PRIVATE" not in str(error.value)
        assert not db.in_transaction and snapshot(db) == before


def test_broken_deleted_pair_is_not_empty_success(lab):
    call(lab.pc, "add", 0, A)
    call(lab.phone, "remove", 1, A)
    db = lab.accounts.db
    db.execute("UPDATE shared_link_changes SET link_id=zeroblob(32) WHERE revision=2")
    db.commit()
    with pytest.raises(Unavailable):
        call(lab.pc, "read")


def test_foreign_url_never_returned_or_acknowledged(lab):
    other = register(lab.accounts, "separate@example.invalid")
    token, _ = pair(lab.mobile, other, PHONE)
    channel = lab.service.channel(token, PHONE)
    call(channel, "add", 0, B)
    call(lab.phone, "add", 0, A)
    db = lab.accounts.db
    db.execute("UPDATE shared_link_changes SET url=? WHERE url=?", (B, A))
    db.commit()
    for args in (("read",), ("add", 0, A), ("add", 1, B)):
        with pytest.raises(Unavailable) as exc:
            call(lab.pc, *args)
        assert B not in str(exc.value)
    assert call(channel, "read") == {"revision": 1, "links": [B]}


def test_ignored_insert_cannot_acknowledge_or_leave_partial_delete(lab):
    db = lab.accounts.db
    call(lab.pc, "add", 0, A)
    db.execute("CREATE TEMP TRIGGER ignore_insert BEFORE INSERT ON shared_link_changes "
               "BEGIN SELECT RAISE(IGNORE); END")
    with pytest.raises(Unavailable):
        call(lab.phone, "remove", 1, A)
    db.execute("DROP TRIGGER ignore_insert")
    assert call(lab.pc, "read") == {"revision": 1, "links": [A]}


@pytest.mark.parametrize("stage", ["read", "write", "commit"])
def test_sqlite_denial_no_success_response(lab, stage):
    from shared_link_http_lab import LinkHTTP
    from test_shared_link_http import Peer

    http = LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    peer = Peer(http, lab.raw, PHONE)
    call(lab.pc, "add", 0, A)
    db = lab.accounts.db
    before = snapshot(db)
    denied = []

    def authorize(action, name, column, schema, source):
        if ((stage == "read" and action == sqlite3.SQLITE_READ and name == TABLE and column == "url")
                or (stage == "write" and action == sqlite3.SQLITE_INSERT and name == TABLE)
                or (stage == "commit" and action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT")):
            denied.append(stage)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)
    try:
        args = ("read",) if stage == "read" else ("remove", 1, A)
        peer.call(*args, status=503)
    finally:
        db.set_authorizer(None)
    assert denied and not db.in_transaction and before == snapshot(db)
    assert call(lab.pc, "read") == {"revision": 1, "links": [A]}


def test_exact_plaintext_budget(lab, monkeypatch):
    from admincenter.keys import canonical

    call(lab.pc, "add", 0, A)
    expected = {"revision": 1, "links": [A]}
    size = len(canonical({"reply_to": "0"*64, "result": expected}))
    monkeypatch.setattr(links, "MAX_REPLY_BYTES", size)
    assert call(lab.phone, "read") == expected
    monkeypatch.setattr(links, "MAX_REPLY_BYTES", size - 1)
    with pytest.raises(links.ResponseTooLarge):
        call(lab.phone, "read")


def test_full_size_transport_refuses_without_truncating(lab):
    from shared_link_http_lab import LinkHTTP
    from test_shared_link_http import Peer

    db = lab.accounts.db
    owner = lab.mobile.authorize(lab.raw, PHONE).account_id
    peer = Peer(LinkHTTP(lab.service, lab.accounts.now, enabled=True), lab.raw, PHONE)

    def row(n):
        url = ("https://www.mos-gorsud.ru/rs/" + "a"*80 + "/services/cases/" + "b"*80
               + f"/details/11111111-2222-3333-4444-{n:012x}")
        return owner, n, links._link(owner, url), 0, url

    # Bulk seed through the fixture, avoiding thousands of independent writes.
    n = links.MAX_REPLY_BYTES // (len(row(1)[-1]) + 3) + 1
    db.executemany("INSERT INTO shared_link_changes VALUES(?,?,?,?,?)", map(row, range(1, n+1)))
    db.commit()
    before = db.total_changes
    peer.call("read", status=503)
    assert db.total_changes == before and not db.in_transaction
    assert call(lab.pc, "add", n, B) == {"accepted": n + 1}
    assert db.execute("SELECT COUNT(*) FROM shared_link_changes WHERE url IS NOT NULL").fetchone()[0] == n+1


def test_temp_shadow_and_checks_disabled(lab):
    db = lab.accounts.db
    db.execute("CREATE TEMP TABLE shared_link_changes AS SELECT * FROM main.shared_link_changes")
    with pytest.raises(Unavailable):
        call(lab.pc, "add", 0, A)
    db.execute("DROP TABLE temp.shared_link_changes")
    db.execute("PRAGMA ignore_check_constraints=ON")
    with pytest.raises(Unavailable):
        call(lab.phone, "read")
    db.execute("PRAGMA ignore_check_constraints=OFF")
    assert call(lab.pc, "read") == {"revision": 0, "links": []}


def test_original_schema_reopens_without_rewriting_rows(lab):
    db = lab.accounts.db
    call(lab.pc, "add", 0, A)
    call(lab.phone, "remove", 1, A)
    call(lab.pc, "add", 2, A)
    before = snapshot(db)
    reopened = links.SharedLinks(lab.mobile, enabled=True)
    assert call(reopened.channel(lab.raw, PHONE), "read") == {"revision": 3, "links": [A]}
    assert snapshot(db) == before


def test_preexisting_orphan_is_not_repaired(authority):
    mobile, _ = authority
    db = mobile.db
    db.execute(links._SCHEMA)
    db.execute(INDEX)
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("INSERT INTO shared_link_changes VALUES(123,1,?,0,?)", (links._link(123, A), A))
    db.commit()
    db.execute("PRAGMA foreign_keys=ON")
    before = snapshot(db)
    with pytest.raises(Unavailable):
        links.SharedLinks(mobile, enabled=True)
    assert snapshot(db) == before


def test_response_overflow_rolls_back_change(lab, monkeypatch):
    call(lab.pc, "add", 0, A)
    with monkeypatch.context() as patch:
        patch.setattr(links, "MAX_REPLY_BYTES", 1)
        with pytest.raises(links.ResponseTooLarge):
            call(lab.phone, "remove", 1, A)
    assert call(lab.pc, "read") == {"revision": 1, "links": [A]}
