"""Test-only read projection protocol prototype; never imported by server startup.

Use exact canonical schema constants, an in-memory SQLite fixture and synthetic
kernel-peer credentials. No actual Unix socket, staff account, DB file, signer,
provider, network, or authorization route. This is a contract, not production
transport/auth implementation.
"""
import ast
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3

import pytest

ROOT = Path(__file__).resolve().parents[2]
# Tests-only overlay can be executed against a separately verified exact base.
SERVER = ROOT / "server"
if not (SERVER / "admincenter/storage.py").is_file():
    import os
    SERVER = Path(os.environ["COURTMON_TEST_EXACT_SERVER_SOURCE"])
NOW = 1_800_000_000
SUPPORT = (101, 19001, 19010)
OWNER = (102, 19002, 19010)
PEERS = {(SUPPORT[1], SUPPORT[2]): "support", (OWNER[1], OWNER[2]): "owner"}
# Public deterministic fixture, NOT a production secret/key.
FIXTURE_KEY = b"public synthetic pseudonym test vector only"
HEX = re.compile(r"[0-9a-f]{48}\Z")
NONCE = re.compile(r"[0-9a-f]{32}\Z")
PRICE = re.compile(r"[0-9]{1,8}\.[0-9]{2}\Z")
FIELDS = {"account_ref", "state", "trial_until", "paid_until", "price_minor", "currency", "period_days"}


