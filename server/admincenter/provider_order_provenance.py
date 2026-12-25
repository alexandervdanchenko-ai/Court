"""Additive canonical order identity journal, synthetic fixture only.

No route, transport, receipt authorization, new provider integration, payment
or entitlement write. Historical orders remain unbound and unclassified.
"""
from dataclasses import dataclass
from contextlib import contextmanager
import os
import re
from .versioned_tariff import (LEGACY_MINOR, amount_text, snapshot as tariff_snapshot,
                              verify_existing_selection, bind_new_selection)

_ID = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\Z",re.ASCII)
_PROVIDERS = ("tochka","yookassa")
_LEGACY_POLICY = "synthetic-legacy-fixed"
_FIELDS = ("order_id","firm_id","provider","shop_id","amount","currency",
           "period_days","mode","save_method","method_fingerprint","created_at")
_SCHEMA = {
"synthetic_provider_orders": """
CREATE TABLE IF NOT EXISTS synthetic_provider_orders(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES payment_orders(order_id),
 intent_id TEXT NOT NULL, firm_id INTEGER NOT NULL REFERENCES firms(id),
 provider TEXT NOT NULL CHECK(provider IN ('yookassa','tochka')), merchant TEXT NOT NULL,
 amount_minor INTEGER NOT NULL CHECK(typeof(amount_minor)='integer' AND amount_minor>0),
 version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version>=0),
 policy TEXT NOT NULL, predecessor TEXT UNIQUE REFERENCES synthetic_provider_orders(order_id),
 created_at TEXT NOT NULL, consent_id TEXT NOT NULL UNIQUE,
 CHECK(predecessor IS NULL OR predecessor<>order_id)
)""",
"synthetic_provider_identity": """
CREATE TABLE IF NOT EXISTS synthetic_provider_identity(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES synthetic_provider_orders(order_id),
 provider TEXT NOT NULL, merchant TEXT NOT NULL, payment_id TEXT NOT NULL, operation_id TEXT NOT NULL,
 UNIQUE(provider,merchant,payment_id), UNIQUE(provider,merchant,operation_id)
)""",
"synthetic_provider_journal": """
CREATE TABLE IF NOT EXISTS synthetic_provider_journal(
 event_id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL REFERENCES synthetic_provider_identity(order_id),
 state TEXT NOT NULL CHECK(state IN ('pending','canceled','paid-unverified','review')),
 observed_at TEXT NOT NULL, raw_state TEXT NOT NULL, paid INTEGER NOT NULL,
 refunded_minor INTEGER NOT NULL CHECK(typeof(refunded_minor)='integer' AND refunded_minor>=0)
)""",
"synthetic_provider_intent_idx": """
CREATE INDEX IF NOT EXISTS synthetic_provider_intent_idx ON synthetic_provider_orders(firm_id,intent_id)""",
"synthetic_provider_journal_idx": """
CREATE INDEX IF NOT EXISTS synthetic_provider_journal_idx ON synthetic_provider_journal(order_id,observed_at)""",
# Legacy SQL INSERT OR REPLACE could bypass implicit delete trigger. Guard
# exact canonical identity plus collision against bound payment ID (which
# these fixtures intentionally never populate).
"synthetic_provider_bound_no_update": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_bound_no_update BEFORE UPDATE ON payment_orders
WHEN EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE order_id=OLD.order_id)
BEGIN SELECT RAISE(ABORT,'synthetic provider order immutable'); END""",
"synthetic_provider_bound_no_delete": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_bound_no_delete BEFORE DELETE ON payment_orders
WHEN EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE order_id=OLD.order_id)
BEGIN SELECT RAISE(ABORT,'synthetic provider order immutable'); END""",
"synthetic_provider_bound_no_replace": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_bound_no_replace BEFORE INSERT ON payment_orders
WHEN EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE order_id=NEW.order_id)
BEGIN SELECT RAISE(ABORT,'synthetic provider order immutable'); END""",
"synthetic_provider_order_validate": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_order_validate BEFORE INSERT ON synthetic_provider_orders
WHEN EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE order_id=NEW.order_id OR consent_id=NEW.consent_id OR predecessor=NEW.predecessor)
 OR (NEW.version=0 AND (NEW.amount_minor!=200000 OR NEW.policy!='synthetic-legacy-fixed'
      OR EXISTS(SELECT 1 FROM payment_order_tariff_snapshots WHERE order_id=NEW.order_id)))
 OR (NEW.version>0 AND NOT EXISTS(SELECT 1 FROM valid_versioned_order_tariffs v
      WHERE v.order_id=NEW.order_id AND v.version=NEW.version AND v.amount_minor=NEW.amount_minor AND v.policy_id=NEW.policy))
 OR NOT EXISTS(SELECT 1 FROM payment_orders o WHERE o.order_id=NEW.order_id AND o.firm_id=NEW.firm_id
 AND o.provider=NEW.provider AND o.shop_id=NEW.merchant AND o.amount=printf('%d.%02d',NEW.amount_minor/100,NEW.amount_minor%100)
 AND o.currency='RUB' AND o.period_days=30 AND o.mode='manual' AND o.save_method=0 AND o.method_fingerprint=''
 AND o.created_at=NEW.created_at AND o.provider_payment_id IS NULL AND o.credited_until IS NULL
 AND o.provider_status IS NULL AND o.refunded_amount='0.00')
BEGIN SELECT RAISE(ABORT,'invalid synthetic provider order'); END""",
"synthetic_provider_identity_validate": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_identity_validate BEFORE INSERT ON synthetic_provider_identity
WHEN EXISTS(SELECT 1 FROM synthetic_provider_identity WHERE order_id=NEW.order_id OR
 (provider=NEW.provider AND merchant=NEW.merchant AND (payment_id=NEW.payment_id OR operation_id=NEW.operation_id)))
 OR NOT EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE order_id=NEW.order_id AND provider=NEW.provider AND merchant=NEW.merchant)
