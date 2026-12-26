"""Dormant in-memory Tochka settlement rehearsal.

No production route, transport, credentials or provider schema claim.
Only synthetic authenticated accounts, a concrete mock GET/fiscal source and
the real canonical SQLite payment ledger. Existing consent/provenance
fixtures remain intentionally non-creditable; no trigger is removed.
"""
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import re
import uuid
from .versioned_tariff import (
    PERIOD_DAYS, current_effective_version, snapshot, bind_new_selection,
    SyntheticTariffSelection, amount_text, synthetic_versioned_enabled,
)

SHOP = "synthetic-tochka-shop"
CUSTOMER = "synthetic-tochka-customer"
TTL = 600
FRESH = 300
_ID = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\Z", re.ASCII)


def _iso(at):
    if type(at) is not int or at < 0:
        raise ValueError("Invalid fixture time")
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


@dataclass(frozen=True)
class Quote:
    quote_id: str
    account_id: int
    firm_id: int
    version: int
    amount_minor: int
    policy_id: str
    effective_at: str
    expires_at: int

    def display(self):
        return {"quote_id": self.quote_id, "version": self.version, "amount_minor": self.amount_minor,
                "currency": "RUB", "period_days": PERIOD_DAYS,
                "effective_at": self.effective_at, "expires_at": self.expires_at}


@dataclass(frozen=True)
class BoundOrder:
    order_id: str
    quote: Quote
    operation_id: str
    created_at: int
    consent_digest: str


@dataclass(frozen=True)
class BankReadback:
    """Normalized fixture facts, not a purported raw Tochka response."""
    order_id: str
    operation_id: str
    payment_id: str
    amount_minor: int
    observed_at: int
    status: str
    paid: bool
    customer: str = CUSTOMER
    merchant: str = SHOP
    currency: str = "RUB"
    method: str = "sbp"
    refunded_minor: int = 0
    disputed: bool = False
    source: str = "synthetic-final-get"


@dataclass(frozen=True)
class FiscalReadback:
    """Separate, synthetic final receipt proof; no actual fiscal API fields."""
    order_id: str
    operation_id: str
    payment_id: str
    amount_minor: int
    receipt_id: str
    status: str = "registered"
    currency: str = "RUB"
    source: str = "synthetic-final-fiscal-get"


class MockBank:
    """In-memory registry; the service cannot call an arbitrary transport."""
    def __init__(self):
        self.operations = {}
        self.receipts = {}

    def get_operation(self, operation_id):
        return self.operations.get(operation_id)

    def get_receipt(self, operation_id):
        return self.receipts.get(operation_id)