def _schema(path, name):
    """Use actual canonical DDL without importing create_app or opening a DB."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == name for t in n.targets))
    return ast.literal_eval(node.value)


def _iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _stamp(value):
    if value is None:
        return None
    if type(value) is not str:
        raise ValueError("unavailable")
    dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    if _iso(int(dt.timestamp())) != value:
        raise ValueError("unavailable")
    return int(dt.timestamp())


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("invalid request")
        result[key] = value
    return result


def _json(raw):
    if type(raw) is not bytes or not 1 <= len(raw) <= 4096:
        raise ValueError("invalid request")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid request")))
    if type(data) is not dict:
        raise ValueError("invalid request")
    return data


@dataclass(frozen=True)
class KernelPeerFixture:
    pid: int
    uid: int
    gid: int


class ProjectionFixture:
    """No listener. Fake kernel peer may only be supplied by the test harness.

    A real implementation derives this peer from SO_PEERCRED on the accepted
    socket, verifies both endpoints and never accepts credentials/role from JSON.
    Fixture map is not a proposed production scan: production requires an
    indexed random support-ref mapping owned solely by licensing.
    """
    def __init__(self, conn, now=NOW):
        self.conn = conn
        self.now = now
        self.refs = {}
        for (aid,) in conn.execute("SELECT id FROM personal_accounts"):
            ref = hmac.new(FIXTURE_KEY, f"staff-ref/v1/{aid}".encode(), hashlib.sha256).hexdigest()[:48]
            assert ref not in self.refs
            self.refs[ref] = aid
        self.by_id = {aid: ref for ref, aid in self.refs.items()}
        self.nonces = {}
        self.cursors = {}

    def _peer_role(self, peer):
        if type(peer) is not KernelPeerFixture or any(type(v) is not int or v <= 0 for v in (peer.pid,peer.uid,peer.gid)):
            raise PermissionError("not available")
        role = PEERS.get((peer.uid,peer.gid))
        if role is None:
            raise PermissionError("not available")
        return role

    def _consume_nonce(self, peer, nonce):
        if type(nonce) is not str or NONCE.fullmatch(nonce) is None:
            raise ValueError("invalid request")
        self.nonces = {k:v for k,v in self.nonces.items() if v > self.now}
        k = (peer.uid, nonce)
        if k in self.nonces or len(self.nonces) >= 256:
            raise PermissionError("not available")
        self.nonces[k] = self.now + 30

    def _view(self, row):
        aid,trial,paid,status,tariff,review = row
        if type(trial) is not int or trial < 0 or status not in ("active","blocked") or review not in (0,1):
            raise ValueError("unavailable")
        paid = _stamp(paid)
        terms = json.loads(tariff, object_pairs_hook=_pairs)
        if type(terms) is not dict:
            raise ValueError("unavailable")
        price,period = terms.get("price"),terms.get("period_days")
        if type(price) is not str or not PRICE.fullmatch(price) or type(period) is not int or not 1 <= period <= 365:
            raise ValueError("unavailable")
        minor = int(Decimal(price)*100)
        if not 0 < minor <= 10**10:
            raise ValueError("unavailable")
        state = ("blocked" if status=="blocked" else "review" if review else "expired" if paid is None or paid<=self.now
                 else "trial" if trial>self.now and paid<=trial else "active_subscription")
        return {"account_ref":self.by_id[aid],"state":state,"trial_until":trial,"paid_until":paid,
                "price_minor":minor,"currency":"RUB","period_days":period}

    def handle(self, peer, raw):
        role = self._peer_role(peer)
        req = _json(raw)
        op = req.get("op")
        if type(req.get("v")) is not int or req["v"] != 1:
            raise ValueError("invalid request")
        if op == "lookup":
            if set(req)!={"v","op","nonce","account_ref"} or type(req["account_ref"]) is not str or not HEX.fullmatch(req["account_ref"]):
                raise ValueError("invalid request")
            aid=self.refs.get(req["account_ref"])
            if aid is None:
                raise PermissionError("not available")
            after,limit=None,1
        elif op == "roster":
            if role!="owner":
                raise PermissionError("not available")
            if set(req)!={"v","op","nonce","cursor","limit"} or type(req["limit"]) is not int or not 1<=req["limit"]<=50:
                raise ValueError("invalid request")
            limit=req["limit"]; cursor=req["cursor"]; aid=None
            if cursor is None:
                after=0
            else:
                if type(cursor) is not str or not HEX.fullmatch(cursor):
                    raise ValueError("invalid request")
                item=self.cursors.get(cursor)
                if item is None or item[0]!=peer.uid or item[2]<=self.now:
                    raise PermissionError("not available")
                after=item[1]
        else:
            raise PermissionError("not available")
        self._consume_nonce(peer,req.get("nonce"))
        if op=="roster" and req["cursor"] is not None:
            del self.cursors[req["cursor"]]
        self.cursors={k:v for k,v in self.cursors.items() if v[2]>self.now}
        if self.conn.in_transaction:
            raise RuntimeError("unavailable")
        self.conn.execute("BEGIN")
        try:
            # One bounded canonical read (IDs internal; no email, tokens,
            # payment-method, activation key, device, reports, case data).
            sql="""SELECT a.id,a.trial_until,f.paid_until,f.status,f.tariff,
                          EXISTS(SELECT 1 FROM payment_review_holds h
                                 WHERE h.firm_id=f.id AND h.resolved_at IS NULL)
                   FROM personal_accounts a JOIN firms f ON f.id=a.firm_id """
            if op=="lookup":
                rows=self.conn.execute(sql+"WHERE a.id=? LIMIT 1",(aid,)).fetchall()
                if len(rows)!=1: raise PermissionError("not available")
            else:
                rows=self.conn.execute(sql+"WHERE a.id>? ORDER BY a.id LIMIT ?",(after,limit+1)).fetchall()
            view=[self._view(r) for r in rows[:limit]]
            next_cursor=None
            if op=="roster" and len(rows)>limit:
                if len(self.cursors)>=64: raise PermissionError("not available")
                next_cursor=secrets.token_hex(24)
                self.cursors[next_cursor]=(peer.uid,rows[limit-1][0],self.now+30)
            result={"v":1,"nonce":req["nonce"],"checked_at":self.now,"expires_at":self.now+30,
                    "rows":view,"next_cursor":next_cursor}
            encoded=json.dumps(result,ensure_ascii=True,separators=(",",":"),sort_keys=True).encode()
            if len(encoded)>65536: raise ValueError("unavailable")
            return encoded
        finally:
            self.conn.rollback()


@pytest.fixture
def canonical():
    db=sqlite3.connect(":memory:")
    db.executescript(_schema(SERVER/"admincenter/storage.py","SCHEMA"))
    db.executescript(_schema(SERVER/"admincenter/accounts.py","ACCOUNT_SCHEMA"))
    # Synthetic distinct access classes, and a private field in every row.
    for i,(status,paid,trial,price) in enumerate([
        ("active",NOW+3600,NOW+3600,"2000.00"),
        ("active",NOW+86400,NOW-1,"1870.10"),
        ("active",NOW-1,NOW-2,"2000.00"),
        ("blocked",NOW+86400,NOW-1,"2000.00"),
        ("active",NOW+86400,NOW-1,"2000.00")
    ],1):
        tariff=json.dumps({"price":price,"period_days":30,"seats":1,"blocks":["synthetic-private-block"]})
        db.execute("INSERT INTO firms(id,name,tariff,paid_until,status,pay_token,saved_payment_method_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (i,"synthetic-private-firm",tariff,_iso(paid),status,"synthetic-private-pay-token","synthetic-private-method",_iso(NOW-86400)))
        db.execute("INSERT INTO personal_accounts(id,email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?,?)",
                   (i,f"private-{i}@example.invalid","synthetic-private-password-hash",i,NOW-86400,trial))
    db.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
               ("synthetic-private-order",5,"synthetic-provider","synthetic-private-merchant","2000.00","RUB",30,"manual",_iso(NOW-10)))
    db.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at,resolution_note) VALUES(?,?,?,?,?,?)",
               ("synthetic-private-order",5,"1.00",_iso(NOW-10),_iso(NOW-10),"synthetic-private-note"))
    db.execute("INSERT INTO activation_keys(key,firm_id,created_at) VALUES(?,?,?)",("synthetic-private-activation",1,_iso(NOW-10)))
    db.commit();db.execute("PRAGMA query_only=ON")
    try:yield db
    finally:db.close()


def req(op, index=1, **kwargs):
    return json.dumps({"v":1,"op":op,"nonce":f"{index:032x}",**kwargs}).encode()


def test_support_exact_lookup_only_and_no_private_fields(canonical):
    p=ProjectionFixture(canonical);before=canonical.total_changes
    for i,expected in enumerate(["trial","active_subscription","expired","blocked","review"],1):
        raw=p.handle(KernelPeerFixture(*SUPPORT),req("lookup",i,account_ref=p.by_id[i]))
        result=json.loads(raw);[row]=result["rows"]
        assert set(row)==FIELDS and row["state"]==expected
        assert row["account_ref"]==p.by_id[i] and row["price_minor"]==(187010 if i==2 else 200000)
        assert row["currency"]=="RUB" and row["period_days"]==30
        assert result["nonce"]==f"{i:032x}" and result["checked_at"]==NOW and result["expires_at"]==NOW+30
        assert b"private" not in raw and b"email" not in raw and b"firm_id" not in raw
    assert canonical.total_changes==before and not canonical.in_transaction
    with pytest.raises(PermissionError):
        p.handle(KernelPeerFixture(*SUPPORT),req("roster",6,cursor=None,limit=10))


def test_owner_roster_is_bounded_and_cursor_single_use_peer_bound(canonical):
    p=ProjectionFixture(canonical);before=canonical.total_changes
    first=json.loads(p.handle(KernelPeerFixture(*OWNER),req("roster",1,cursor=None,limit=2)))
    assert len(first["rows"])==2 and HEX.fullmatch(first["next_cursor"])
    cursor=first["next_cursor"]
    with pytest.raises(PermissionError):p.handle(KernelPeerFixture(*SUPPORT),req("roster",2,cursor=cursor,limit=2))
    second=json.loads(p.handle(KernelPeerFixture(*OWNER),req("roster",3,cursor=cursor,limit=2)))
    assert {r["account_ref"] for r in first["rows"]}.isdisjoint(r["account_ref"] for r in second["rows"])
    with pytest.raises(PermissionError):p.handle(KernelPeerFixture(*OWNER),req("roster",4,cursor=cursor,limit=2))
    p.now+=31
    with pytest.raises(PermissionError):p.handle(KernelPeerFixture(*OWNER),req("roster",5,cursor=second["next_cursor"],limit=2))
    assert canonical.total_changes==before and not canonical.in_transaction


@pytest.mark.parametrize("peer",[KernelPeerFixture(0,19001,19010),KernelPeerFixture(1,0,19010),
                                  KernelPeerFixture(1,19001,999),KernelPeerFixture(1,999,19010),
                                  {"pid":101,"uid":19001,"gid":19010}])
def test_untrusted_or_root_peer_denied_without_db_query(canonical,peer):
    p=ProjectionFixture(canonical);trace=[];canonical.set_trace_callback(trace.append)
    with pytest.raises(PermissionError):p.handle(peer,req("lookup",account_ref=p.by_id[1]))
    assert trace==[]


def test_caller_role_sql_commands_unknown_fields_and_replay_denied(canonical):
    p=ProjectionFixture(canonical);peer=KernelPeerFixture(*SUPPORT);trace=[];canonical.set_trace_callback(trace.append)
    for raw in [req("lookup",account_ref=p.by_id[1],role="owner"),req("lookup",account_ref=p.by_id[1],sql="SELECT *"),
                req("extend",account_ref=p.by_id[1]),req("payment",account_ref=p.by_id[1]),
                req("lookup",account_ref="1"),b'{"v":1,"v":1,"op":"lookup"}',b'{"v":true,"op":"lookup"}',b"x"*4097]:
        with pytest.raises((ValueError,PermissionError)):p.handle(peer,raw)
    assert trace==[]
    good=req("lookup",account_ref=p.by_id[1])
    p.handle(peer,good);trace.clear()
    with pytest.raises(PermissionError):p.handle(peer,good)
    assert trace==[]


def test_unknown_ref_and_corrupt_tariff_do_not_fabricate_price(canonical):
    p=ProjectionFixture(canonical)
    with pytest.raises(PermissionError):p.handle(KernelPeerFixture(*SUPPORT),req("lookup",account_ref="a"*48))
    canonical.execute("PRAGMA query_only=OFF")
    canonical.execute("UPDATE firms SET tariff=? WHERE id=1",('{"price":"2000.00","price":"1.00","period_days":30}',))
    canonical.commit();canonical.execute("PRAGMA query_only=ON");before=canonical.total_changes
    with pytest.raises(ValueError):p.handle(KernelPeerFixture(*SUPPORT),req("lookup",2,account_ref=p.by_id[1]))
    assert canonical.total_changes==before and not canonical.in_transaction


def test_projection_does_not_override_active_writer_transaction(canonical):
    p=ProjectionFixture(canonical);canonical.execute("BEGIN")
    try:
        with pytest.raises(RuntimeError):p.handle(KernelPeerFixture(*SUPPORT),req("lookup",account_ref=p.by_id[1]))
        assert canonical.in_transaction
    finally:canonical.rollback()
