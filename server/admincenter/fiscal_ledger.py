"""Offline synthetic receipt ledger. No provider I/O or payment/license writes.

Only one synthetic full-sale receipt is implemented. Historical orders lack
verified test/live and refund/settlement operation records. Explicit separate
synthetic Storage and approved policy reference are caller preconditions.
Not installed or invoked at application startup.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import sqlite3

from .fiscal_contract import (ReceiptExpectation, ReceiptObservation,
    ReceiptPurpose, ReceiptStatus, new_payment_creation_allowed)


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
