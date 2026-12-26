"""Persistent synthetic Tochka settlement acceptance. Never imported by app/startup.

A newly created private fixture DB only. No actual provider, credentials,
network or real customer/account/ledger data. No production migration.
"""
from contextlib import contextmanager, closing
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import uuid
from .accounts import Accounts, ACCOUNT_SCHEMA
from .storage import Storage
from .versioned_tariff import (current_effective_version, snapshot,
    bind_new_selection, SyntheticTariffSelection, amount_text, synthetic_versioned_enabled)
from .provider_order_provenance import is_fixture_firm
from .tochka_settlement_lab import Quote, BankReadback, FiscalReadback, SHOP, CUSTOMER, _id, _iso, _digest

PREFIX = "cm-tochka-synthetic-"
BUSY_MS = 250
QUOTE_TTL = 600
ORDER_TTL = 1800
FRESH = 300
SCHEMA = """
CREATE TABLE durable_fixture_marker(nonce TEXT PRIMARY KEY NOT NULL);
CREATE TABLE durable_quotes(
 quote_id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
 firm_id INTEGER NOT NULL REFERENCES firms(id), session_digest TEXT NOT NULL,
 version INTEGER NOT NULL, amount_minor INTEGER NOT NULL, policy_id TEXT NOT NULL,
 effective_at TEXT NOT NULL, expires_at INTEGER NOT NULL,
 order_id TEXT UNIQUE REFERENCES payment_orders(order_id));
CREATE TABLE durable_order_map(
 order_id TEXT PRIMARY KEY REFERENCES payment_orders(order_id),
 quote_id TEXT NOT NULL UNIQUE REFERENCES durable_quotes(quote_id),
 account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
 firm_id INTEGER NOT NULL REFERENCES firms(id), customer TEXT NOT NULL,
 merchant TEXT NOT NULL, business_ref TEXT NOT NULL UNIQUE,
 created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, consent_digest TEXT NOT NULL,
 operation_id TEXT UNIQUE, payment_id TEXT UNIQUE, approval_id TEXT UNIQUE,
 receipt_id TEXT UNIQUE);
-- Provider fixture deliberately commits independently of local mapping.
CREATE TABLE durable_mock_create(
 business_ref TEXT PRIMARY KEY,
 operation_id TEXT NOT NULL UNIQUE,
 customer TEXT NOT NULL, merchant TEXT NOT NULL,
 amount_minor INTEGER NOT NULL);
CREATE TABLE durable_mock_observation(
 operation_id TEXT PRIMARY KEY REFERENCES durable_mock_create(operation_id),
 approval_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE durable_mock_receipt(
 operation_id TEXT PRIMARY KEY REFERENCES durable_mock_create(operation_id),
 body TEXT NOT NULL);
"""


@dataclass(frozen=True)
class FixtureHandle:
    path: str
    device: int
    inode: int
    nonce: str


def _gate():
    if not synthetic_versioned_enabled() or os.environ.get("PAYMENT_TOCHKA_DURABLE_LAB") != "1":
        raise ValueError("Durable synthetic lab disabled")


def _pin(handle):
    _gate()
    if type(handle) is not FixtureHandle or not _id(handle.nonce):
        raise ValueError("Fixture handle required")
    p = Path(handle.path)
    if (not p.is_absolute() or p.name != "synthetic.sqlite"
            or not p.parent.name.startswith(PREFIX)
            or p.parent.parent != Path("/tmp").resolve(strict=True)
            or p.resolve(strict=True) != p):
        raise ValueError("Fixture path invalid")
    d, f = p.parent.lstat(), p.lstat()
    if (not stat.S_ISDIR(d.st_mode) or stat.S_IMODE(d.st_mode) != 0o700
            or not stat.S_ISREG(f.st_mode) or stat.S_IMODE(f.st_mode) != 0o600
            or d.st_uid != os.getuid() or f.st_uid != os.getuid()
            or f.st_nlink != 1 or (f.st_dev, f.st_ino) != (handle.device, handle.inode)):
        raise ValueError("Fixture identity changed")
    return p


def _marker(c, h):
    rows = c.execute("SELECT nonce FROM durable_fixture_marker").fetchall()
    if len(rows) != 1 or rows[0][0] != h.nonce:
        raise ValueError("Fixture marker mismatch")


