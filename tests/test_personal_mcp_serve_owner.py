"""Actual MCP serve/main entry with synthetic peer registry and owned DB only."""
from contextlib import contextmanager
import io
import json
import sqlite3
import threading
from types import SimpleNamespace
import pytest

from courtmon import mcp_server as M
from courtmon.personal_mcp_admission_fixture import (
    FixtureGate,GateError,InventoryEvidence,PeerEvidence,CleanupEvidence,Pause,initialize_fixture,
)
from courtmon.personal_mcp_peer_runtime import McpPeerRuntime

SCOPE="a"*64
GEN="b"*32
NAMES={"court":"court-monitor","consultant":"consultant","flash":"consultant-flash"}


def req(mid,tool="fixture"):
    return {"jsonrpc":"2.0","id":mid,"method":"tools/call","params":{"name":tool,"arguments":{}}}


def lines(*msgs):
    return io.BytesIO(b"".join((json.dumps(x)+"\n").encode() for x in msgs))


def server(role,fn):
    return M.Server(NAMES[role],"fixture","fixture",[("fixture","fixture",{},fn,True)])


class OwnedDb:
    def __init__(self,closed,fail=False):
        self.owner=threading.get_ident()
        self.raw=sqlite3.connect(":memory:")
        self.conn=self
        self.closed=closed
        self.fail=fail
    def execute(self,*a):
        assert threading.get_ident()==self.owner
        return self.raw.execute(*a)
    def close(self):
        assert threading.get_ident()==self.owner
        self.raw.close()
        self.closed.append(self.owner)
        if self.fail:raise OSError("fixture uncertain cleanup")


@pytest.fixture
def env(tmp_path,monkeypatch):
    path=tmp_path/"registry.sqlite"
    conn=sqlite3.connect(path)
    initialize_fixture(conn,SCOPE,GEN);conn.close()
    @contextmanager
    def scope():
        c=sqlite3.connect(path)
        try:yield FixtureGate(c,SCOPE,GEN)
        finally:c.close()
    def peer(role):
        i=list(NAMES).index(role)+1
        return PeerEvidence(SCOPE,GEN,str(i)*32,role,100+i,1000+i)
    def exact_cleanup(peer,token):
        if type(token) is Pause:return CleanupEvidence(peer,None,token,True,())
        return CleanupEvidence(peer,token.operation,None,True,())
    def runtime(role="court",proof=exact_cleanup):
        return McpPeerRuntime(peer(role),scope,proof)
    def count():
        with scope() as g:return g.conn.execute("SELECT COUNT(*) FROM mcp_tickets").fetchone()[0]
    monkeypatch.setattr(M,"_log",lambda *a:None)
    return SimpleNamespace(scope=scope,runtime=runtime,peer=peer,count=count,cleanup=exact_cleanup)


@pytest.mark.parametrize("role",list(NAMES))
def test_entry_registration_and_owner_db_scope(env,role):
    calls=[];closed=[];output=io.BytesIO()
    def handle(db,args):
        assert env.count()==1
        assert db.execute("SELECT 1").fetchone()==(1,)
        calls.append(threading.get_ident())
        return {"ok":True}
    runtime=env.runtime(role)
    M.serve(lines(req(1)),output,lambda:OwnedDb(closed),parallel=True,
            srv=server(role,handle),admission=runtime,close_owned_db=True)
    assert len(calls)==len(closed)==1 and calls==closed
    assert env.count()==0 and json.loads(output.getvalue())["result"]["isError"] is False
    with env.scope() as g:
        p=g.pause()
        assert runtime.acknowledge(p) is True
        assert g.drained(p,InventoryEvidence((env.peer(role),),True,p)) is True


