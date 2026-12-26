"""Canonical 30-day settlement transaction rehearsal: FICTIONAL FIXTURE ONLY.

Models separate authenticated bank and fiscal evidence, but neither caller
object authenticates a real service or proves a real receipt. No provider
transport, production migration, route, credentials, refund, or actual
entitlement authority. The hard fixture gate forbids an actual merchant or
production database; real fiscal semantics and authority require review.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json
import re
import sqlite3

from . import tochka_contract as TC
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from .versioned_tariff import amount_text

EVIDENCE = "tochka_settlement_rehearsal_evidence"
_FIXTURE_CUSTOMER = "Fict00001"
_FIXTURE_MERCHANT = "200000000009991"
_BANK_SOURCE = "fictional-independent-bank-get"
_FISCAL_SOURCE = "fictional-independent-fiscal-registry"
_RECEIPT = re.compile(r"fixture-receipt-[A-Za-z0-9_-]{1,100}", re.ASCII)


class SettlementError(ValueError):
    """Fixed codes, never raw evidence, email, receipt or link."""


_SCHEMA = {
EVIDENCE: f"""
CREATE TABLE IF NOT EXISTS {EVIDENCE}(
 order_id TEXT PRIMARY KEY NOT NULL REFERENCES {R.ATTEMPT}(order_id),
 firm_id INTEGER NOT NULL REFERENCES firms(id),
 request_digest TEXT NOT NULL UNIQUE,
 operation_id TEXT NOT NULL UNIQUE,
 payment_id TEXT NOT NULL UNIQUE,
 transaction_id TEXT NOT NULL UNIQUE,
 approval_id TEXT NOT NULL UNIQUE,
 receipt_reference TEXT NOT NULL UNIQUE,
 financial_binding TEXT NOT NULL UNIQUE,
 fiscal_digest TEXT NOT NULL UNIQUE,
 ledger_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
 credited_until TEXT NOT NULL,
 settled_at INTEGER NOT NULL CHECK(typeof(settled_at)='integer' AND settled_at>=0),
 CHECK(length(request_digest)=64 AND length(financial_binding)=64 AND length(fiscal_digest)=64)
)""",
"tochka_settlement_rehearsal_insert": f"""
CREATE TRIGGER IF NOT EXISTS tochka_settlement_rehearsal_insert BEFORE INSERT ON {EVIDENCE}
WHEN EXISTS(SELECT 1 FROM {EVIDENCE} WHERE order_id=NEW.order_id
 OR operation_id=NEW.operation_id OR payment_id=NEW.payment_id
 OR transaction_id=NEW.transaction_id OR approval_id=NEW.approval_id
 OR receipt_reference=NEW.receipt_reference OR ledger_id=NEW.ledger_id)
 OR NOT EXISTS(SELECT 1 FROM {R.ATTEMPT} a JOIN payment_orders o ON o.order_id=a.order_id
 JOIN payments p ON p.id=NEW.ledger_id WHERE a.order_id=NEW.order_id
 AND a.request_digest=NEW.request_digest AND a.phase='operation_bound'
 AND a.operation_id=NEW.operation_id AND o.provider='tochka' AND o.mode='manual'
 AND o.firm_id=NEW.firm_id AND o.provider_payment_id=NEW.payment_id
 AND o.credited_until=NEW.credited_until AND o.refunded_amount='0.00'
 AND p.provider='tochka' AND p.ext_id=NEW.payment_id AND p.firm_id=o.firm_id
 AND p.amount=o.amount AND p.period_days=30 AND p.new_paid_until=o.credited_until)
