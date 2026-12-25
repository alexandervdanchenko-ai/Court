"""Cross-connection synthetic protocol; no actual MCP/host/profile/file paths."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import threading

import pytest

from courtmon.personal_mcp_admission_fixture import (
    FixtureGate, GateError, InventoryEvidence, PeerEvidence, initialize_fixture,
)

SCOPE="a"*64
GEN="b"*32
A=PeerEvidence(SCOPE,GEN,"1"*32,"court",100,123456)
B=PeerEvidence(SCOPE,GEN,"2"*32,"consultant",101,234567)
OP="e"*32


def new():
    conn=sqlite3.connect(":memory:")
    initialize_fixture(conn,SCOPE,GEN)
    return conn,FixtureGate(conn,SCOPE,GEN)


def snapshot(conn):
    return tuple(tuple(conn.execute("SELECT * FROM "+table)) for table in
                 ("mcp_gate","mcp_peers","mcp_tickets"))


def test_fresh_only_exact_scope_and_missing_registry_fail_closed():
    conn=sqlite3.connect(":memory:")
    with pytest.raises(GateError):
        FixtureGate(conn,SCOPE,GEN)
    initialize_fixture(conn,SCOPE,GEN)
    before=snapshot(conn)
    for scope,generation in (("c"*64,GEN),(SCOPE,"d"*32)):
        with pytest.raises(GateError):
            FixtureGate(conn,scope,generation)
    with pytest.raises(GateError):
        initialize_fixture(conn,SCOPE,GEN)
    assert snapshot(conn)==before
    conn.close()


def test_pause_excludes_new_registration_and_operations_then_exact_complete_ack():
    conn,g=new()
    try:
        g.register(A);g.register(B);g.admit(A,OP)
        pause=g.pause()
        initial=snapshot(conn)
        for action in (lambda:g.register(replace(A,instance="3"*32,pid=102)),
                       lambda:g.admit(B,"d"*32),
                       lambda:g.acknowledge(A,pause,cleanup_complete=True),
                       lambda:g.finish(A,OP,cleanup_complete=False),
                       lambda:g.acknowledge(B,pause,cleanup_complete=None)):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==initial
        assert not g.drained(pause,InventoryEvidence((A,B),True))
        g.finish(A,OP,cleanup_complete=True)
        g.acknowledge(A,pause,cleanup_complete=True)
        assert not g.drained(pause,InventoryEvidence((A,B),True))
        g.acknowledge(B,pause,cleanup_complete=True)
        for inventory in (InventoryEvidence((A,B),False),InventoryEvidence((A,B),1),
                          InventoryEvidence((A,),True),InventoryEvidence((A,B,A),True),
                          InventoryEvidence((A,replace(B,birth=B.birth+1)),True)):
            assert not g.drained(pause,inventory)
        assert g.drained(pause,InventoryEvidence((A,B),True)) is True
        g.seal(pause,InventoryEvidence((A,B),True))
        before=snapshot(conn)
        for action in (lambda:g.cancel(pause),lambda:g.pause(),lambda:g.admit(A,OP),
                       lambda:g.register(A),lambda:g.acknowledge(A,pause,cleanup_complete=True)):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==before
    finally:
        conn.close()


def test_empty_registry_is_not_evidence_of_absence():
    conn,g=new()
    try:
        p=g.pause()
        assert not g.drained(p,InventoryEvidence((),False))
        assert not g.drained(p,InventoryEvidence((A,),True))
        with pytest.raises(GateError):
            g.seal(p,InventoryEvidence((),None))
        # Only the injected trusted-adapter fixture asserts a complete empty inventory.
        assert g.drained(p,InventoryEvidence((),True))
    finally:conn.close()


def test_cancel_invalidates_old_ack_but_preserves_admitted_work():
    conn,g=new()
    try:
        g.register(A);g.register(B)
        g.admit(A,OP)
        p1=g.pause()
        g.acknowledge(B,p1,cleanup_complete=True)
        g.cancel(p1)
        assert conn.execute("SELECT COUNT(*) FROM mcp_tickets").fetchone()[0]==1
        g.finish(A,OP,cleanup_complete=True)
        g.admit(B,"f"*32)
        p2=g.pause()
        assert p2.epoch==p1.epoch+1
        before=snapshot(conn)
        for action in (lambda:g.cancel(p1),
                       lambda:g.acknowledge(A,p1,cleanup_complete=True),
                       lambda:g.seal(p1,InventoryEvidence((A,B),True))):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==before
        assert not g.drained(p2,InventoryEvidence((A,B),True))
        g.finish(B,"f"*32,cleanup_complete=True)
        g.acknowledge(A,p2,cleanup_complete=True)
        g.acknowledge(B,p2,cleanup_complete=True)
        assert g.drained(p2,InventoryEvidence((A,B),True))
    finally:conn.close()


def test_wrong_profile_pid_reuse_generation_and_duplicate_ticket_are_not_authority():
    conn,g=new()
    try:
        g.register(A);g.admit(A,OP)
        before=snapshot(conn)
        for peer in (replace(A,scope="c"*64),replace(A,generation="d"*32),
                     replace(A,birth=A.birth+1),replace(A,pid=True),B):
            with pytest.raises(GateError):
                g.finish(peer,OP,cleanup_complete=True)
            assert snapshot(conn)==before
        with pytest.raises(GateError):
            g.register(replace(A,instance="3"*32,birth=A.birth+1))
        with pytest.raises(GateError):
            g.admit(A,OP)
        assert snapshot(conn)==before
    finally:conn.close()


def test_existing_wrong_schema_and_corrupt_state_not_migrated():
    conn=sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE mcp_gate(id INTEGER)")
    with pytest.raises(GateError):
        initialize_fixture(conn,SCOPE,GEN)
    assert conn.execute("SELECT sql FROM sqlite_master WHERE name='mcp_gate'").fetchone()[0]=="CREATE TABLE mcp_gate(id INTEGER)"
    conn.close()
    conn,g=new()
    try:
        g.register(A);g.admit(A,OP);p=g.pause()
        conn.execute("UPDATE mcp_peers SET ack=? WHERE instance=?",(p.epoch,A.instance))
        conn.commit();before=snapshot(conn)
        with pytest.raises(GateError):
            g.drained(p,InventoryEvidence((A,),True))
        with pytest.raises(GateError):
            g.cancel(p)
        assert snapshot(conn)==before
    finally:conn.close()


def test_two_connections_admit_vs_pause_transaction_order(tmp_path):
    path=tmp_path/"synthetic-mcp-admission.sqlite"
    conn=sqlite3.connect(path)
    initialize_fixture(conn,SCOPE,GEN)
    g=FixtureGate(conn,SCOPE,GEN);g.register(A);conn.close()
    barrier=threading.Barrier(2)
    def admit():
        c=sqlite3.connect(path,timeout=3)
        try:
            peer=FixtureGate(c,SCOPE,GEN)
            barrier.wait(timeout=3)
            try:
                peer.admit(A,OP)
                return True
            except GateError:
                return False
        finally:c.close()
    def pause():
        c=sqlite3.connect(path,timeout=3)
        try:
            owner=FixtureGate(c,SCOPE,GEN)
            barrier.wait(timeout=3)
            return owner.pause()
        finally:c.close()
    with ThreadPoolExecutor(2) as ex:
        a,p=ex.submit(admit),ex.submit(pause)
        accepted,token=a.result(timeout=6),p.result(timeout=6)
    conn=sqlite3.connect(path)
    try:
        g=FixtureGate(conn,SCOPE,GEN)
        assert conn.execute("SELECT COUNT(*) FROM mcp_tickets").fetchone()[0]==int(accepted)
        if accepted:
            with pytest.raises(GateError):
                g.acknowledge(A,token,cleanup_complete=True)
            g.finish(A,OP,cleanup_complete=True)
        g.acknowledge(A,token,cleanup_complete=True)
        assert g.drained(token,InventoryEvidence((A,),True))
    finally:conn.close()