class TochkaSettlementLab:
    def __init__(self, accounts, bank):
        self.ac = accounts
        self.st = accounts.st
        if type(bank) is not MockBank:
            raise ValueError("Synthetic bank required")
        self.bank = bank
        self._quotes = {}
        self._orders = {}
        self._guard()
        with self._tx() as c:
            c.execute("CREATE TABLE IF NOT EXISTS synthetic_tochka_lab_receipts ("
                      "receipt_id TEXT PRIMARY KEY NOT NULL, order_id TEXT NOT NULL UNIQUE "
                      "REFERENCES payment_orders(order_id), payment_id TEXT NOT NULL UNIQUE)")

    def _guard(self):
        if (os.environ.get("PAYMENT_TOCHKA_SETTLEMENT_LAB") != "1"
                or not synthetic_versioned_enabled()
                or str(self.st.path) != ":memory:" or self.st._existing_identity is not None):
            raise ValueError("In-memory settlement rehearsal disabled")
        # No backing file or attached database, even if a misleading path
        # attribute is supplied. Every mutating entry point checks this.
        dbs = self.st.conn.execute("PRAGMA database_list").fetchall()
        if len(dbs) != 1 or tuple(dbs[0]) != (0, "main", ""):
            raise ValueError("Only isolated in-memory SQLite allowed")

    def _owner(self, token):
        self._guard()
        account = self.ac.session(token)
        if account is None or account["kind"] != "web" or not account["email"].endswith("@example.invalid"):
            raise ValueError("Authenticated synthetic web account required")
        if not self.st.is_personal_firm(account["firm_id"]):
            raise ValueError("Synthetic personal account required")
        return account

    @contextmanager
    def _tx(self):
        self._guard()
        c = self.st.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise

    def quote(self, token):
        a = self._owner(token)
        now = self.ac.now()
        self.st.require_trial_payment_available(a["firm_id"], datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
        version = current_effective_version(self.st.conn, _iso(now))
        if version is None:
            raise ValueError("Published fixture tariff required")
        q = Quote("synthetic-quote-" + uuid.uuid4().hex, a["id"], a["firm_id"],
                  version["version"], version["amount_minor"], version["policy_id"],
                  version["effective_at"], now + TTL)
        self._quotes[q.quote_id] = (q, _digest(token), None)
        return q.display()

    def accept(self, token, echo, *, confirmed=False):
        a = self._owner(token)
        if confirmed is not True or type(echo) is not dict:
            raise ValueError("Exact explicit confirmation required")
        qid = echo.get("quote_id")
        if not _id(qid) or qid not in self._quotes:
            raise ValueError("Unknown fixture quote")
        q, session, used = self._quotes[qid]
        if (q.account_id != a["id"] or q.firm_id != a["firm_id"] or session != _digest(token)
                or set(echo) != set(q.display()) or any(type(echo[k]) is not type(v) or echo[k] != v
                                                         for k, v in q.display().items())):
            raise ValueError("Quote does not match authenticated session")
        if used is not None:
            return used.order_id
        now = self.ac.now()
        if now >= q.expires_at:
            raise ValueError("Expired fixture quote")
        with self._tx() as c:
            self.st.require_trial_payment_available(q.firm_id, datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
            # Resolve the current tariff in the write transaction, not from
            # browser data or stale signup price.
            v = current_effective_version(c, _iso(now))
            if not v or (v["version"], v["amount_minor"], v["policy_id"], v["effective_at"]) != (
                    q.version, q.amount_minor, q.policy_id, q.effective_at):
                raise ValueError("Fixture tariff changed")
            from .provider_order_provenance import is_fixture_firm
            if (is_fixture_firm(c, q.firm_id) or self.st.payment_review_pending(q.firm_id)
                    or c.execute("SELECT 1 FROM payment_orders WHERE firm_id=? AND credited_until IS NULL "
                          "AND COALESCE(provider_status,'')!='canceled'", (q.firm_id,)).fetchone()):
                raise ValueError("Unresolved order or review")
            order_id = "synthetic-o-" + uuid.uuid4().hex  # <=45 chars for paymentLinkId
            op_id = "synthetic-operation-" + uuid.uuid4().hex
            consent = _digest(json.dumps([q.display(), q.account_id, q.firm_id, session, now],
                                         sort_keys=True, separators=(",", ":")))
            c.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,"
                      "period_days,mode,save_method,method_fingerprint,created_at) "
                      "VALUES(?,?,'tochka',?,?,'RUB',30,'manual',0,'',?)",
                      (order_id, q.firm_id, SHOP, amount_text(q.amount_minor), _iso(now)))
            bind_new_selection(c, self.st.payment_order(order_id), SyntheticTariffSelection(
                               q.version, q.amount_minor, q.policy_id, consent))
            bound = BoundOrder(order_id, q, op_id, now, consent)
        self._orders[order_id] = bound
        self._quotes[qid] = (q, session, bound)
        return order_id

    def _validate_order(self, b):
        o = self.st.payment_order(b.order_id)
        q = b.quote
        if not o or tuple(o[k] for k in ("firm_id", "provider", "shop_id", "amount", "currency",
                  "period_days", "mode", "save_method", "method_fingerprint", "created_at")) != (
                  q.firm_id, "tochka", SHOP, amount_text(q.amount_minor), "RUB", 30, "manual", 0, "", _iso(b.created_at)):
            raise ValueError("Canonical fixture order changed")
        v = snapshot(self.st.conn, b.order_id)
        if not v or (v["version"], v["amount_minor"], v["policy_id"], v["consent_digest"]) != (
                q.version, q.amount_minor, q.policy_id, b.consent_digest):
            raise ValueError("Canonical tariff snapshot changed")
        return o

    def reconcile(self, token, order_id):
        """Client may only request lookup of its own existing order.

        No client-supplied payment evidence, screenshot, redirect, webhook or
        price is accepted. Bank/fiscal registry read is performed separately.
        """
        a = self._owner(token)
        if not _id(order_id):
            raise ValueError("Unknown fixture order")
        b = self._orders.get(order_id)
        if b is None or (a["id"], a["firm_id"]) != (b.quote.account_id, b.quote.firm_id):
            raise ValueError("Unknown fixture order")
        p = self.bank.get_operation(b.operation_id)
        if p is None:
            return "pending"
        now = self.ac.now()
        if (type(p) is not BankReadback or p.source != "synthetic-final-get"
                or (p.order_id, p.operation_id, p.merchant, p.customer, p.method, p.currency) != (
                    b.order_id, b.operation_id, SHOP, CUSTOMER, "sbp", "RUB")
                or type(p.amount_minor) is not int or p.amount_minor != b.quote.amount_minor
                or not _id(p.payment_id) or p.payment_id == p.operation_id
                or type(p.observed_at) is not int or not b.created_at <= p.observed_at <= now
                or now-p.observed_at > FRESH
                or p.status not in ("pending", "canceled", "approved", "disputed")
                or type(p.paid) is not bool or type(p.disputed) is not bool
                or type(p.refunded_minor) is not int or not 0 <= p.refunded_minor <= p.amount_minor
                or (p.status == "approved" and p.paid is not True)
                or (p.status in ("pending", "canceled") and (p.paid or p.refunded_minor or p.disputed))):
            raise ValueError("Invalid final fixture bank readback")
        receipt = self.bank.get_receipt(b.operation_id)
        fiscal_ok = (type(receipt) is FiscalReadback and receipt.source == "synthetic-final-fiscal-get"
                     and (receipt.order_id, receipt.operation_id, receipt.payment_id, receipt.currency) ==
                     (b.order_id, b.operation_id, p.payment_id, "RUB")
                     and type(receipt.amount_minor) is int and receipt.amount_minor == p.amount_minor
                     and _id(receipt.receipt_id) and receipt.status == "registered")
        with self._tx() as c:
            # Authenticate again after the mocked read. A revoked/expired
            # session must not settle even if the lookup finished successfully.
            if self._owner(token)["firm_id"] != a["firm_id"]:
                raise ValueError("Session changed")
            o = self._validate_order(b)
            if o["provider_payment_id"] not in (None, p.payment_id):
                raise ValueError("Payment identity changed")
            other = c.execute("SELECT 1 FROM payment_orders WHERE provider='tochka' "
                              "AND provider_payment_id=? AND order_id!=?", (p.payment_id, b.order_id)).fetchone()
            if other:
                raise ValueError("Payment already bound elsewhere")
            prior_refund = Decimal(o["refunded_amount"])
            refund = Decimal(p.refunded_minor) / 100
            if refund < prior_refund or (o["observed_at"] and _iso(p.observed_at) < o["observed_at"]):
                raise ValueError("Stale payment observation")
            status = "review" if p.disputed or p.status == "disputed" or refund else p.status
            if o["provider_status"] == "review":
                status = "review"
            elif o["provider_status"] in ("canceled", "approved") and status != o["provider_status"]:
                # Contradictory terminal states can only lead to review, never credit.
                status = "review"
            if o["observed_at"] == _iso(p.observed_at) and (
                    o["provider_status"] != status or prior_refund != refund):
                raise ValueError("Ambiguous observation time")
            c.execute("UPDATE payment_orders SET provider_payment_id=?,provider_status=?,"
                      "refunded_amount=?,observed_at=? WHERE order_id=?",
                      (p.payment_id, status, f"{refund:.2f}", _iso(p.observed_at), b.order_id))
            if status == "review":
                if o["provider_status"] != "review" or refund > prior_refund:
                    c.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) "
                      "VALUES(?,?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET refunded_amount=excluded.refunded_amount,"
                      "updated_at=excluded.updated_at,resolved_at=NULL,resolution_note=NULL",
                      (b.order_id, b.quote.firm_id, f"{refund:.2f}", _iso(now), _iso(now)))
                return "review"
            if status != "approved":
                return status
            if o["credited_until"]:
                return "already-credited"
            if not fiscal_ok:
                return "awaiting-fiscal"
            if c.execute("SELECT 1 FROM synthetic_tochka_lab_receipts WHERE receipt_id=? OR order_id=? OR payment_id=?",
                         (receipt.receipt_id, b.order_id, p.payment_id)).fetchone():
                raise ValueError("Receipt already bound")
            if c.execute("SELECT 1 FROM payments WHERE provider='tochka' AND ext_id=?",
                         (p.payment_id,)).fetchone():
                raise ValueError("Payment counted outside this order")
            if self.st.payment_review_pending(b.quote.firm_id):
                return "review"
            c.execute("INSERT INTO synthetic_tochka_lab_receipts VALUES(?,?,?)",
                      (receipt.receipt_id, b.order_id, p.payment_id))
            until = self.st._record_payment_locked(b.quote.firm_id, "tochka", p.payment_id,
                                                  o["amount"], o["period_days"])
            c.execute("UPDATE payment_orders SET credited_until=? WHERE order_id=?", (until, b.order_id))
        return "credited"
