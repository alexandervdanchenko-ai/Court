"""Dormant local read-only staff projection library.

No startup integration, migration, listener, public route or DB opening. The
licensing authority must supply a dedicated query-only connection and indexed
random references; staff never receives the connection or canonical path.
Connected-socket adapters require actual Linux AF_UNIX/SO_PEERCRED; socket
pathname provisioning and human staff authentication remain external gates.
"""
import json
import re
import secrets
import socket
import sqlite3
import struct
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal

MAX_REQUEST=4096
MAX_RESPONSE=65536
LENGTH=struct.Struct("!I")
PEERCRED=struct.Struct("3i")
REF=re.compile(r"[0-9a-f]{48}\Z")
NONCE=re.compile(r"[0-9a-f]{32}\Z")
PRICE=re.compile(r"[0-9]{1,8}\.[0-9]{2}\Z")
FIELDS={"account_ref","state","trial_until","paid_until","price_minor","currency","period_days"}
STATES={"trial","active_subscription","expired","blocked","review"}
TTL=30
TIMEOUT=2.0


class ProjectionUnavailable(Exception):
    """Fixed generic refusal only; no raw request, SQL or row diagnostics."""
    def __init__(self):
        super().__init__("not available")


def _deny():
    raise ProjectionUnavailable()


def _positive(value):
    return type(value) is int and value>0


def _identity(identity):
    if (type(identity) is not tuple or len(identity)!=2 or not all(_positive(x) for x in identity)):
        _deny()
    return identity


def _exact(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _pairs(items):
    result={}
    for key,value in items:
        if key in result: _deny()
        result[key]=value
    return result


def _decode(raw,maximum):
    if type(raw) is not bytes or not 1<=len(raw)<=maximum: _deny()
    try:
        value=json.loads(raw.decode("utf-8"),object_pairs_hook=_pairs,
                         parse_constant=lambda _: _deny())
    except (ValueError,UnicodeError,RecursionError): _deny()
    if type(value) is not dict: _deny()
    return value


def _encode(value,maximum):
    try:
        raw=json.dumps(value,ensure_ascii=True,separators=(",",":"),sort_keys=True,
                       allow_nan=False).encode("ascii")
    except (ValueError,TypeError,RecursionError): _deny()
    if not 1<=len(raw)<=maximum: _deny()
    return raw


def _read(conn,n,deadline):
    out=bytearray()
    while len(out)<n:
        remaining=deadline-time.monotonic()
        if remaining<=0: _deny()
        conn.settimeout(remaining)
        chunk=conn.recv(n-len(out))
        if type(chunk) is not bytes or not chunk or len(chunk)>n-len(out): _deny()
        out.extend(chunk)
    return bytes(out)


def _receive(conn,maximum):
    deadline=time.monotonic()+TIMEOUT
    length=LENGTH.unpack(_read(conn,4,deadline))[0]
    if not 1<=length<=maximum: _deny()
    raw=_read(conn,length,deadline)
    remaining=deadline-time.monotonic()
    if remaining<=0: _deny()
    conn.settimeout(remaining)
    if conn.recv(1)!=b"": _deny()  # require write-half EOF; one request only
    return raw


def _send(conn,raw,maximum):
    if not 1<=len(raw)<=maximum: _deny()
    conn.settimeout(TIMEOUT)
    conn.sendall(LENGTH.pack(len(raw))+raw)
    conn.shutdown(socket.SHUT_WR)


def _socket_peer(conn):
    # No JSON role/UID and no fallback credentials. Only accepted/connected
    # actual Unix stream socket, not arbitrary objects exposing getsockopt.
    if (type(conn) is not socket.socket or conn.family!=getattr(socket,"AF_UNIX",None)
            or conn.type!=socket.SOCK_STREAM or not hasattr(socket,"SO_PEERCRED")):
        _deny()
    raw=conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,PEERCRED.size)
    if type(raw) is not bytes or len(raw)!=PEERCRED.size: _deny()
    pid,uid,gid=PEERCRED.unpack(raw)
    if not _positive(pid): _deny()
    return _identity((uid,gid))


def _request(value,role):
    if (role not in ("support","owner") or type(value.get("v")) is not int
            or value["v"]!=1 or not _exact(value.get("nonce"),NONCE)):
        _deny()
    op=value.get("op")
    if op=="lookup":
        if set(value)!={"v","op","nonce","account_ref"} or not _exact(value["account_ref"],REF):
            _deny()
    elif op=="roster" and role=="owner":
        if (set(value)!={"v","op","nonce","cursor","limit"} or
                type(value["limit"]) is not int or not 1<=value["limit"]<=50 or
                value["cursor"] is not None and not _exact(value["cursor"],REF)):
            _deny()
    else: _deny()
    return value


