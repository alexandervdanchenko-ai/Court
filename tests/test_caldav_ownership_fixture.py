"""Durable synthetic ownership/ETag fixture; no Calendar API, auth or real data."""
import hashlib
import sqlite3

import pytest

from courtmon.caldav_ownership_fixture import FixtureCalDavOwnershipLedger, LedgerError, Owned


def digest(s):
    return hashlib.sha256(s.encode("ascii")).hexdigest()


SCOPE=digest("synthetic scope one")
OTHER=digest("synthetic scope two")
UID="hearing-17-202701151030@courtmonitor"
RESOURCE="hearing-17-202701151030_courtmonitor.ics"
BODY=digest("synthetic body one")
NEXT=digest("synthetic body two")
OP=digest("synthetic create")
UPDATE=digest("synthetic update")
TAG='"synthetic-etag-one"'
TAG2='"synthetic-etag-two"'


@pytest.fixture
def pair(tmp_path):
    path=tmp_path/"fixture-only-caldav-ledger.db"
    a=sqlite3.connect(path)
    b=sqlite3.connect(path)
    try:
        yield path,a,b,FixtureCalDavOwnershipLedger(a,synthetic_fixture=True),FixtureCalDavOwnershipLedger(b,synthetic_fixture=True)
    finally:
        a.close()
        b.close()


def test_explicit_synthetic_scope_and_foreign_db_not_modified():
    con=sqlite3.connect(":memory:")
    try:
        with pytest.raises(LedgerError):
            FixtureCalDavOwnershipLedger(con)
        assert not con.execute("SELECT 1 FROM sqlite_master").fetchall()
        con.execute("CREATE TABLE sqliteXunrelated(note TEXT)")
        con.execute("INSERT INTO sqliteXunrelated VALUES('synthetic unrelated')")
        con.commit()
        before=list(con.iterdump())
        with pytest.raises(LedgerError):
            FixtureCalDavOwnershipLedger(con,synthetic_fixture=True)
        assert list(con.iterdump())==before
    finally:
        con.close()


def test_create_requires_positive_absence_and_exact_legacy_resource(pair):
    _,_,_,a,_=pair
    with pytest.raises(LedgerError):
        a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY)
    with pytest.raises(LedgerError):
        a.prepare_update(SCOPE,UID,RESOURCE,UPDATE,TAG,BODY,NEXT)
    for uid in ("manual-1@courtmonitor","hearing-17-kad-synthetic@courtmonitor",
                "hearing-17-202702301030@courtmonitor","hearing-17-202701152500@courtmonitor"):
        with pytest.raises(LedgerError):
            a.prepare_create(SCOPE,uid,uid.replace("@","_")+".ics",OP,BODY,positively_absent=True)
    for resource in ("../"+RESOURCE, RESOURCE+"?x=1", "other.ics"):
        with pytest.raises(LedgerError):
            a.prepare_create(SCOPE,UID,resource,OP,BODY,positively_absent=True)
    with pytest.raises(LedgerError):
        a.prepare_create("not-proven-scope",UID,RESOURCE,OP,BODY,positively_absent=True)
    assert a.owned(SCOPE,UID) is None and a.pending(SCOPE,UID) is None


def test_pending_create_survives_restart_and_requires_exact_ack(pair):
    path,_,_,a,b=pair
    a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    assert b.owned(SCOPE,UID) is None and b.pending(SCOPE,UID).op==OP
    restarted=sqlite3.connect(path)
    try:
        c=FixtureCalDavOwnershipLedger(restarted,synthetic_fixture=True)
        assert c.pending(SCOPE,UID).op==OP
        with pytest.raises(LedgerError):
            c.prepare_create(SCOPE,UID,RESOURCE,digest("retry"),BODY,positively_absent=True)
        for scope,op,tag,body in ((OTHER,OP,TAG,BODY),(SCOPE,UPDATE,TAG,BODY),
                                  (SCOPE,OP,'W/"weak"',BODY),(SCOPE,OP,TAG,NEXT),
                                  (SCOPE,OP,'"bad\r\ntag"',BODY)):
            with pytest.raises(LedgerError):
                c.acknowledge(scope,UID,RESOURCE,op,tag,body)
        assert c.pending(SCOPE,UID).op==OP and c.owned(SCOPE,UID) is None
        confirmed=b.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
        assert confirmed==Owned(SCOPE,UID,RESOURCE,TAG,BODY)
        assert c.owned(SCOPE,UID)==confirmed and c.pending(SCOPE,UID) is None
        with pytest.raises(LedgerError):
            c.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
        with pytest.raises(LedgerError):
            c.prepare_create(OTHER,UID,RESOURCE,OP,BODY,positively_absent=True)
    finally:
        restarted.close()


