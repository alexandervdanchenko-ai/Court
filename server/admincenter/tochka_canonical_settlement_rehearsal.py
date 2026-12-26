"""Canonical 30-day settlement transaction rehearsal: FICTIONAL FIXTURE ONLY.

A bound, independently authenticated financial GET analogue is the sole
settlement evidence. The immutable accepted create-with-receipt policy and
reservation remain mandatory; the bank handles issuance and this module
does not observe or claim a registered receipt. Neither caller object nor
fixture is real service authentication. No production transport, migration,
route, credentials, refund or entitlement authority.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3

from . import tochka_contract as TC
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from . import tochka_settlement_kernel as K

EVIDENCE = "tochka_financial_settlement_rehearsal_evidence"
_FIXTURE_CUSTOMER = "Fict00001"
_FIXTURE_MERCHANT = "200000000009991"
_BANK_SOURCE = "fictional-independent-bank-get"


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
 financial_binding TEXT NOT NULL UNIQUE,
 ledger_id INTEGER NOT NULL UNIQUE REFERENCES payments(id),
 credited_until TEXT NOT NULL,
 settled_at INTEGER NOT NULL CHECK(typeof(settled_at)='integer' AND settled_at>=0),
 CHECK(length(request_digest)=64 AND length(financial_binding)=64)
)""",
"tochka_financial_settlement_rehearsal_insert": f"""
CREATE TRIGGER IF NOT EXISTS tochka_financial_settlement_rehearsal_insert BEFORE INSERT ON {EVIDENCE}
WHEN EXISTS(SELECT 1 FROM {EVIDENCE} WHERE order_id=NEW.order_id
 OR operation_id=NEW.operation_id OR payment_id=NEW.payment_id
 OR transaction_id=NEW.transaction_id OR approval_id=NEW.approval_id
 OR ledger_id=NEW.ledger_id)
 OR NOT EXISTS(SELECT 1 FROM {R.ATTEMPT} a JOIN payment_orders o ON o.order_id=a.order_id
 JOIN payments p ON p.id=NEW.ledger_id WHERE a.order_id=NEW.order_id
 AND a.request_digest=NEW.request_digest AND a.phase='operation_bound'
 AND a.operation_id=NEW.operation_id AND o.provider='tochka' AND o.mode='manual'
 AND o.firm_id=NEW.firm_id AND o.provider_payment_id=NEW.payment_id
 AND o.credited_until=NEW.credited_until AND o.refunded_amount='0.00'
 AND p.provider='tochka' AND p.ext_id=NEW.payment_id AND p.firm_id=o.firm_id
 AND p.amount=o.amount AND p.period_days=30 AND p.new_paid_until=o.credited_until)
BEGIN SELECT RAISE(ABORT,'invalid fixture settlement'); END""",
"tochka_financial_settlement_rehearsal_no_update": f"""
CREATE TRIGGER IF NOT EXISTS tochka_financial_settlement_rehearsal_no_update BEFORE UPDATE ON {EVIDENCE}
BEGIN SELECT RAISE(ABORT,'immutable fixture settlement'); END""",
"tochka_financial_settlement_rehearsal_no_delete": f"""
CREATE TRIGGER IF NOT EXISTS tochka_financial_settlement_rehearsal_no_delete BEFORE DELETE ON {EVIDENCE}
BEGIN SELECT RAISE(ABORT,'immutable fixture settlement'); END""",
}


@dataclass(frozen=True)
class FixtureFinancial:
    """Raw fictional authenticated GET analogue, never real authentication."""
    raw: bytes = field(repr=False)
    observed_at: int
    source: str = _BANK_SOURCE


@dataclass(frozen=True)
class FixtureOutcome:
    state: str
    credited_until: str = ""
    receipt_status: str = "not_observed"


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

    def reconcile_fixture(self, prepared, financial, now):
        """One synthetic canonical payment+order+entitlement commit; no refund."""
        moment=_moment(now)
        with self.r._tx():
            _gate(self.c,True)
            R._assert_schema(self.c,_SCHEMA)
            a,o,attempt=self._bind(prepared)
            b,paid=self._financial(a,attempt,prepared,financial,now)
            try:
                state,until=K.commit_credit(self.c,self.r,EVIDENCE,a,o,b,moment,now,prepared=prepared)
            except K.KernelError as exc:
                raise SettlementError(str(exc).replace("settlement_","fixture_",1)) from None
            return FixtureOutcome("settled_fixture" if state=="settled" else state,until)
