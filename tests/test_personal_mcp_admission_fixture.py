"""Cross-connection synthetic protocol; no actual MCP/host/profile/file paths."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sqlite3
import threading

import pytest

from courtmon.personal_mcp_admission_fixture import (
    FixtureGate, GateError, InventoryEvidence, PeerEvidence, CleanupEvidence, initialize_fixture,
)

SCOPE="a"*64
GEN="b"*32
A=PeerEvidence(SCOPE,GEN,"1"*32,"court",100,123456)
B=PeerEvidence(SCOPE,GEN,"2"*32,"consultant",101,234567)
OP="e"*32


def op_proof(peer,op,complete=True,remaining=()):
    return CleanupEvidence(peer,op,None,complete,remaining)


def pause_proof(peer,pause,complete=True,remaining=()):
    return CleanupEvidence(peer,None,pause,complete,remaining)


def new():
    conn=sqlite3.connect(":memory:")
    initialize_fixture(conn,SCOPE,GEN)
    return conn,FixtureGate(conn,SCOPE,GEN)


def snapshot(conn):
    return tuple(tuple(conn.execute("SELECT * FROM "+table)) for table in
                 ("mcp_gate","mcp_peers","mcp_tickets","mcp_completed"))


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
                       lambda:g.acknowledge(A,pause,cleanup=pause_proof(A,pause)),
                       lambda:g.finish(A,OP,cleanup=False),
                       lambda:g.acknowledge(B,pause,cleanup=None)):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==initial
        assert not g.drained(pause,InventoryEvidence((A,B),True,pause))
        g.finish(A,OP,cleanup=op_proof(A,OP))
        g.acknowledge(A,pause,cleanup=pause_proof(A,pause))
        assert not g.drained(pause,InventoryEvidence((A,B),True,pause))
        g.acknowledge(B,pause,cleanup=pause_proof(B,pause))
        for inventory in (InventoryEvidence((A,B),False,pause),InventoryEvidence((A,B),1,pause),
                          InventoryEvidence((A,),True,pause),InventoryEvidence((A,B,A),True,pause),
                          InventoryEvidence((A,replace(B,birth=B.birth+1)),True,pause)):
            assert not g.drained(pause,inventory)
        assert g.drained(pause,InventoryEvidence((A,B),True,pause)) is True
        g.seal(pause,InventoryEvidence((A,B),True,pause))
        before=snapshot(conn)
        for action in (lambda:g.cancel(pause),lambda:g.pause(),lambda:g.admit(A,OP),
                       lambda:g.register(A),lambda:g.acknowledge(A,pause,cleanup=pause_proof(A,pause))):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==before
    finally:
        conn.close()


def test_empty_registry_is_not_evidence_of_absence():
    conn,g=new()
    try:
        p=g.pause()
        assert not g.drained(p,InventoryEvidence((),False,p))
        assert not g.drained(p,InventoryEvidence((A,),True,p))
        with pytest.raises(GateError):
            g.seal(p,InventoryEvidence((),None,p))
        # Only the injected trusted-adapter fixture asserts a complete empty inventory.
        assert g.drained(p,InventoryEvidence((),True,p))
    finally:conn.close()


def test_cancel_invalidates_old_ack_but_preserves_admitted_work():
    conn,g=new()
    try:
        g.register(A);g.register(B)
        g.admit(A,OP)
        p1=g.pause()
        g.acknowledge(B,p1,cleanup=pause_proof(B,p1))
        g.cancel(p1)
        assert conn.execute("SELECT COUNT(*) FROM mcp_tickets").fetchone()[0]==1
        g.finish(A,OP,cleanup=op_proof(A,OP))
        g.admit(B,"f"*32)
        p2=g.pause()
        assert p2.epoch==p1.epoch+1
        before=snapshot(conn)
        for action in (lambda:g.cancel(p1),
                       lambda:g.acknowledge(A,p1,cleanup=pause_proof(A,p1)),
                       lambda:g.seal(p1,InventoryEvidence((A,B),True,p1))):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==before
        assert not g.drained(p2,InventoryEvidence((A,B),True,p2))
        g.finish(B,"f"*32,cleanup=op_proof(B,"f"*32))
        g.acknowledge(A,p2,cleanup=pause_proof(A,p2))
        g.acknowledge(B,p2,cleanup=pause_proof(B,p2))
        assert g.drained(p2,InventoryEvidence((A,B),True,p2))
    finally:conn.close()


def test_wrong_profile_pid_reuse_generation_and_duplicate_ticket_are_not_authority():
    conn,g=new()
    try:
        g.register(A);g.admit(A,OP)
        before=snapshot(conn)
        for peer in (replace(A,scope="c"*64),replace(A,generation="d"*32),
                     replace(A,birth=A.birth+1),replace(A,pid=True),B):
            with pytest.raises(GateError):
                g.finish(peer,OP,cleanup=op_proof(peer,OP))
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
            g.drained(p,InventoryEvidence((A,),True,p))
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
                g.acknowledge(A,token,cleanup=pause_proof(A,token))
            g.finish(A,OP,cleanup=op_proof(A,OP))
        g.acknowledge(A,token,cleanup=pause_proof(A,token))
        assert g.drained(token,InventoryEvidence((A,),True,token))
    finally:conn.close()


def test_cleanup_evidence_exact_peer_operation_and_tombstone_replay():
    conn,g=new()
    try:
        g.register(A);g.register(B);g.admit(A,OP)
        before=snapshot(conn)
        old=op_proof(A,OP)
        for proof in (True,None,op_proof(B,OP),op_proof(A,"f"*32),
                      op_proof(replace(A,generation="c"*32),OP),
                      op_proof(A,OP,complete=1),op_proof(A,OP,remaining=("owned-fixture",)),
                      CleanupEvidence(A,OP,None,True,[])):
            with pytest.raises(GateError):g.finish(A,OP,cleanup=proof)
            assert snapshot(conn)==before
        g.finish(A,OP,cleanup=old)
        assert conn.execute("SELECT COUNT(*) FROM mcp_tickets").fetchone()[0]==0
        assert conn.execute("SELECT COUNT(*) FROM mcp_completed").fetchone()[0]==1
        completed=snapshot(conn)
        for action in (lambda:g.admit(A,OP),lambda:g.finish(A,OP,cleanup=old)):
            with pytest.raises(GateError):action()
            assert snapshot(conn)==completed
        p=g.pause();g.cancel(p)
        with pytest.raises(GateError):g.admit(A,OP)
    finally:conn.close()


def test_stale_pause_inventory_and_cleanup_cannot_ack_new_epoch():
    conn,g=new()
    try:
        g.register(A)
        p1=g.pause();old_pause=pause_proof(A,p1);old_inv=InventoryEvidence((A,),True,p1)
        g.acknowledge(A,p1,cleanup=old_pause)
        assert g.drained(p1,old_inv)
        g.cancel(p1);p2=g.pause()
        before=snapshot(conn)
        for proof in (old_pause,True,pause_proof(A,replace(p2,generation="c"*32)),
                      pause_proof(A,p2,remaining=("pending-fixture",)),
                      pause_proof(A,p2,complete=1)):
            with pytest.raises(GateError):g.acknowledge(A,p2,cleanup=proof)
            assert snapshot(conn)==before
        g.acknowledge(A,p2,cleanup=pause_proof(A,p2))
        assert not g.drained(p2,old_inv)
        assert not g.drained(p2,InventoryEvidence((A,),True,replace(p2,generation="c"*32)))
        with pytest.raises(GateError):g.admit(A,"f"*32)
        assert g.drained(p2,InventoryEvidence((A,),True,p2))
    finally:conn.close()


def test_old_generation_cleanup_cannot_release_new_same_operation():
    conn=sqlite3.connect(":memory:")
    other_gen="d"*32
    try:
        initialize_fixture(conn,SCOPE,other_gen)
        g=FixtureGate(conn,SCOPE,other_gen)
        new_peer=replace(A,generation=other_gen)
        g.register(new_peer);g.admit(new_peer,OP)
        before=snapshot(conn)
        with pytest.raises(GateError):g.finish(new_peer,OP,cleanup=op_proof(A,OP))
        assert snapshot(conn)==before
        g.finish(new_peer,OP,cleanup=op_proof(new_peer,OP))
    finally:conn.close()


def test_completed_and_active_overlap_is_corrupt_not_admission():
    conn,g=new()
    try:
        g.register(A);g.admit(A,OP)
        conn.execute("INSERT INTO mcp_completed VALUES(?,?)",(A.instance,OP));conn.commit()
        before=snapshot(conn)
        with pytest.raises(GateError):g.pause()
        with pytest.raises(GateError):g.finish(A,OP,cleanup=op_proof(A,OP))
        assert snapshot(conn)==before
    finally:conn.close()


def test_fixture_tombstone_capacity_refuses_without_gc_or_reopening(monkeypatch):
    from courtmon import personal_mcp_admission_fixture as F
    monkeypatch.setattr(F,"_MAX_OPERATIONS",2)
    conn,g=new()
    try:
        g.register(A);g.admit(A,OP);g.finish(A,OP,cleanup=op_proof(A,OP))
        second="f"*32;g.admit(A,second);g.finish(A,second,cleanup=op_proof(A,second))
        before=snapshot(conn)
        with pytest.raises(GateError):g.admit(A,"d"*32)
        assert snapshot(conn)==before
        p=g.pause();g.acknowledge(A,p,cleanup=pause_proof(A,p))
        assert g.drained(p,InventoryEvidence((A,),True,p))
        assert conn.execute("SELECT COUNT(*) FROM mcp_completed").fetchone()[0]==2
    finally:conn.close()