BEGIN SELECT RAISE(ABORT,'invalid fixture settlement'); END""",
"tochka_settlement_rehearsal_no_update": f"""
CREATE TRIGGER IF NOT EXISTS tochka_settlement_rehearsal_no_update BEFORE UPDATE ON {EVIDENCE}
BEGIN SELECT RAISE(ABORT,'immutable fixture settlement'); END""",
"tochka_settlement_rehearsal_no_delete": f"""
CREATE TRIGGER IF NOT EXISTS tochka_settlement_rehearsal_no_delete BEFORE DELETE ON {EVIDENCE}
BEGIN SELECT RAISE(ABORT,'immutable fixture settlement'); END""",
}


@dataclass(frozen=True)
class FixtureFinancial:
    """Raw fictional authenticated GET analogue, never real authentication."""
    raw: bytes = field(repr=False)
    observed_at: int
    source: str = _BANK_SOURCE


@dataclass(frozen=True)
class FixtureFiscal:
    """Independent fictional receipt registry analogue, not bank wire schema."""
    receipt_reference: str
    payment_binding: str
    amount_minor: int
    policy_id: str
    policy_evidence_digest: str
    tax_system: str
    vat_type: str
    payment_object: str
    payment_method: str
    observed_at: int
    currency: str = "RUB"
    method: str = "sbp"
    result: str = "fixture_registered"
    source: str = _FISCAL_SOURCE


@dataclass(frozen=True)
class FixtureOutcome:
    state: str
    credited_until: str = ""


def _gate(c, fixture):
    if fixture is not True:
        raise SettlementError("fixture_required")
    R._basic_connection(c)
    R._assert_schema(c,R._SCHEMA)
    rows=c.execute("PRAGMA database_list").fetchall()
    if len(rows)!=1 or rows[0][1]!="main" or not rows[0][2]:
        raise SettlementError("fixture_required")
    p=Path(rows[0][2])
    if not (p.parent.parent==Path("/tmp")
            and p.parent.name.startswith("cm-reservation-test-")
            and p.name=="canonical.sqlite"):
        raise SettlementError("fixture_required")
    try:
        if p!=p.resolve(strict=True) or not p.is_file():
            raise SettlementError("fixture_required")
    except (OSError,RuntimeError):
        raise SettlementError("fixture_required") from None


def install_fixture_schema(c, *, fixture=False):
    """Explicit test migration only; never invoked at app startup."""
    _gate(c,fixture)
    if not c.in_transaction:
        raise SettlementError("fixture_transaction_required")
    for sql in _SCHEMA.values():
        c.execute(sql)
    R._assert_schema(c,_SCHEMA)


def _moment(now):
    if type(now) is not int or not 0<=now<=253402300799:
        raise SettlementError("invalid_fixture_time")
    try:
        return datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None)
    except (ValueError,OverflowError,OSError):
        raise SettlementError("invalid_fixture_time") from None


def _iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _stamp(value):
    try:
        return TC._utc_time(value).timestamp()
    except (ValueError,OverflowError,OSError):
        raise SettlementError("invalid_fixture_payment_time") from None


def _fiscal_digest(f):
    fields=(f.receipt_reference,f.payment_binding,f.amount_minor,f.policy_id,
            f.policy_evidence_digest,f.tax_system,f.vat_type,f.payment_object,
            f.payment_method,f.currency,f.method,f.result,f.source)
    return hashlib.sha256(json.dumps(fields,ensure_ascii=True,separators=(",",":")).encode("ascii")).hexdigest()


class SettlementRehearsal:
    """Exercises exact canonical rows in isolated SQLite, not actual settlement."""
    def __init__(self,c,*,fixture=False):
        _gate(c,fixture)
        try:
            R._assert_schema(c,_SCHEMA)
        except R.ReservationError:
            raise SettlementError("fixture_schema_required") from None
        self.c=c
        self.r=R.PurchaseReservations(c)

    def _bind(self,prepared):
        if (type(prepared) is not P.PreparedCreate
                or prepared.order.customer_code!=_FIXTURE_CUSTOMER
                or prepared.order.merchant_id!=_FIXTURE_MERCHANT
                or not prepared.order.receipt_email.endswith("@example.invalid")
                or prepared.policy.payment_link_origins!=("https://pay.example.invalid",)):
            raise SettlementError("fixture_order_required")
        a,o=self.r._bound(prepared)
        attempt=self.r._attempt(a["order_id"])
        if attempt is None or attempt["phase"]!="operation_bound":
            raise SettlementError("fixture_operation_not_bound")
        return a,o,attempt

    def _financial(self,a,attempt,prepared,f,now):
        if (type(f) is not FixtureFinancial or f.source!=_BANK_SOURCE
                or type(f.raw) is not bytes or not 1<=len(f.raw)<=TC.MAX_JSON
                or type(f.observed_at) is not int or not a["accepted_at"]<=f.observed_at<=now):
            raise SettlementError("fixture_financial_required")
        observation=P.observe_known_operation(self.r._view(attempt),prepared,f.raw)
        if observation.status!="sbp_approved_candidate" or observation.candidate is None:
            raise SettlementError("fixture_payment_unconfirmed")
        b=observation.candidate
        created,paid,approved=(_stamp(t) for t in (b.created_at,b.paid_at,b.approval_at))
        if not (attempt["claimed_at"]<=created<=min(paid,approved)
                and max(paid,approved)<=f.observed_at<=now):
            raise SettlementError("invalid_fixture_payment_time")
        return b,max(paid,approved)

    def _fiscal(self,b,paid,prepared,f,now):
        p=prepared.policy
        if (type(f) is not FixtureFiscal or f.source!=_FISCAL_SOURCE
                or f.result!="fixture_registered" or not isinstance(f.receipt_reference,str)
                or not _RECEIPT.fullmatch(f.receipt_reference)
                or f.receipt_reference in (b.payment_id,b.transaction_id,b.approval_id,b.expected.operation_id)
                or f.payment_binding!=b.receipt_binding()
                or type(f.amount_minor) is not int or f.amount_minor!=prepared.order.amount_minor
                or (f.currency,f.method)!=("RUB","sbp")
                or (f.policy_id,f.policy_evidence_digest,f.tax_system,f.vat_type,
                    f.payment_object,f.payment_method)!=(p.policy_id,p.evidence_digest,p.tax_system,p.vat_type,
                                                        p.payment_object,p.payment_method)
                or type(f.observed_at) is not int or not paid<=f.observed_at<=now):
            raise SettlementError("fixture_fiscal_unconfirmed")
        return _fiscal_digest(f)

    def reconcile_fixture(self, prepared, financial, fiscal, now):
        """One synthetic canonical payment+order+entitlement commit; no refund."""
        moment=_moment(now)
        with self.r._tx():
            _gate(self.c,True)
            R._assert_schema(self.c,_SCHEMA)
            a,o,attempt=self._bind(prepared)
            b,paid=self._financial(a,attempt,prepared,financial,now)
            fiscal_hash=self._fiscal(b,paid,prepared,fiscal,now)
            binding=b.receipt_binding()
            prior=self.c.execute(f"SELECT * FROM {EVIDENCE} WHERE order_id=?",(a["order_id"],)).fetchone()
            evid=(a["firm_id"],a["request_digest"],b.expected.operation_id,b.payment_id,
                  b.transaction_id,b.approval_id,fiscal.receipt_reference,binding,fiscal_hash)
            if prior is not None:
                saved=tuple(prior[k] for k in ("firm_id","request_digest","operation_id","payment_id",
                           "transaction_id","approval_id","receipt_reference","financial_binding","fiscal_digest"))
                ledger=self.c.execute("SELECT * FROM payments WHERE id=?",(prior["ledger_id"],)).fetchone()
                if (saved!=evid or ledger is None
                        or (ledger["firm_id"],ledger["provider"],ledger["ext_id"],ledger["amount"],ledger["period_days"],
                            ledger["new_paid_until"])!=(a["firm_id"],"tochka",b.payment_id,o["amount"],30,prior["credited_until"])
                        or (o["provider_payment_id"],o["credited_until"])!=(b.payment_id,prior["credited_until"])):
                    raise SettlementError("fixture_settlement_mismatch")
                return FixtureOutcome("settled_replay",prior["credited_until"])
            # New credit is forbidden for complimentary/blocked owners, on
            # refund/review holds, or when any preexisting payment evidence exists.
            self.r._admit_firm(a)
            if (o["provider_payment_id"] is not None or o["provider_status"] is not None
                    or o["credited_until"] is not None or o["refunded_amount"]!="0.00"
                    or self.c.execute("SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL",
                                      (a["firm_id"],)).fetchone()):
                raise SettlementError("fixture_order_not_settleable")
            if self.c.execute(f"""SELECT 1 FROM {EVIDENCE} WHERE operation_id=? OR payment_id=? OR transaction_id=?
                OR approval_id=? OR receipt_reference=? OR financial_binding=? OR fiscal_digest=?""",
                (b.expected.operation_id,b.payment_id,b.transaction_id,b.approval_id,fiscal.receipt_reference,binding,fiscal_hash)).fetchone():
                raise SettlementError("fixture_evidence_collision")
            if self.c.execute("SELECT 1 FROM payments WHERE provider='tochka' AND ext_id=?",(b.payment_id,)).fetchone():
                raise SettlementError("fixture_evidence_collision")
            account=self.c.execute("SELECT created_at,trial_until FROM personal_accounts WHERE id=?",(a["account_id"],)).fetchone()
            if (account is None or type(account["created_at"]) is not int or type(account["trial_until"]) is not int
                    or account["created_at"]<0 or account["trial_until"]!=account["created_at"]+7*86400
                    or now<account["created_at"]):
                raise SettlementError("fixture_registration_invalid")
            firm=self.c.execute("SELECT paid_until FROM firms WHERE id=?",(a["firm_id"],)).fetchone()
            prior_payment=self.c.execute("SELECT 1 FROM payments WHERE firm_id=? LIMIT 1",(a["firm_id"],)).fetchone()
            end=moment
            if prior_payment is not None:
                try:
                    old=datetime.strptime(firm["paid_until"],"%Y-%m-%d %H:%M:%S")
                    if _iso(old)!=firm["paid_until"]:
                        raise ValueError()
                except (TypeError,ValueError):
                    raise SettlementError("fixture_prior_term_invalid") from None
                end=max(moment,old)
            try:
                until=_iso(end+timedelta(days=30))
            except OverflowError:
                raise SettlementError("invalid_fixture_time") from None
            ledger=self.c.execute("""INSERT INTO payments(firm_id,provider,ext_id,amount,
                period_days,received_at,new_paid_until) VALUES(?,'tochka',?,?,30,?,?)""",
                (a["firm_id"],b.payment_id,amount_text(a["amount_minor"]),_iso(moment),until)).lastrowid
            changed=self.c.execute("""UPDATE payment_orders SET provider_payment_id=?,provider_status='succeeded',
                credited_until=?,observed_at=? WHERE order_id=? AND provider_payment_id IS NULL
                AND credited_until IS NULL AND provider_status IS NULL AND refunded_amount='0.00'""",
                (b.payment_id,until,_iso(moment),a["order_id"])).rowcount
            if changed!=1:
                raise SettlementError("fixture_order_changed")
            changed=self.c.execute("UPDATE firms SET paid_until=? WHERE id=? AND status='active'",
                                   (until,a["firm_id"])).rowcount
            if changed!=1:
                raise SettlementError("fixture_firm_changed")
            self.c.execute(f"""INSERT INTO {EVIDENCE}(order_id,firm_id,request_digest,operation_id,
                payment_id,transaction_id,approval_id,receipt_reference,financial_binding,fiscal_digest,
                ledger_id,credited_until,settled_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (a["order_id"],*evid,ledger,until,now))
            return FixtureOutcome("settled_fixture",until)
