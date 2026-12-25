"""Offline-only composition of immutable local quote/order and strict bank evidence.

This module is a fixture parser, not a payment transport, database mapper,
receipt authority, callback route, or entitlement decision.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from .tochka_contract import ExpectedOrder, get_payment_candidate, _project_info, _utc_time
from .tochka_fiscal_wire import SyntheticReceiptLink, read_operation
from .tochka_settlement_lab import BoundOrder, Quote, FiscalReadback

_FIXTURE_ID = re.compile(r"synthetic-[A-Za-z0-9_-]{1,100}\Z", re.ASCII)


def _require_synthetic(synthetic):
    if (synthetic is not True or os.environ.get("COURTMON_LICENSE_MODE") != "development"
            or os.environ.get("PAYMENT_TOCHKA_SETTLEMENT_LAB") != "1"):
        raise ValueError("Synthetic order evidence disabled")


def _fixture(value):
    return type(value) is str and _FIXTURE_ID.fullmatch(value) is not None


def _digest(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()


def _identity(order, fiscal):
    # Caller supplies a *server-validated* BoundOrder and fixed policy fixture.
    # This pure module does not authenticate a browser or query a durable store.
    if type(order) is not BoundOrder or type(order.quote) is not Quote or type(fiscal) is not SyntheticReceiptLink:
        raise ValueError("Exact immutable fixture order required")
    q = order.quote
    if (not all(_fixture(v) for v in (order.order_id, order.operation_id, q.quote_id, q.policy_id, fiscal.policy_id))
            or (fiscal.customer_code, fiscal.merchant_id) != ("123456789", "200000000000001")
            or fiscal.order_id != order.order_id or fiscal.amount_minor != q.amount_minor
            or fiscal.period_days != 30 or not all(type(v) is int and v > 0
                for v in (q.account_id, q.firm_id, q.version, q.amount_minor, q.expires_at, order.created_at))
            or not order.created_at < q.expires_at
            or type(order.consent_digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", order.consent_digest)
            or type(q.effective_at) is not str):
        raise ValueError("Immutable fixture order mismatch")
    if order.order_id == order.operation_id:
        raise ValueError("Distinct fixture identities required")
    expected = ExpectedOrder(fiscal.customer_code, fiscal.merchant_id, order.order_id,
                             order.operation_id, q.amount_minor)
    # Separate tariff and fiscal policies. No receipt contact or raw body is
    # returned; the hash is a linkage token, not authentication.
    quote_binding = _digest((q.quote_id, q.account_id, q.firm_id, q.version, q.amount_minor,
        q.policy_id, q.effective_at, q.expires_at, order.created_at, order.consent_digest,
        expected.customer_code, expected.merchant_id, expected.order_id, expected.operation_id,
        fiscal.policy_id, fiscal.tax_system, fiscal.vat_type, fiscal.payment_method,
        fiscal.payment_object, fiscal.period_days, fiscal.purpose, fiscal.item_name,
        fiscal.ttl_minutes, fiscal.receipt_email))
    return expected, quote_binding


@dataclass(frozen=True)
class FixturePaymentEvidence:
    quote_binding: str
    receipt_binding: str
    payment_id: str
    transaction_id: str
    approval_id: str
    receipt_status: str = "unknown"


def financial_evidence(order, fiscal, response, *, synthetic=False):
    """Parse only strict financial GET projection; never prove fiscal receipt.

    Response is a synthetic fixture. In a real adapter its provenance would
    have to be established by the authenticated transport, not by this parser.
    """
    _require_synthetic(synthetic)
    expected, quote_binding = _identity(order, fiscal)
    projected = _project_info(response, expected.operation_id)
    candidate = get_payment_candidate(projected, expected)
    ids = (expected.order_id, expected.operation_id, candidate.payment_id,
           candidate.transaction_id, candidate.approval_id)
    if not all(_fixture(v) for v in ids) or len(set(ids)) != len(ids):
        raise ValueError("Distinct synthetic provider identities required")
    # The provider operation may not predate the locally accepted order.
    if _utc_time(candidate.created_at) < datetime.fromtimestamp(order.created_at, timezone.utc):
        raise ValueError("Provider operation predates fixture order")
    return FixturePaymentEvidence(quote_binding, _digest((quote_binding, candidate.receipt_binding())),
                                  candidate.payment_id, candidate.transaction_id, candidate.approval_id)


def fixture_echo_evidence(order, fiscal, response, *, synthetic=False):
    """Check receipt instructions solely in an offline raw fiscal fixture.

    Real projected GET intentionally omits Client/Items. Do not bypass that
    privacy boundary or assume bank GET will furnish these optional fields.
    """
    _require_synthetic(synthetic)
    _identity(order, fiscal)
    wire = read_operation(fiscal, order.operation_id, response, synthetic=True)
    evidence = financial_evidence(order, fiscal, response, synthetic=True)
    if (wire.financial_status != "APPROVED" or wire.refunds
            or wire.approval_order_id != evidence.approval_id
            or wire.receipt_status != "unknown"):
        raise ValueError("Fiscal instructions fixture contradicts payment")
    return evidence


@dataclass(frozen=True)
class IndependentFixtureReceipt:
    """Independent synthetic final-fiscal observation; not a banking schema."""
    observation: FiscalReadback = field(repr=False)
    evidence_binding: str


def match_fixture_receipt(order, fiscal, response, proof, *, synthetic=False):
    """Return no-credit fixture result only; never construct BankReadback."""
    _require_synthetic(synthetic)
    evidence = financial_evidence(order, fiscal, response, synthetic=True)
    if type(proof) is not IndependentFixtureReceipt or type(proof.observation) is not FiscalReadback:
        raise ValueError("Independent receipt fixture required")
    receipt = proof.observation
    if (proof.evidence_binding != evidence.receipt_binding
            or (receipt.source, receipt.status, receipt.currency) !=
                ("synthetic-final-fiscal-get", "registered", "RUB")
            or (receipt.order_id, receipt.operation_id, receipt.payment_id) !=
                (order.order_id, order.operation_id, evidence.payment_id)
            or type(receipt.amount_minor) is not int or receipt.amount_minor != order.quote.amount_minor
            or not _fixture(receipt.receipt_id)
            or receipt.receipt_id in (order.order_id, order.operation_id, evidence.payment_id,
                                      evidence.transaction_id, evidence.approval_id)):
        raise ValueError("Receipt fixture mismatch")
    return "synthetic_order_receipt_matches_no_credit"