def test_before_enqueue_pause_refuses_second_and_first_remains_owned(env):
    entered=threading.Event();release=threading.Event();calls=[];closed=[]
    runtime=env.runtime();state={}
    def handle(db,args):
        calls.append(1);entered.set()
        assert release.wait(5)
        return {"result":"first"}
    class Input:
        i=0
        def readline(self):
            self.i+=1
            if self.i==1:return (json.dumps(req(1))+"\n").encode()
            if self.i==2:
                assert entered.wait(5)
                with env.scope() as g:
                    p=g.pause();state["pause"]=p
                    assert env.count()==1 and runtime.acknowledge(p) is False
                    assert not g.drained(p,InventoryEvidence((env.peer("court"),),True,p))
                return (json.dumps(req(2))+"\n").encode()
            release.set()
            return b""
    output=io.BytesIO()
    M.serve(Input(),output,lambda:OwnedDb(closed),parallel=True,
            srv=server("court",handle),admission=runtime,close_owned_db=True)
    assert calls==[1] and len(closed)==1 and env.count()==0
    replies={r["id"]:r for r in map(json.loads,output.getvalue().splitlines())}
    assert replies[2]["error"]["code"]==-32001 and replies[1]["result"]["isError"] is False
    assert runtime.acknowledge(state["pause"]) is True


def test_batch_tickets_held_through_response_flush(env):
    closed=[];calls=[];runtime=env.runtime()
    def handle(db,args):
        calls.append(env.count());return {"ok":True}
    class Output(io.BytesIO):
        def flush(self):
            assert env.count()==2 and len(closed)==2
            return super().flush()
    output=Output()
    M.serve(lines([req(1),req(2)]),output,lambda:OwnedDb(closed),parallel=True,
            srv=server("court",handle),admission=runtime,close_owned_db=True)
    assert calls==[1,2] and env.count()==0
    assert [r["id"] for r in json.loads(output.getvalue())]==[1,2]


def test_batch_after_pause_rejects_later_member(env):
    closed=[];runtime=env.runtime();holder={}
    def handler(db,args):
        with env.scope() as g:holder["pause"]=g.pause()
        return {"ok":True}
    output=io.BytesIO()
    M.serve(lines([req(1),req(2)]),output,lambda:OwnedDb(closed),
            srv=server("court",handler),admission=runtime,close_owned_db=True)
    a,b=json.loads(output.getvalue())
    assert a["result"]["isError"] is False and b["error"]["code"]==-32001
    assert len(closed)==1 and env.count()==0
    assert runtime.acknowledge(holder["pause"]) is True


@pytest.mark.parametrize("failure",["resource","db-close","flush"])
def test_failed_cleanup_or_response_retains_ticket_and_refuses_ack(env,failure):
    closed=[];runtime=env.runtime(proof=lambda p,t:False if failure=="resource" else env.cleanup(p,t))
    class Output(io.BytesIO):
        def flush(self):
            if failure=="flush":raise OSError("fixture closed wire")
    def run():
        M.serve(lines(req(1)),Output(),lambda:OwnedDb(closed,fail=failure=="db-close"),
                srv=server("court",lambda d,a:{"ok":True}),admission=runtime,close_owned_db=True)
    if failure=="flush":
        with pytest.raises(OSError):run()
    else:run()
    assert env.count()==1 and len(closed)==1
    with env.scope() as g:
        pause=g.pause()
        assert runtime.acknowledge(pause) is False
        assert not g.drained(pause,InventoryEvidence((env.peer("court"),),True,pause))


def test_wrong_role_refused_before_any_owned_db(env):
    def forbidden():pytest.fail("factory called")
    with pytest.raises(GateError):
        M.serve(lines(req(1)),io.BytesIO(),forbidden,srv=server("flash",lambda d,a:None),
                admission=env.runtime("court"),close_owned_db=True)
    with env.scope() as g:assert g.conn.execute("SELECT COUNT(*) FROM mcp_peers").fetchone()[0]==0