class DurableSettlement:
    def __init__(self, handle, clock):
        p = _pin(handle)
        # No schema initialization on reopen. A read-only marker check precedes
        # opening the pinned private fixture in mode=rw (never creates a DB).
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro", uri=True, timeout=BUSY_MS/1000)) as ro:
            _marker(ro, handle)
        _pin(handle)
        c = sqlite3.connect(p.as_uri()+"?mode=rw", uri=True, timeout=BUSY_MS/1000)
        try:
            _pin(handle); _marker(c, handle)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute(f"PRAGMA busy_timeout={BUSY_MS}")
            st = Storage.__new__(Storage)
            st.path, st._existing_identity = p, (handle.device, handle.inode, 1)
            st._local = threading.local()
            st._local.conn, st._local.pid = c, os.getpid()
            # Prevent Storage from opening another connection on a thread/fork.
            st._memory_owner = threading.get_ident()
            ac = Accounts.__new__(Accounts)
            ac.st, ac.clock = st, clock
            self.c, self.st, self.ac, self.handle = c, st, ac, handle
            self.pid, self.thread = os.getpid(), threading.get_ident()
        except BaseException:
            c.close()
            raise

    @classmethod
    def create(cls, clock):
        _gate()
        d = Path(tempfile.mkdtemp(prefix=PREFIX, dir="/tmp")).resolve(strict=True)
        p = d / "synthetic.sqlite"
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        st = Storage(p)
        nonce = "synthetic-" + uuid.uuid4().hex
        try:
            st.conn.executescript(ACCOUNT_SCHEMA + SCHEMA)
            st.conn.execute("INSERT INTO durable_fixture_marker VALUES(?)",(nonce,))
            st.conn.commit()
            f=p.lstat()
            handle=FixtureHandle(str(p),f.st_dev,f.st_ino,nonce)
        finally:
            st.close_current()
        return cls(handle, clock)

    def close(self):
        self.c.close()

    def _guard(self):
        if (os.getpid(),threading.get_ident()) != (self.pid,self.thread):
            raise ValueError("Use a fresh pinned fixture connection")
        _pin(self.handle); _marker(self.c,self.handle)
        dbs=self.c.execute("PRAGMA database_list").fetchall()
        if len(dbs)!=1 or tuple(dbs[0])!=(0,"main",self.handle.path):
            raise ValueError("Fixture database attachment rejected")

    @contextmanager
    def _tx(self):
        self._guard()
        self.c.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.c.commit()
        except BaseException:
            self.c.rollback()
            raise

    def _owner(self, token):
        self._guard()
        a=self.ac.session(token)
        if (a is None or a["kind"]!="web" or not a["email"].endswith("@example.invalid")
                or not self.st.is_personal_firm(a["firm_id"])):
            raise ValueError("Synthetic authenticated owner required")
        return a

    def quote(self, token):
        with self._tx():
            a=self._owner(token); now=self.ac.now()
            self.st.require_trial_payment_available(a["firm_id"], datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
            v=current_effective_version(self.c,_iso(now))
            if not v: raise ValueError("No current tariff")
            q=Quote("synthetic-q-"+uuid.uuid4().hex,a["id"],a["firm_id"],v["version"],
                    v["amount_minor"],v["policy_id"],v["effective_at"],now+QUOTE_TTL)
            self.c.execute("INSERT INTO durable_quotes VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                           (q.quote_id,q.account_id,q.firm_id,_digest(token),q.version,
                            q.amount_minor,q.policy_id,q.effective_at,q.expires_at))
            return q.display()

    def accept(self, token, echo, *, confirmed=False, fault=None):
        if confirmed is not True or type(echo) is not dict:
            raise ValueError("Explicit confirmation required")
        with self._tx():
            a=self._owner(token); now=self.ac.now()
            row=self.c.execute("SELECT * FROM durable_quotes WHERE quote_id=?",(echo.get("quote_id"),)).fetchone()
            if row is None or (row["account_id"],row["firm_id"],row["session_digest"]) != (
                    a["id"],a["firm_id"],_digest(token)):
                raise ValueError("Quote owner mismatch")
            q=Quote(*(row[k] for k in ("quote_id","account_id","firm_id","version","amount_minor",
                                      "policy_id","effective_at","expires_at")))
            if set(echo)!=set(q.display()) or any(type(echo[k]) is not type(v) or echo[k]!=v
                                                     for k,v in q.display().items()):
                raise ValueError("Quote echo mismatch")
            if row["order_id"]: return row["order_id"]
            self.st.require_trial_payment_available(a["firm_id"], datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
            v=current_effective_version(self.c,_iso(now))
            if (now>=q.expires_at or not v or (v["version"],v["amount_minor"],v["policy_id"],v["effective_at"])!=
                    (q.version,q.amount_minor,q.policy_id,q.effective_at)):
                raise ValueError("Stale offer")
            if (is_fixture_firm(self.c,q.firm_id) or self.st.payment_review_pending(q.firm_id)
                    or self.c.execute("SELECT 1 FROM payment_orders WHERE firm_id=? AND credited_until IS NULL "
                       "AND COALESCE(provider_status,'') NOT IN ('canceled','expired')",(q.firm_id,)).fetchone()):
                raise ValueError("Unresolved order")
            oid="synthetic-o-"+uuid.uuid4().hex
            consent=_digest(json.dumps([q.display(),q.account_id,q.firm_id,_digest(token),now],
                                       sort_keys=True,separators=(",",":")))
            self.c.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,"
                    "period_days,mode,save_method,method_fingerprint,created_at) VALUES(?,?,'tochka',?,?,'RUB',30,'manual',0,'',?)",
                    (oid,q.firm_id,SHOP,amount_text(q.amount_minor),_iso(now)))
            bind_new_selection(self.c,self.st.payment_order(oid),SyntheticTariffSelection(
                               q.version,q.amount_minor,q.policy_id,consent))
            self.c.execute("INSERT INTO durable_order_map(order_id,quote_id,account_id,firm_id,customer,merchant,business_ref,created_at,expires_at,consent_digest)"
                           "VALUES(?,?,?,?,?,?,?,?,?,?)",(oid,q.quote_id,q.account_id,q.firm_id,CUSTOMER,SHOP,oid,now,now+ORDER_TTL,consent))
            self.c.execute("UPDATE durable_quotes SET order_id=? WHERE quote_id=?",(oid,q.quote_id))
            if fault=="before-accept-commit": raise RuntimeError("Fixture crash")
        if fault=="after-accept-commit": raise RuntimeError("Fixture crash")
        return oid

    def _bound(self, token, oid):
        a=self._owner(token)
        m=self.c.execute("SELECT * FROM durable_order_map WHERE order_id=?",(oid,)).fetchone()
        if m is None or (m["account_id"],m["firm_id"])!=(a["id"],a["firm_id"]):
            raise ValueError("Order owner mismatch")
        o=self.st.payment_order(oid); v=snapshot(self.c,oid)
        q=self.c.execute("SELECT * FROM durable_quotes WHERE quote_id=?",(m["quote_id"],)).fetchone()
        if (not o or not v or not q or (m["customer"],m["merchant"],m["business_ref"])!=(CUSTOMER,SHOP,oid)
            or (q["order_id"],q["account_id"],q["firm_id"])!=(oid,a["id"],a["firm_id"])
            or (v["version"],v["amount_minor"],v["policy_id"],v["consent_digest"])!=(q["version"],q["amount_minor"],q["policy_id"],m["consent_digest"])
            or tuple(o[k] for k in ("firm_id","provider","shop_id","amount","currency","period_days","mode",
                                    "save_method","method_fingerprint","created_at"))!=(
                                    a["firm_id"],"tochka",SHOP,amount_text(v["amount_minor"]),"RUB",30,"manual",0,"",_iso(m["created_at"]))):
            raise ValueError("Canonical binding mismatch")
        return m,o,v

    def _reject_bridge_create(self):
        # A bridge fixture has a separate durable dispatch authority. Never
        # infer noncreation from the mock provider registry on that fixture.
        if self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='durable_create_attempt'").fetchone():
            raise ValueError("Bridge fixture requires durable create authority")

    def ensure_operation(self, token, oid, *, fault=None):
        # Create is a mocked independent commit keyed by immutable business_ref.
        # A retry looks up the prior operation before creating, even after expiry.
        with self._tx():
            m,o,v=self._bound(token,oid)
            self._reject_bridge_create()
            p=self.c.execute("SELECT * FROM durable_mock_create WHERE business_ref=?",(oid,)).fetchone()
            if p is None:
                self.st.require_trial_payment_available(m["firm_id"], datetime.fromtimestamp(self.ac.now(), timezone.utc).replace(tzinfo=None))
                if m["operation_id"] or o["provider_status"] is not None or self.ac.now()>=m["expires_at"]:
                    raise ValueError("Expired or missing prior provider operation")
                if fault=="before-provider-create": raise RuntimeError("Fixture crash")
                op="synthetic-operation-"+uuid.uuid4().hex
                self.c.execute("INSERT INTO durable_mock_create VALUES(?,?,?,?,?)",
                               (oid,op,CUSTOMER,SHOP,v["amount_minor"]))
            else: op=p["operation_id"]
        if fault=="after-provider-create": raise RuntimeError("Fixture crash")
        with self._tx():
            m,o,v=self._bound(token,oid)
            p=self.c.execute("SELECT * FROM durable_mock_create WHERE business_ref=?",(oid,)).fetchone()
            if (not p or tuple(p[k] for k in ("operation_id","customer","merchant","amount_minor"))!=
                    (op,CUSTOMER,SHOP,v["amount_minor"]) or m["operation_id"] not in (None,op)):
                raise ValueError("Provider order binding mismatch")
            self.c.execute("UPDATE durable_order_map SET operation_id=? WHERE order_id=?",(op,oid))
            if fault=="before-bind-commit": raise RuntimeError("Fixture crash")
        if fault=="after-bind-commit": raise RuntimeError("Fixture crash")
        return op

    def expire_uncreated(self, token, oid):
        """Release only an expired order for which fixture create never committed."""
        with self._tx():
            m,o,v=self._bound(token,oid)
            self._reject_bridge_create()
            if (self.ac.now()<m["expires_at"] or m["operation_id"] or o["provider_payment_id"]
                or o["provider_status"] not in (None,"expired")
                or self.c.execute("SELECT 1 FROM durable_mock_create WHERE business_ref=?",(oid,)).fetchone()):
                raise ValueError("Unresolved provider create")
            self.c.execute("UPDATE payment_orders SET provider_status='expired' WHERE order_id=?",(oid,))
        return "expired"

    def set_fixture_observation(self, proof, approval_id):
        """Test-only trusted registry population, never a request/HTTP input."""
        if type(proof) is not BankReadback or not _id(approval_id):
            raise ValueError("Synthetic typed bank evidence required")
        with self._tx():
            self.c.execute("INSERT INTO durable_mock_observation VALUES(?,?,?) ON CONFLICT(operation_id) "
               "DO UPDATE SET approval_id=excluded.approval_id,body=excluded.body",
               (proof.operation_id,approval_id,json.dumps(asdict(proof),sort_keys=True)))

    def set_fixture_receipt(self, proof):
        """Independent synthetic final receipt, not derived from financial status."""
        if type(proof) is not FiscalReadback: raise ValueError("Synthetic typed receipt required")
        with self._tx():
            self.c.execute("INSERT INTO durable_mock_receipt VALUES(?,?) ON CONFLICT(operation_id) "
                         "DO UPDATE SET body=excluded.body",(proof.operation_id,json.dumps(asdict(proof),sort_keys=True)))

    def reconcile(self, token, oid, *, fault=None):
        with self._tx():
            m,o,v=self._bound(token,oid); now=self.ac.now()
            op=m["operation_id"]
            if not op: return "pending-create"
            created=self.c.execute("SELECT * FROM durable_mock_create WHERE business_ref=?",(oid,)).fetchone()
            if not created or tuple(created[k] for k in ("operation_id","customer","merchant","amount_minor"))!=(
                    op,CUSTOMER,SHOP,v["amount_minor"]): raise ValueError("Provider binding changed")
            row=self.c.execute("SELECT * FROM durable_mock_observation WHERE operation_id=?",(op,)).fetchone()
            if not row: return "pending"
            p=BankReadback(**json.loads(row["body"])); approval=row["approval_id"]
            if (p.source!="synthetic-final-get" or (p.order_id,p.operation_id,p.customer,p.merchant,p.currency,p.method)!=
                (oid,op,CUSTOMER,SHOP,"RUB","sbp") or type(p.amount_minor) is not int or p.amount_minor!=v["amount_minor"]
                or not _id(p.payment_id) or p.payment_id==op or not _id(approval)
                or type(p.observed_at) is not int or not m["created_at"]<=p.observed_at<=now or now-p.observed_at>FRESH
                or p.status not in ("pending","canceled","approved","disputed") or type(p.paid) is not bool
                or type(p.disputed) is not bool or type(p.refunded_minor) is not int or not 0<=p.refunded_minor<=p.amount_minor
                or (p.status=="approved" and not p.paid)
                or (p.status in ("pending","canceled") and (p.paid or p.refunded_minor or p.disputed))
                or m["payment_id"] not in (None,p.payment_id) or m["approval_id"] not in (None,approval)
                or o["provider_payment_id"] not in (None,p.payment_id)):
                raise ValueError("Bank proof mismatch")
            rr=self.c.execute("SELECT body FROM durable_mock_receipt WHERE operation_id=?",(op,)).fetchone()
            receipt=FiscalReadback(**json.loads(rr["body"])) if rr else None
            receipt_ok=(receipt is not None and receipt.source=="synthetic-final-fiscal-get" and
                (receipt.order_id,receipt.operation_id,receipt.payment_id,receipt.currency)==(oid,op,p.payment_id,"RUB")
                and type(receipt.amount_minor) is int and receipt.amount_minor==p.amount_minor
                and _id(receipt.receipt_id) and receipt.status=="registered")
            refund=Decimal(p.refunded_minor)/100
            prior=Decimal(o["refunded_amount"])
            if refund<prior or (o["observed_at"] and _iso(p.observed_at)<o["observed_at"]):
                raise ValueError("Stale observation")
            status="review" if p.disputed or p.status=="disputed" or refund else p.status
            late=(status=="approved" and not o["credited_until"] and now>=m["expires_at"])
            if (o["provider_status"]=="review" or
                (o["provider_status"] in ("canceled","approved") and status!=o["provider_status"]) or
                late):
                status="review"
            if o["observed_at"]==_iso(p.observed_at) and (o["provider_status"]!=status or prior!=refund) and not (late and o["provider_status"]=="approved" and prior==refund):
                raise ValueError("Ambiguous observation time")
            self.c.execute("UPDATE durable_order_map SET payment_id=?,approval_id=? WHERE order_id=?",
                           (p.payment_id,approval,oid))
            self.c.execute("UPDATE payment_orders SET provider_payment_id=?,provider_status=?,refunded_amount=?,observed_at=? WHERE order_id=?",
                           (p.payment_id,status,f"{refund:.2f}",_iso(p.observed_at),oid))
            if status=="review":
                if o["provider_status"]!="review" or refund>prior:
                    self.c.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(order_id) DO UPDATE SET refunded_amount=excluded.refunded_amount,updated_at=excluded.updated_at,"
                    "resolved_at=NULL,resolution_note=NULL",(oid,m["firm_id"],f"{refund:.2f}",_iso(now),_iso(now)))
                return "review"
            if status!="approved": return status
            if o["credited_until"]:
                # Durable association must still be internally consistent.
                ledger=self.c.execute("SELECT * FROM payments WHERE provider='tochka' AND ext_id=?",(p.payment_id,)).fetchone()
                if (not m["receipt_id"] or not ledger or tuple(ledger[k] for k in ("firm_id","amount","period_days","new_paid_until"))!=
                        (m["firm_id"],o["amount"],30,o["credited_until"])):
                    raise ValueError("Credited association mismatch")
                if receipt_ok and receipt.receipt_id!=m["receipt_id"]:
                    raise ValueError("Receipt identity changed")
                return "already-credited"
            if not receipt_ok: return "awaiting-fiscal"
            if self.st.payment_review_pending(m["firm_id"]): return "review"
            if self.c.execute("SELECT 1 FROM payments WHERE provider='tochka' AND ext_id=?",(p.payment_id,)).fetchone():
                raise ValueError("External ledger replay")
            self.c.execute("UPDATE durable_order_map SET receipt_id=? WHERE order_id=?",(receipt.receipt_id,oid))
            until=self.st._record_payment_locked(m["firm_id"],"tochka",p.payment_id,o["amount"],30)
            self.c.execute("UPDATE payment_orders SET credited_until=? WHERE order_id=?",(until,oid))
            if fault=="before-settlement-commit": raise RuntimeError("Fixture crash")
        if fault=="after-settlement-commit": raise RuntimeError("Fixture crash")
        return "credited"
