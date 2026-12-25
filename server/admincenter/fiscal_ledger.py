"""Offline synthetic receipt ledger. No provider I/O or payment/license writes.

Only one synthetic full-sale receipt is implemented. Historical orders lack
verified test/live and refund/settlement operation records. Explicit separate
synthetic Storage and approved policy reference are caller preconditions.
Not installed or invoked at application startup.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import sqlite3

from .fiscal_contract import (ReceiptExpectation, ReceiptObservation,
    ReceiptPurpose, ReceiptStatus, new_payment_creation_allowed,
    receipt_confirmed, _identifier)
from .versioned_tariff import (snapshot as tariff_snapshot, synthetic_versioned_enabled,
                               LEGACY_AMOUNT, LEGACY_MINOR, PERIOD_DAYS, amount_text)


SCHEMA = """
CREATE TABLE IF NOT EXISTS fiscal_receipts (
    order_id TEXT PRIMARY KEY REFERENCES payment_orders(order_id),
    provider TEXT NOT NULL,
    merchant_id TEXT NOT NULL,
    payment_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose='sale'),
    amount_minor INTEGER NOT NULL CHECK(amount_minor>0 AND amount_minor<=1000000000000),
    currency TEXT NOT NULL CHECK(currency='RUB'),
    test INTEGER NOT NULL CHECK(test=1),
    policy_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','registered','failed','unknown')),
    provider_receipt_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK(status!='registered' OR provider_receipt_id IS NOT NULL),
    UNIQUE(provider,merchant_id,test,payment_id),
    UNIQUE(provider,merchant_id,test,operation_id),
    UNIQUE(provider,merchant_id,test,provider_receipt_id)
)
"""

_COLUMNS = ("provider", "merchant_id", "order_id", "payment_id", "operation_id",
            "purpose", "amount_minor", "currency", "test", "policy_id")
_RANK = {ReceiptStatus.UNKNOWN: 0, ReceiptStatus.PENDING: 1,
         ReceiptStatus.FAILED: 2, ReceiptStatus.REGISTERED: 3}


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def _write_transaction(conn):
    if conn.in_transaction:
        raise RuntimeError("Fiscal ledger requires its own transaction")
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _require_synthetic():
    if not new_payment_creation_allowed():
        raise ValueError("Fiscal ledger is available only in the synthetic development environment")


def _require_expectation(expected):
    _require_synthetic()
    if not isinstance(expected, ReceiptExpectation):
        raise ValueError("Invalid fiscal expectation")
    if not expected.test or expected.purpose is not ReceiptPurpose.SALE:
        raise ValueError("Only a synthetic full-sale receipt is supported")
    if expected.operation_id != expected.payment_id:
        raise ValueError("Sale operation must be the exact original payment")


def _amount_minor(value):
    try:
        amount = Decimal(value)
        minor = amount * 100
        if not amount.is_finite() or minor != minor.to_integral_value() or not 0 < minor <= 10**12:
            raise ValueError
        return int(minor)
    except (TypeError, ValueError, InvalidOperation):
        raise ValueError("Invalid payment order amount") from None


def _values(expected):
    return tuple(expected.purpose.value if k == "purpose" else
                 int(expected.test) if k == "test" else getattr(expected, k) for k in _COLUMNS)


def _record(row):
    if row is None:
        return None
    data = {k: row[k] for k in _COLUMNS}
    data.update(purpose=ReceiptPurpose(data["purpose"]), test=bool(data["test"]))
    return ReceiptObservation(ReceiptExpectation(**data), ReceiptStatus(row["status"]),
                              row["provider_receipt_id"])


@dataclass(frozen=True)
class SyntheticPaymentEvidence:
    """Trusted, normalized *synthetic* observation, never raw callback input.

    Manual order rows retain neither authenticated method nor test/live
    provenance. A synthetic adapter fixture must supply both explicitly;
    absence or an old order alone is never proof. No provider I/O here.
    """
    provider: str
    merchant_id: str
    order_id: str
    payment_id: str
    amount_minor: int
    currency: str
    method: str
    test: bool
    status: str
    paid: bool
    refunded_minor: int

    def __post_init__(self):
        if not all(_identifier(v) for v in (self.provider, self.merchant_id,
                    self.order_id, self.payment_id, self.currency, self.method,
                    self.status)):
            raise ValueError("Invalid synthetic payment evidence")
        if (type(self.amount_minor) is not int or not 0 < self.amount_minor <= 10**12
                or type(self.refunded_minor) is not int
                or not 0 <= self.refunded_minor <= self.amount_minor
                or type(self.test) is not bool or type(self.paid) is not bool):
            raise ValueError("Invalid synthetic payment evidence")


class FiscalLedger:
    def __init__(self, store, *, synthetic_storage):
        # Explicit test harness consent; not evidence that an arbitrary DB is
        # synthetic. Never wire this module into the real service.
        if synthetic_storage is not True:
            raise ValueError("Explicit separate synthetic Storage required")
        self.store = store

    def install(self):
        """Explicit test-only additive installation, not called from startup."""
        _require_synthetic()
        with _write_transaction(self.store.conn):
            self.store.conn.execute(SCHEMA)

    def get(self, order_id):
        """Return normalized current observation, never payment/receipt PII."""
        _require_synthetic()
        return _record(self.store.conn.execute(
            "SELECT * FROM fiscal_receipts WHERE order_id=?", (order_id,)).fetchone())

    def _bind(self, expected):
        order = self.store.payment_order(expected.order_id)
        if (not order or order["order_id"] != expected.order_id
                or order["provider"] != expected.provider
                or order["shop_id"] != expected.merchant_id
                or order["provider_payment_id"] != expected.payment_id
                or order["currency"] != expected.currency
                or _amount_minor(order["amount"]) != expected.amount_minor):
            raise ValueError("Fiscal expectation does not match the existing payment order")
        tariff = tariff_snapshot(self.store.conn, expected.order_id)
        if tariff is not None and (not synthetic_versioned_enabled()
                or tariff["policy_id"] != expected.policy_id
                or tariff["amount_minor"] != expected.amount_minor
                or tariff["currency"] != expected.currency):
            raise ValueError("Fiscal expectation does not match the immutable tariff policy")

    def stage(self, expected):
        """Store immutable expectation once; exact duplicates are idempotent.

        The trusted caller supplies the approved immutable policy ID; this
        prototype does not derive or validate legal tax classifications.
        """
        _require_expectation(expected)
        conn = self.store.conn
        with _write_transaction(conn):
            self._bind(expected)
            current = self.get(expected.order_id)
            if current is not None:
                if current.identity != expected:
                    raise ValueError("Fiscal expectation is already fixed")
                return current
            timestamp = _stamp()
            try:
                conn.execute(
                    "INSERT INTO fiscal_receipts(" + ",".join(_COLUMNS) +
                    ",status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*_values(expected), ReceiptStatus.UNKNOWN.value, timestamp, timestamp))
            except sqlite3.IntegrityError:
                raise ValueError("Conflicting fiscal expectation") from None
            return self.get(expected.order_id)

    def manual_sbp_sale_proven(self, expected, payment):
        """Read-only combined full-sale fixture evidence, NOT license authority.

        A legally approved fiscal policy can require advance, settlement or
        refund receipts rather than one full-sale receipt. This predicate does
        not decide such policy, grant entitlements, create receipts or accept
        a provider callback. It only confirms both independent synthetic
        observations for one exact unrefunded personal manual monthly sale.
        """
        # Stricter than ordinary dev defaults: no proof when the caller
        # omitted the explicitly synthetic development environment.
        if os.environ.get("COURTMON_LICENSE_MODE") != "development":
            raise ValueError("Explicit synthetic development environment required")
        if type(expected) is not ReceiptExpectation or type(payment) is not SyntheticPaymentEvidence:
            return False
        if (expected.test is not True or expected.purpose is not ReceiptPurpose.SALE
                or expected.operation_id != expected.payment_id
                or not expected.policy_id.startswith("synthetic-")
                or payment.test is not True or payment.paid is not True
                or payment.status != "succeeded" or payment.method != "SBP"
                or payment.refunded_minor != 0
                or (payment.provider, payment.merchant_id, payment.order_id,
                    payment.payment_id, payment.amount_minor, payment.currency)
                != (expected.provider, expected.merchant_id, expected.order_id,
                    expected.payment_id, expected.amount_minor, expected.currency)):
            return False

        conn = self.store.conn
        if conn.in_transaction:
            raise RuntimeError("Fiscal proof requires its own read snapshot")
        conn.execute("BEGIN")
        try:
            # Historical exact 2000 legacy orders remain supported; a
            # versioned order must carry a valid, immutable price/policy
            # snapshot. Invalid/present snapshots never fall back to legacy.
            tariff = tariff_snapshot(conn, expected.order_id)
            if tariff is None:
                if expected.amount_minor != LEGACY_MINOR:
                    return False
                price, period = LEGACY_AMOUNT, PERIOD_DAYS
            else:
                if (not synthetic_versioned_enabled()
                        or tariff["policy_id"] != expected.policy_id
                        or tariff["amount_minor"] != expected.amount_minor
                        or tariff["currency"] != expected.currency):
                    return False
                price, period = amount_text(tariff["amount_minor"]), tariff["period_days"]
            # One consistent read transaction. No provider/event, order,
            # receipt, license or review mutation and no caller commit.
            row = conn.execute("""
                SELECT 1 FROM payment_orders o
                JOIN personal_accounts a ON a.firm_id=o.firm_id
                JOIN payments p ON p.provider=o.provider
                    AND p.ext_id=o.provider_payment_id AND p.firm_id=o.firm_id
                WHERE o.order_id=? AND o.provider=? AND o.shop_id=?
                  AND o.provider_payment_id=? AND o.currency=?
                  AND o.amount=? AND p.amount=o.amount
                  AND o.period_days=? AND p.period_days=o.period_days
                  AND o.mode='manual' AND o.save_method=0
                  AND o.method_fingerprint=''
                  AND o.provider_status='succeeded' AND o.refunded_amount='0.00'
                  AND o.credited_until IS NOT NULL AND p.new_paid_until=o.credited_until
                  AND strftime('%Y-%m-%d %H:%M:%S',p.received_at)=p.received_at
                  AND NOT EXISTS(SELECT 1 FROM payment_review_holds h
                                 WHERE h.order_id=o.order_id
                                    OR (h.firm_id=o.firm_id AND h.resolved_at IS NULL))
            """, (expected.order_id, expected.provider, expected.merchant_id,
                  expected.payment_id, expected.currency, price, period)).fetchone()
            return row is not None and receipt_confirmed(expected, self.get(expected.order_id))
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.rollback()

    def reconcile(self, observed):
        """Reconcile only future trusted, authenticated provider observations.

        No raw webhook, checkout result, receipt document, contact data or
        authorization proof handled. This is a local synthetic prototype;
        no receipt creation, payment/license updates, or network evidence.
        Without event sequence/attempt evidence, stale status and conflicting
        provider receipt identifiers are refused, not silently overwritten.
        """
        if not isinstance(observed, ReceiptObservation):
            raise ValueError("Invalid fiscal observation")
        expected = observed.identity
        _require_expectation(expected)
        conn = self.store.conn
        with _write_transaction(conn):
            self._bind(expected)
            current = self.get(expected.order_id)
            if current is None or current.identity != expected:
                raise ValueError("Fiscal observation has no matching immutable expectation")
            if _RANK[observed.status] < _RANK[current.status]:
                raise ValueError("Stale fiscal status")
            if (current.provider_receipt_id and observed.provider_receipt_id
                    and current.provider_receipt_id != observed.provider_receipt_id):
                raise ValueError("Conflicting provider receipt ID")
            receipt_id = observed.provider_receipt_id or current.provider_receipt_id
            if observed.status is current.status and receipt_id == current.provider_receipt_id:
                return current
            if current.status is ReceiptStatus.REGISTERED:
                raise ValueError("Registered fiscal receipt is immutable")
            try:
                conn.execute(
                    "UPDATE fiscal_receipts SET status=?,provider_receipt_id=?,updated_at=? WHERE order_id=?",
                    (observed.status.value, receipt_id, _stamp(), expected.order_id))
            except sqlite3.IntegrityError:
                raise ValueError("Provider receipt ID already belongs to another operation") from None
            return self.get(expected.order_id)
