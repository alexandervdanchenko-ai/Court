"""Synthetic SQLite/connected-socket tests; no listener or actual socket."""
import ast
import json
import os
from pathlib import Path
import sqlite3
import struct
from unittest.mock import patch

import pytest

from admincenter import staff_read_projection as P
from admincenter.staff_projection_mapping import DDL

NOW=1_800_000_000
SUPPORT=(10001,10010)
OWNER=(10002,10010)
SERVER=(10003,10010)
REFS=[f"{i:048x}" for i in range(1,6)]


def schema(path,name):
    tree=ast.parse(path.read_text(encoding="utf-8"))
    return ast.literal_eval(next(n.value for n in tree.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id==name for t in n.targets)))


def stamp(n):
    from datetime import datetime,timezone
    return datetime.fromtimestamp(n,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def db():
    root=Path(__file__).resolve().parents[1]
    if not (root/"admincenter/storage.py").is_file():
        root=Path(os.environ["COURTMON_TEST_EXACT_SERVER_SOURCE"])
    conn=sqlite3.connect(":memory:",timeout=.2)
    conn.executescript(schema(root/"admincenter/storage.py","SCHEMA"))
    conn.executescript(schema(root/"admincenter/accounts.py","ACCOUNT_SCHEMA"))
    conn.execute(DDL)
    for i,(status,paid,trial,price) in enumerate([
        ("active",NOW+3600,NOW+3600,"2000.00"),
        ("active",NOW+86400,NOW-1,"1870.10"),
        ("active",NOW-1,NOW-2,"2000.00"),
        ("blocked",NOW+86400,NOW-1,"2000.00"),
        ("active",NOW+86400,NOW-1,"2000.00")
    ],1):
        tariff=json.dumps({"price":price,"period_days":30,"blocks":["synthetic-private-block"]})
        conn.execute("INSERT INTO firms(id,name,tariff,paid_until,status,pay_token,saved_payment_method_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                     (i,"synthetic-private-firm",tariff,stamp(paid),status,"synthetic-private-pay-token","synthetic-private-method",stamp(NOW-86400)))
        conn.execute("INSERT INTO personal_accounts(id,email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?,?)",
                     (i,f"private-{i}@example.invalid","synthetic-private-password-hash",i,NOW-86400,trial))
        conn.execute("INSERT INTO staff_projection_refs VALUES(?,?,?,?,NULL)",(REFS[i-1],i,NOW-86400,i))
    conn.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                 ("synthetic-private-order",5,"synthetic-provider","synthetic-private-merchant","2000.00","RUB",30,"manual",stamp(NOW-10)))
    conn.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at,resolution_note) VALUES(?,?,?,?,?,?)",
                 ("synthetic-private-order",5,"1.00",stamp(NOW-10),stamp(NOW-10),"synthetic-private-note"))
    conn.commit();conn.execute("PRAGMA query_only=ON")
    try:yield conn
    finally:conn.close()


def query(op="lookup",n=1,**kw):
    return {"v":1,"op":op,"nonce":f"{n:032x}",**kw}


def wire(value):
    raw=json.dumps(value,separators=(",",":")).encode()
    return struct.pack("!I",len(raw))+raw


class FakeSocket:
    family=1
    type=1
    def __init__(self,identity,data):
        self.raw=struct.pack("3i",101,*identity)
        self.data=data
        self.reads=[]
        self.sent=[]
        self.shutdowns=[]
    def getsockopt(self,*args):return self.raw
    def settimeout(self,t):assert 0<t<=P.TIMEOUT
    def recv(self,n):
        self.reads.append(n)
        if isinstance(self.data,Exception):raise self.data
        out=self.data[:min(n,3)]
        self.data=self.data[len(out):]
        return out
    def sendall(self,data):self.sent.append(data)
    def shutdown(self,arg):self.shutdowns.append(arg)


@pytest.fixture
def fake():
    # The actual kernel interface has a distinct already-native acceptance.
    # This unit adapter mock substitutes socket type only within these tests.
    with patch.object(P.socket,"socket",FakeSocket), \
         patch.object(P.socket,"AF_UNIX",1,create=True), \
         patch.object(P.socket,"SO_PEERCRED",17,create=True):
        yield


def service(db,clock=lambda:NOW):
    return P.LicensingReadProjection(db,peers={SUPPORT:"support",OWNER:"owner"},clock=clock)


def exchange(s,peer,req):
    conn=FakeSocket(peer,wire(req))
    ok=s.serve_one(conn)
    if not ok:
        assert conn.sent==[]
        return None
    assert len(conn.sent)==1 and len(conn.shutdowns)==1
    raw=conn.sent[0]
    assert struct.unpack("!I",raw[:4])[0]==len(raw)-4
    return json.loads(raw[4:])


def test_support_exact_status_and_immutable_price(db,fake):
    s=service(db);before=db.total_changes
    for i,status in enumerate(("trial","active_subscription","expired","blocked","review")):
        req=query(n=i+1,account_ref=REFS[i])
        result=exchange(s,SUPPORT,req);[row]=result["rows"]
        assert set(row)==P.FIELDS and row["state"]==status
        assert row["price_minor"]==(187010 if i==1 else 200000)
        assert row["account_ref"]==REFS[i]
        assert "private" not in json.dumps(result) and "firm_id" not in json.dumps(result)
    assert db.total_changes==before and not db.in_transaction
    assert exchange(s,SUPPORT,query("roster",9,cursor=None,limit=5)) is None