BEGIN SELECT RAISE(ABORT,'invalid or duplicate provider identity'); END""",
"synthetic_provider_event_validate": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_event_validate BEFORE INSERT ON synthetic_provider_journal
WHEN EXISTS(SELECT 1 FROM synthetic_provider_journal WHERE event_id=NEW.event_id)
 OR NOT EXISTS(SELECT 1 FROM synthetic_provider_identity WHERE order_id=NEW.order_id)
BEGIN SELECT RAISE(ABORT,'invalid or duplicate provider event'); END""",
# Do not allow direct manually-recorded payment for a known fixture ID;
# canonical payments has no merchant column, so deny the whole matching
# provider/ID namespace rather than guessing merchant.
"synthetic_provider_no_credit": """
CREATE TRIGGER IF NOT EXISTS synthetic_provider_no_credit BEFORE INSERT ON payments
WHEN EXISTS(SELECT 1 FROM synthetic_provider_identity WHERE provider=NEW.provider AND payment_id=NEW.ext_id)
 OR EXISTS(SELECT 1 FROM synthetic_provider_orders WHERE firm_id=NEW.firm_id)
BEGIN SELECT RAISE(ABORT,'synthetic provider payment cannot credit'); END""",
}
for table in ("synthetic_provider_orders","synthetic_provider_identity","synthetic_provider_journal"):
    for action in ("UPDATE","DELETE"):
        name=f"{table}_no_{action.lower()}"
        _SCHEMA[name]=f"CREATE TRIGGER IF NOT EXISTS {name} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'append only synthetic journal'); END"


def enabled():
    return (os.environ.get("COURTMON_LICENSE_MODE")=="development" and
            os.environ.get("PAYMENT_PROVIDER_PROVENANCE_SYNTHETIC")=="1")


def _sql(s):
    return " ".join(s.replace("IF NOT EXISTS ","").split()).rstrip(";")