def _stamp(value):
    if value is None: return None
    if type(value) is not str: _deny()
    try:
        dt=datetime.strptime(value,"%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        stamp=int(dt.timestamp())
        if stamp<0 or dt.strftime("%Y-%m-%d %H:%M:%S")!=value: _deny()
        return stamp
    except (ValueError,OverflowError,OSError): _deny()


def _view(row,now):
    ref,trial,paid,status,tariff,review=row
    if (not _exact(ref,REF) or type(trial) is not int or trial<0 or
            status not in ("active","blocked") or type(review) is not int or review not in (0,1)
            or type(tariff) is not str):
        _deny()
    paid=_stamp(paid)
    try: terms=_decode(tariff.encode("utf-8"),MAX_RESPONSE)
    except UnicodeError: _deny()
    price,period=terms.get("price"),terms.get("period_days")
    if not _exact(price,PRICE) or type(period) is not int or not 1<=period<=365: _deny()
    minor=int(Decimal(price)*100)
    if not 0<minor<=10**10: _deny()
    state=("blocked" if status=="blocked" else "review" if review else
           "expired" if paid is None or paid<=now else
           "trial" if trial>now and paid<=trial else "active_subscription")
    return {"account_ref":ref,"state":state,"trial_until":trial,"paid_until":paid,
            "price_minor":minor,"currency":"RUB","period_days":period}


def _response(value,req,now):
    if (set(value)!={"v","nonce","checked_at","expires_at","rows","next_cursor"}
            or type(value["v"]) is not int or value["v"]!=1 or value["nonce"]!=req["nonce"]):
        _deny()
    checked,expires=value["checked_at"],value["expires_at"]
    if (type(checked) is not int or type(expires) is not int or
            not checked<=now<expires or not 0<expires-checked<=TTL):
        _deny()
    rows,cursor=value["rows"],value["next_cursor"]
    maximum=1 if req["op"]=="lookup" else req["limit"]
    if type(rows) is not list or not 0<=len(rows)<=maximum: _deny()
    if cursor is not None and (not rows or not _exact(cursor,REF)): _deny()
    if req["op"]=="lookup" and (len(rows)!=1 or cursor is not None): _deny()
    seen=set()
    for r in rows:
        if not (type(r) is dict and set(r)==FIELDS): _deny()
        ref=r["account_ref"]
        if not _exact(ref,REF) or ref in seen: _deny()
        if req["op"]=="lookup" and ref!=req["account_ref"]: _deny()
        seen.add(ref)
        if (type(r["state"]) is not str or r["state"] not in STATES
                or type(r["trial_until"]) is not int or r["trial_until"]<0
                or r["paid_until"] is not None and (type(r["paid_until"]) is not int or r["paid_until"]<0)
                or type(r["price_minor"]) is not int or not 0<r["price_minor"]<=10**10
                or r["currency"]!="RUB" or type(r["period_days"]) is not int
                or not 1<=r["period_days"]<=365):
            _deny()
    return value


_SQL="""SELECT CASE WHEN length(CAST(m.account_ref AS BLOB))=48 THEN m.account_ref ELSE NULL END,
               a.trial_until,
               CASE WHEN f.paid_until IS NULL OR length(CAST(f.paid_until AS BLOB))=19 THEN f.paid_until ELSE 'invalid' END,
               f.status,
               CASE WHEN length(CAST(f.tariff AS BLOB))<=65536 THEN f.tariff ELSE NULL END,
               EXISTS(SELECT 1 FROM payment_review_holds h
                      WHERE h.firm_id=f.id AND h.resolved_at IS NULL)
        FROM staff_projection_refs m
        JOIN personal_accounts a ON a.id=m.account_id
        JOIN firms f ON f.id=a.firm_id
        WHERE m.revoked_at IS NULL AND """


class LicensingReadProjection:
    """Trusted licensing-side instance, one dedicated connection/worker.

    Mapping rows must be provisioned by a separate reviewed licensing migration:
    account_ref TEXT PRIMARY KEY NOT NULL, account_id INTEGER UNIQUE NOT NULL,
    revoked_at INTEGER nullable. No automatic mapping creation/ID fallback.
    """
    def __init__(self,conn,*,peers,clock=time.time):
        if type(conn) is not sqlite3.Connection or type(peers) is not dict or not peers: _deny()
        self._peers={}
        for ident,role in peers.items():
            _identity(ident)
            if role not in ("support","owner"): _deny()
            self._peers[ident]=role
        # Roles must be distinct UID authority; no UID assigned both roles.
        by_uid={}
        for (uid,gid),role in self._peers.items():
            if uid in by_uid and by_uid[uid]!=role: _deny()
            by_uid[uid]=role
        self._db=conn
        self._clock=clock
        self._lock=threading.Lock()
        self._nonces={}
        self._cursors={}

    def _checked_mapping(self):
        # Caller holds the adapter's own read transaction; inspect the same
        # snapshot as the rows, never a separate stale schema admission.
        table=self._db.execute(
            "SELECT type FROM sqlite_master WHERE name='staff_projection_refs'").fetchall()
        if [tuple(r) for r in table]!=[("table",)]: _deny()
        cols={r[1]:(r[2].upper(),r[3],r[5]) for r in self._db.execute(
            "PRAGMA table_info(staff_projection_refs)")}
        if cols!={"account_ref":("TEXT",1,1),"account_id":("INTEGER",1,0),
                  "revoked_at":("INTEGER",0,0)}: _deny()
        unique=False
        for row in self._db.execute("PRAGMA index_list(staff_projection_refs)"):
            # Only exact non-partial unique index, verified bound table-valued PRAGMA.
            if row[2]==1 and row[4]==0:
                columns=[r[0] for r in self._db.execute("SELECT name FROM pragma_index_info(?) ORDER BY seqno",(row[1],))]
                if columns==["account_id"]:unique=True
        if not unique: _deny()

    def _project(self,identity,raw):
        """Private trusted method; public transport only derives identity from kernel."""
        role=self._peers.get(_identity(identity))
        if role is None: _deny()
        req=_request(_decode(raw,MAX_REQUEST),role)
        if not self._lock.acquire(timeout=TIMEOUT): _deny()
        try:
            now=int(self._clock())
            if now<0: _deny()
            self._nonces={k:v for k,v in self._nonces.items() if v>now}
            nonce=(identity,req["nonce"])
            if nonce in self._nonces or len(self._nonces)>=256: _deny()
            self._nonces[nonce]=now+TTL
            self._cursors={k:v for k,v in self._cursors.items() if v[2]>now}
            after=""
            if req["op"]=="roster" and req["cursor"] is not None:
                item=self._cursors.get(req["cursor"])
                if item is None or item[0]!=identity: _deny()
                after=item[1];del self._cursors[req["cursor"]]
            if self._db.in_transaction or self._db.execute("PRAGMA query_only").fetchone()[0]!=1: _deny()
            busy=self._db.execute("PRAGMA busy_timeout").fetchone()[0]
            if type(busy) is not int or not 0<=busy<=int(TIMEOUT*1000): _deny()
            deadline=time.monotonic()+TIMEOUT
            # This connection is dedicated to this adapter: no inherited
            # progress handler/transaction or external connection sharing.
            self._db.set_progress_handler(lambda: int(time.monotonic()>=deadline),1000)
            try:
                self._db.execute("BEGIN")
                self._checked_mapping()
                if req["op"]=="lookup":
                    rows=self._db.execute(_SQL+"m.account_ref=? LIMIT 2",(req["account_ref"],)).fetchall()
                    if len(rows)!=1: _deny()
                    limit=1
                else:
                    limit=req["limit"]
                    rows=self._db.execute(_SQL+"m.account_ref>? ORDER BY m.account_ref LIMIT ?",(after,limit+1)).fetchall()
                projected=[_view(r,now) for r in rows[:limit]]
                cursor=None
                if req["op"]=="roster" and len(rows)>limit:
                    if not projected or len(self._cursors)>=64: _deny()
                    cursor=secrets.token_hex(24)
                    if cursor in self._cursors: _deny()
                result={"v":1,"nonce":req["nonce"],"checked_at":now,
                        "expires_at":now+TTL,"rows":projected,"next_cursor":cursor}
                _response(result,req,now)
                encoded=_encode(result,MAX_RESPONSE)
            finally:
                self._db.set_progress_handler(None,0)
                if self._db.in_transaction:self._db.rollback()
            if time.monotonic()>=deadline: _deny()
            if cursor is not None:
                self._cursors[cursor]=(identity,projected[-1]["account_ref"],now+TTL)
            return encoded
        finally:
            self._lock.release()

    def serve_one(self,connected):
        """Caller owns accepted socket and must close it on every outcome.

        No listener, no path opens, no external I/O while DB read transaction is
        open. Failure returns only False, sends no diagnostic/record.
        """
        try:
            peer=_socket_peer(connected)
            if peer not in self._peers: _deny()
            raw=_receive(connected,MAX_REQUEST)
            response=self._project(peer,raw)
            _send(connected,response,MAX_RESPONSE)
            return True
        except (ProjectionUnavailable,OSError,sqlite3.Error,ValueError,TypeError,OverflowError):
            return False


def staff_read_connected(connected,*,server_identity,role,request,clock=time.time):
    """Staff-side client; caller owns a securely connected local socket.

    The caller must independently verify path/inode and human session before
    rendering. No canonical DB path, key, credential or SQL accepted here.
    """
    try:
        server=_identity(server_identity)
        if _socket_peer(connected)!=server: _deny()
        req=_request(request,role)
        _send(connected,_encode(req,MAX_REQUEST),MAX_REQUEST)
        return _response(_decode(_receive(connected,MAX_RESPONSE),MAX_RESPONSE),
                         req,int(clock()))
    except (ProjectionUnavailable,OSError,ValueError,TypeError,OverflowError):
        return None