def test_owner_cursor_expiry_replay_role_and_readonly(db,fake):
    now=[NOW];s=service(db,lambda:now[0]);before=db.total_changes
    first=exchange(s,OWNER,query("roster",1,cursor=None,limit=2))
    cursor=first["next_cursor"]
    assert P.REF.fullmatch(cursor)
    assert exchange(s,SUPPORT,query("roster",2,cursor=cursor,limit=2)) is None
    second=exchange(s,OWNER,query("roster",3,cursor=cursor,limit=2))
    assert {r["account_ref"] for r in first["rows"]}.isdisjoint(r["account_ref"] for r in second["rows"])
    assert exchange(s,OWNER,query("roster",4,cursor=cursor,limit=2)) is None
    now[0]+=31
    assert exchange(s,OWNER,query("roster",5,cursor=second["next_cursor"],limit=2)) is None
    assert db.total_changes==before and not db.in_transaction


@pytest.mark.parametrize("peer",[(0,10010),(10001,999),(999,10010)])
def test_wrong_peer_before_any_payload_or_sql(db,fake,peer):
    s=service(db);trace=[];db.set_trace_callback(trace.append)
    conn=FakeSocket(peer,wire(query(account_ref=REFS[0])))
    assert not s.serve_one(conn)
    assert conn.reads==[] and conn.sent==[] and trace==[]


def test_wrong_family_no_payload(db,fake):
    s=service(db);conn=FakeSocket(SUPPORT,wire(query(account_ref=REFS[0])))
    conn.family=99
    assert not s.serve_one(conn) and conn.reads==[]


def test_malformed_commands_role_and_nonce(db,fake):
    s=service(db);trace=[];db.set_trace_callback(trace.append)
    for payload in (wire(query("payment",account_ref=REFS[0])),
                    wire(query(account_ref=REFS[0],role="owner")),
                    struct.pack("!I",P.MAX_REQUEST+1),
                    struct.pack("!I",12)+b"x",
                    struct.pack("!I",13)+b'{"v":1,"v":1}',
                    TimeoutError()):
        conn=FakeSocket(SUPPORT,payload)
        assert not s.serve_one(conn) and conn.sent==[]
    assert trace==[]
    good=query(account_ref=REFS[0])
    assert exchange(s,SUPPORT,good)
    trace.clear()
    assert exchange(s,SUPPORT,good) is None and trace==[]


@pytest.mark.parametrize("condition",["missing","nonunique","revoked","malformed","writable","transaction","busy_timeout","identity_changed"])
def test_mapping_or_source_refusal(db,fake,condition):
    db.execute("PRAGMA query_only=OFF")
    if condition=="missing":db.execute("DROP TABLE staff_projection_refs")
    elif condition=="nonunique":
        db.execute("DROP TABLE staff_projection_refs")
        db.execute("CREATE TABLE staff_projection_refs(account_ref TEXT PRIMARY KEY NOT NULL,account_id INTEGER NOT NULL,revoked_at INTEGER)")
    elif condition=="revoked":db.execute("UPDATE staff_projection_refs SET revoked_at=1 WHERE account_id=1")
    elif condition=="identity_changed":db.execute("UPDATE personal_accounts SET created_at=created_at+1 WHERE id=1")
    elif condition=="malformed":db.execute("UPDATE firms SET tariff=? WHERE id=1",('{"price":"2000.00","price":"1.00","period_days":30}',))
    db.commit()
    if condition!="writable":db.execute("PRAGMA query_only=ON")
    if condition=="transaction":db.execute("BEGIN")
    if condition=="busy_timeout":db.execute("PRAGMA busy_timeout=5001")
    before=db.total_changes
    s=service(db)
    assert exchange(s,SUPPORT,query(account_ref=REFS[0])) is None
    assert db.total_changes==before
    assert db.in_transaction==(condition=="transaction")


def test_reverse_peer_and_response_validation(db,fake):
    req=query(account_ref=REFS[0])
    value=exchange(service(db),SUPPORT,req)
    wrong=FakeSocket((0,10010),wire(value))
    assert P.staff_read_connected(wrong,server_identity=SERVER,role="support",request=req,clock=lambda:NOW) is None
    assert wrong.sent==[] and wrong.reads==[]
    good=FakeSocket(SERVER,wire(value))
    assert P.staff_read_connected(good,server_identity=SERVER,role="support",request=req,clock=lambda:NOW)==value
    for bad in ({**value,"expires_at":NOW},
                {**value,"nonce":"f"*32},
                {**value,"rows":[{**value["rows"][0],"email":"synthetic@example.invalid"}]}):
        conn=FakeSocket(SERVER,wire(bad))
        assert P.staff_read_connected(conn,server_identity=SERVER,role="support",request=req,clock=lambda:NOW) is None
    large=FakeSocket(SERVER,struct.pack("!I",P.MAX_RESPONSE+1))
    assert P.staff_read_connected(large,server_identity=SERVER,role="support",request=req,clock=lambda:NOW) is None
    assert all(n<=4 for n in large.reads)


def test_no_same_uid_authority_alias(db):
    with pytest.raises(P.ProjectionUnavailable):
        P.LicensingReadProjection(db,peers={SUPPORT:"support",(SUPPORT[0],10011):"owner"})