def test_queue_submission_failure_keeps_admitted_ticket(env,monkeypatch):
    import concurrent.futures
    class Pool:
        def __init__(self,**kw):pass
        def submit(self,*a):raise RuntimeError("fixture refused submit")
        def shutdown(self,wait):assert wait is True
    monkeypatch.setattr(concurrent.futures,"ThreadPoolExecutor",Pool)
    runtime=env.runtime()
    with pytest.raises(RuntimeError):
        M.serve(lines(req(1)),io.BytesIO(),lambda:pytest.fail("DB opened"),
                parallel=True,srv=server("court",lambda d,a:None),admission=runtime,close_owned_db=True)
    assert env.count()==1
    with env.scope() as g:assert runtime.acknowledge(g.pause()) is False


@pytest.mark.parametrize("role",list(NAMES))
def test_actual_main_shared_entry_closes_each_db_on_owner(monkeypatch,role):
    import sys
    from courtmon import mcp_consultant,preload
    calls=[];closed=[];out=io.BytesIO()
    def handle(db,args):
        calls.append(threading.get_ident())
        return {"ok":True}
    srv=server(role,handle)
    with monkeypatch.context() as m:
        # main replaces the process streams; restore them before test completion.
        m.setattr(sys,"stdout",sys.stdout);m.setattr(sys,"stderr",sys.stderr)
        m.setattr(M,"_streams",lambda:(lines(req(1),req(2)),out))
        m.setattr(M,"_LogStream",lambda:io.StringIO())
        m.setattr(M,"_log",lambda *a:None)
        m.setattr(M,"_db",lambda:OwnedDb(closed))
        m.setattr(preload,"required",lambda:False)
        if role=="court":
            m.setattr(M,"COURT",srv);assert M.main()==0
        elif role=="consultant":
            m.setattr(mcp_consultant,"CONSULTANT",srv);assert mcp_consultant.main()==0
        else:
            m.setattr(mcp_consultant,"FLASH",srv);assert mcp_consultant.main_flash()==0
    assert len(calls)==len(closed)==2
    assert sorted(calls)==sorted(closed)
    assert {json.loads(line)["id"] for line in out.getvalue().splitlines()}=={1,2}


def test_factory_failure_never_attests_cleanup(env):
    runtime=env.runtime()
    def factory():raise RuntimeError("unknown resource ownership")
    out=io.BytesIO()
    M.serve(lines(req(1)),out,factory,srv=server("court",lambda d,a:None),
            admission=runtime,close_owned_db=True)
    assert json.loads(out.getvalue())["result"]["isError"] is True
    assert env.count()==1
    with env.scope() as g:assert runtime.acknowledge(g.pause()) is False


def test_runtime_ack_requires_fresh_epoch_not_previous_positive(env):
    closed=[];saved={}
    def proof(peer,token):
        if type(token) is Pause:
            if "old" not in saved:saved["old"]=env.cleanup(peer,token)
            return saved["old"]
        return env.cleanup(peer,token)
    runtime=env.runtime(proof=proof)
    M.serve(lines(req(1)),io.BytesIO(),lambda:OwnedDb(closed),
            srv=server("court",lambda d,a:{"ok":True}),admission=runtime,close_owned_db=True)
    with env.scope() as g:
        p1=g.pause()
        assert runtime.acknowledge(p1) is True
        g.cancel(p1);p2=g.pause()
        assert runtime.acknowledge(p2) is False
        assert not g.drained(p2,InventoryEvidence((env.peer("court"),),True,p2))


@pytest.mark.parametrize("kind",["bool","wrong-operation","remaining"])
def test_runtime_resource_adapter_cannot_release_ticket_with_inexact_proof(env,kind):
    def proof(peer,token):
        if kind=="bool":return True
        if kind=="wrong-operation":return CleanupEvidence(peer,"0"*32,None,True,())
        return CleanupEvidence(peer,token.operation,None,True,("owned-fixture",))
    runtime=env.runtime(proof=proof)
    M.serve(lines(req(1)),io.BytesIO(),lambda:OwnedDb([]),
            srv=server("court",lambda d,a:{"ok":True}),admission=runtime,close_owned_db=True)
    assert env.count()==1
    with env.scope() as g:assert runtime.acknowledge(g.pause()) is False