def test_update_cas_and_uncertain_ack_preserve_prior_ownership(pair):
    path,_,_,a,b=pair
    a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    old=b.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
    for tag,body in ((TAG2,BODY),(TAG,NEXT),('W/"weak"',BODY)):
        with pytest.raises(LedgerError):
            a.prepare_update(SCOPE,UID,RESOURCE,UPDATE,tag,body,NEXT)
    with pytest.raises(LedgerError):
        a.prepare_update(SCOPE,UID,RESOURCE,UPDATE,TAG,BODY,BODY)
    a.prepare_update(SCOPE,UID,RESOURCE,UPDATE,TAG,BODY,NEXT)
    assert b.owned(SCOPE,UID)==old and b.pending(SCOPE,UID).op==UPDATE
    with pytest.raises(LedgerError):
        b.prepare_update(SCOPE,UID,RESOURCE,digest("retry update"),TAG,BODY,NEXT)
    restarted=sqlite3.connect(path)
    try:
        c=FixtureCalDavOwnershipLedger(restarted,synthetic_fixture=True)
        assert c.pending(SCOPE,UID).op==UPDATE
        for tag,body in ((TAG,NEXT),(TAG2,BODY),('W/"weak"',NEXT)):
            with pytest.raises(LedgerError):
                c.acknowledge(SCOPE,UID,RESOURCE,UPDATE,tag,body)
        assert c.owned(SCOPE,UID)==old and c.pending(SCOPE,UID).op==UPDATE
        updated=c.acknowledge(SCOPE,UID,RESOURCE,UPDATE,TAG2,NEXT)
        assert a.owned(SCOPE,UID)==updated==Owned(SCOPE,UID,RESOURCE,TAG2,NEXT)
        assert a.pending(SCOPE,UID) is None
        with pytest.raises(LedgerError):
            b.prepare_update(SCOPE,UID,RESOURCE,digest("stale update"),TAG,BODY,digest("other"))
    finally:
        restarted.close()


def test_same_uid_two_scopes_remain_distinct_and_no_delete_api(pair):
    _,_,_,a,b=pair
    a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    b.prepare_create(OTHER,UID,RESOURCE,digest("other op"),NEXT,positively_absent=True)
    first=a.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
    second=b.acknowledge(OTHER,UID,RESOURCE,digest("other op"),TAG2,NEXT)
    assert b.owned(SCOPE,UID)==first and a.owned(OTHER,UID)==second
    assert a.owned(SCOPE,UID)!=b.owned(OTHER,UID)
    assert not hasattr(a,"delete") and not hasattr(a,"prepare_delete")
    # Existing date-only and deadline legacy grammar, no speculative new UID.
    for uid in ("hearing-17-20270115-date@courtmonitor","deadline-17@courtmonitor"):
        resource=uid.replace("@","_")+".ics"
        a.prepare_create(SCOPE,uid,resource,digest(uid),BODY,positively_absent=True)
        a.acknowledge(SCOPE,uid,resource,digest(uid),TAG,BODY)
        assert b.owned(SCOPE,uid).uid==uid


def test_schema_and_embedded_transaction_fail_closed(pair):
    _,con,_,a,b=pair
    con.execute("BEGIN")
    with pytest.raises(LedgerError):
        a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    assert con.in_transaction
    con.rollback()
    assert a.pending(SCOPE,UID) is None
    con.execute("CREATE TABLE unrelated(note TEXT)")
    con.commit()
    with pytest.raises(LedgerError):
        b.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    assert con.execute("SELECT COUNT(*) FROM fixture_caldav_ops").fetchone()[0]==0


def test_acknowledgement_rolls_back_both_ownership_and_receipt(pair):
    _,con,_,a,b=pair
    a.prepare_create(SCOPE,UID,RESOURCE,OP,BODY,positively_absent=True)
    # Force the second SQL statement to fail after the ownership INSERT.
    # No trigger/schema mutation and no remote action.
    def deny_receipt(action, arg1, arg2, database, source):
        if action==sqlite3.SQLITE_UPDATE and arg1=="fixture_caldav_ops":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    con.set_authorizer(deny_receipt)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            a.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
    finally:
        con.set_authorizer(None)
    assert b.owned(SCOPE,UID) is None and b.pending(SCOPE,UID).op==OP
    confirmed=b.acknowledge(SCOPE,UID,RESOURCE,OP,TAG,BODY)
    assert a.owned(SCOPE,UID)==confirmed and not a.pending(SCOPE,UID)