def install_schema(conn):
    """Call within Storage's startup transaction; no backfill or inferred provenance."""
    if not conn.in_transaction:
        raise RuntimeError("provider journal needs startup transaction")
    names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'synthetic_provider_%'")}
    if not names and not enabled():
        return
    if names and names!=set(_SCHEMA):
        raise RuntimeError("Incomplete or unexpected synthetic provider schema")
    for name,sql in _SCHEMA.items():
        if not names:
            conn.execute(sql)
        found=conn.execute("SELECT sql FROM sqlite_master WHERE name=?",(name,)).fetchone()
        if not found or _sql(found[0])!=_sql(sql):
            raise RuntimeError("Malformed synthetic provider schema")
    # A fixture DB may never become a production DB by changing the mode.
    if os.environ.get("COURTMON_LICENSE_MODE")=="production" and conn.execute("SELECT 1 FROM synthetic_provider_orders LIMIT 1").fetchone():
        raise RuntimeError("Synthetic provider data forbidden in production")


def _installed(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='synthetic_provider_orders'").fetchone() is not None


def is_bound(conn, order_id):
    return _installed(conn) and conn.execute("SELECT 1 FROM synthetic_provider_orders WHERE order_id=?",(order_id,)).fetchone() is not None


def is_fixture_firm(conn, firm_id):
    return _installed(conn) and conn.execute("SELECT 1 FROM synthetic_provider_orders WHERE firm_id=?",(firm_id,)).fetchone() is not None


@dataclass(frozen=True)
class SyntheticOrder:
    order_id: str
    intent_id: str
    firm_id: int
    provider: str
    merchant: str
    amount_minor: int
    policy: str
    consent_id: str
    predecessor: str | None = None
    tariff_selection: object = None
    # Deliberately no phone, recurrence or auto-payment interface.
    channel: str = "pc"
    method: str = "sbp"
    test: bool = True


@dataclass(frozen=True)
class SyntheticReadback:
    order: SyntheticOrder
    event_id: str
    payment_id: str
    operation_id: str
    state: str
    paid: bool
    final_get: bool
    observed_at: str
    refunded_minor: int = 0


def _id(value):
    return isinstance(value,str) and _ID.fullmatch(value) is not None


def _time(value):
    from datetime import datetime
    if not isinstance(value,str) or datetime.strptime(value,"%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")!=value:
        raise ValueError("invalid synthetic timestamp")
    return value


class ProviderJournal:
    def __init__(self, storage):
        self.st=storage
        self._guard()
        # Validate exact schema again in a transaction, including if first call
        # follows a new enabled Storage instance.
        with self._tx() as c:
            install_schema(c)

    def _guard(self):
        if not enabled() or self.st._existing_identity is not None:
            raise ValueError("synthetic provider journal disabled")

    @contextmanager
    def _tx(self):
        self._guard()
        c=self.st.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise

    def _validate(self,c,s):
        from .versioned_tariff import SyntheticTariffSelection
        if (type(s) is not SyntheticOrder or s.provider not in _PROVIDERS
            or any(not _id(v) for v in (s.order_id,s.intent_id,s.merchant,s.policy,s.consent_id))
            or s.predecessor is not None and not _id(s.predecessor)
            or type(s.firm_id) is not int or type(s.amount_minor) is not int or s.amount_minor<=0
            or s.channel!="pc" or s.method!="sbp" or s.test is not True):
            raise ValueError("malformed synthetic order")
        # Only deliberately registered, impossible-to-deliver fixture accounts.
        row=c.execute("SELECT email FROM personal_accounts WHERE firm_id=?",(s.firm_id,)).fetchone()
        if not row or not row[0].endswith("@example.invalid"):
            raise ValueError("synthetic account required")
        t=s.tariff_selection
        if t is None:
            if (s.amount_minor,s.policy)!=(LEGACY_MINOR,_LEGACY_POLICY):
                raise ValueError("legacy amount/policy fixed")
            return 0
        if type(t) is not SyntheticTariffSelection or (s.amount_minor,s.policy)!=(t.amount_minor,t.policy_id):
            raise ValueError("synthetic tariff mismatch")
        return t.version

    def _state(self,c,order_id):
        # A contradiction is absorbing, not overwritten by later retries.
        if c.execute("SELECT 1 FROM synthetic_provider_journal WHERE order_id=? AND state='review'",(order_id,)).fetchone():
            return "review"
        terminal=c.execute("SELECT state FROM synthetic_provider_journal WHERE order_id=? AND state!='pending' ORDER BY observed_at DESC LIMIT 1",(order_id,)).fetchone()
        return terminal[0] if terminal else "pending"

    def _record(self,c,s,version):
        row=c.execute("SELECT * FROM synthetic_provider_orders WHERE order_id=?",(s.order_id,)).fetchone()
        if not row:
            return None
        if tuple(row[k] for k in ("intent_id","firm_id","provider","merchant","amount_minor","version","policy","predecessor","consent_id")) != (
                s.intent_id,s.firm_id,s.provider,s.merchant,s.amount_minor,version,s.policy,s.predecessor,s.consent_id):
            raise ValueError("order snapshot already frozen")
        canonical=self.st.payment_order(s.order_id)
        if not canonical or tuple(canonical[k] for k in _FIELDS)!=(s.order_id,s.firm_id,s.provider,s.merchant,amount_text(s.amount_minor),"RUB",30,"manual",0,"",row["created_at"]):
            raise ValueError("canonical snapshot mismatch")
        if (canonical["provider_payment_id"] is not None or canonical["credited_until"] is not None
                or canonical["provider_status"] is not None or canonical["refunded_amount"]!="0.00"):
            raise ValueError("unexpected canonical payment state")
        verify_existing_selection(c,s.order_id,s.tariff_selection)
        return row

    def create(self,s,*,accepted_at,confirmed=False):
        with self._tx() as c:
            version=self._validate(c,s)
            _time(accepted_at)
            if confirmed is not True:
                raise ValueError("explicit synthetic consent required")
            old=self._record(c,s,version)
            if old:
                if old["created_at"]!=accepted_at:
                    raise ValueError("order creation time is frozen")
                return "same-order"
            if self.st.payment_order(s.order_id):
                raise ValueError("cannot bind historical order")
            if version==0 and c.execute("SELECT 1 FROM tariff_price_versions WHERE effective_at<=? LIMIT 1",(accepted_at,)).fetchone():
                raise ValueError("legacy amount is no longer current")
            if self.st.payment_review_pending(s.firm_id) or c.execute("""
              SELECT 1 FROM payment_orders o WHERE firm_id=? AND credited_until IS NULL
              AND (provider_status IS NULL OR provider_status!='canceled')
              AND NOT EXISTS(SELECT 1 FROM synthetic_provider_orders p WHERE p.order_id=o.order_id) LIMIT 1
              """,(s.firm_id,)).fetchone():
                raise ValueError("unresolved historical order or refund review")
            existing=c.execute("SELECT * FROM synthetic_provider_orders WHERE firm_id=?",(s.firm_id,)).fetchall()
            # This phase has NO settlement evidence/credit authority. Any prior
            # paid-unverified/review blocks another attempt even after restart.
            if any(self._state(c,r["order_id"]) in ("paid-unverified","review") for r in existing):
                raise ValueError("requires reconciliation review")
            if any(self._state(c,r["order_id"])=="pending" for r in existing):
                raise ValueError("unresolved original QR")
            previous=[r for r in existing if r["intent_id"]==s.intent_id]
            if previous:
                prior=next((r for r in previous if r["order_id"]==s.predecessor),None)
                if (not prior or self._state(c,prior["order_id"])!="canceled"
                    or prior["provider"]==s.provider or prior["amount_minor"]!=s.amount_minor
                    or prior["version"]!=version or prior["policy"]!=s.policy
                    or any(r["predecessor"]==s.predecessor for r in previous)
                    or accepted_at<c.execute("SELECT MAX(observed_at) FROM synthetic_provider_journal WHERE order_id=?",(prior["order_id"],)).fetchone()[0]):
                    raise ValueError("switch requires final original cancellation and fresh order")
            elif s.predecessor is not None or existing:
                # Single renewal intent for this fixture. No new period before
                # a separate real credit authority exists.
                raise ValueError("unknown predecessor or unresolved renewal intent")
            c.execute("""INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,save_method,method_fingerprint,created_at)
                         VALUES(?,?,?,?,?,'RUB',30,'manual',0,'',?)""",
                      (s.order_id,s.firm_id,s.provider,s.merchant,amount_text(s.amount_minor),accepted_at))
            if version:
                bind_new_selection(c,self.st.payment_order(s.order_id),s.tariff_selection)
            c.execute("INSERT INTO synthetic_provider_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",(
                s.order_id,s.intent_id,s.firm_id,s.provider,s.merchant,s.amount_minor,version,s.policy,s.predecessor,accepted_at,s.consent_id))
            self._record(c,s,version)
            return "created"

    def observe(self,r):
        with self._tx() as c:
            if type(r) is not SyntheticReadback:
                raise ValueError("fixture readback required")
            s=r.order; version=self._validate(c,s); order=self._record(c,s,version)
            if (not order or not all(_id(v) for v in (r.event_id,r.payment_id,r.operation_id))
                or r.final_get is not True or r.state not in ("pending","canceled","succeeded")
                or (s.provider=="yookassa" and r.operation_id!=r.payment_id)
                or (s.provider=="tochka" and r.operation_id==r.payment_id)
                or type(r.refunded_minor) is not int or not 0<=r.refunded_minor<=s.amount_minor
                or (r.state=="succeeded" and r.paid is not True)
                or (r.state!="succeeded" and (r.paid is not False or r.refunded_minor!=0))
                or _time(r.observed_at)<order["created_at"]):
                raise ValueError("malformed synthetic readback")
            identity=c.execute("SELECT * FROM synthetic_provider_identity WHERE order_id=?",(s.order_id,)).fetchone()
            expected=(s.order_id,s.provider,s.merchant,r.payment_id,r.operation_id)
            if identity and tuple(identity)!=expected:
                raise ValueError("conflicting payment/operation ID")
            event=c.execute("SELECT * FROM synthetic_provider_journal WHERE event_id=?",(r.event_id,)).fetchone()
            if event:
                if (not identity or tuple(event[k] for k in ("order_id","observed_at","raw_state","paid","refunded_minor")) !=
                        (s.order_id,r.observed_at,r.state,int(r.paid),r.refunded_minor)):
                    raise ValueError("conflicting event replay")
                return self._state(c,s.order_id)
            prior=self._state(c,s.order_id)
            target=("review" if r.refunded_minor or (prior=="canceled" and r.state=="succeeded")
                    else "paid-unverified" if r.state=="succeeded" else r.state)
            if prior=="review":target="review"
            if prior=="paid-unverified" and target not in ("paid-unverified","review"):
                raise ValueError("terminal regression")
            if prior=="canceled" and target not in ("canceled","review"):
                raise ValueError("terminal regression")
            last=c.execute("SELECT MAX(observed_at) FROM synthetic_provider_journal WHERE order_id=?",(s.order_id,)).fetchone()[0]
            if last is not None and r.observed_at<=last:
                raise ValueError("stale or ambiguous observation")
            if not identity:
                c.execute("INSERT INTO synthetic_provider_identity VALUES(?,?,?,?,?)",expected)
            c.execute("INSERT INTO synthetic_provider_journal VALUES(?,?,?,?,?,?,?)",(r.event_id,s.order_id,target,r.observed_at,r.state,int(r.paid),r.refunded_minor))
            return target
