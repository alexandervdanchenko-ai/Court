"""Synthetic receipt reconciliation model. NOT a Tochka/DigitalKassa wire adapter."""
from dataclasses import dataclass
from datetime import datetime
import re

@dataclass(frozen=True)
class FiscalKey:
    fn: str
    fd: str
    fp: str

@dataclass(frozen=True)
class Expected:
    # Private internal canonical order and one immutable financial event.
    order: str
    operation: str
    event: str
    amount_minor: int
    kind: str  # sale, advance, settlement, refund
    seller_tax_code: str
    cash_register: str
    fiscal_policy: str
    original_fiscal_key: FiscalKey | None = None

@dataclass(frozen=True)
class Evidence:
    # These are local synthetic normalized fields, not external JSON keys.
    source: str
    stage: str
    order: str
    operation: str
    event: str
    amount_minor: int
    kind: str
    seller_tax_code: str
    cash_register: str
    fiscal_policy: str
    fiscal_key: FiscalKey | None = None
    original_fiscal_key: FiscalKey | None = None
    document_time: datetime | None = None
    operator_verified_source: bool = False
    independent_correlation_verified: bool = False
    contents_verified: bool = False
    delivery_verified: bool = False

def _synthetic_id(v):
    return type(v) is str and re.fullmatch(r"fixture-[A-Za-z0-9_-]{1,60}", v) is not None

def _key(k):
    return (type(k) is FiscalKey and all(type(x) is str and
            re.fullmatch(r"0[0-9]{1,20}", x) is not None for x in (k.fn,k.fd,k.fp)))

def _valid_date(v):
    return type(v) is datetime and v.tzinfo is not None and v.utcoffset() is not None

def _same_fiscal_number(a, b):
    # Reuse of FN+FD with different FP is an inconsistency, not a second receipt.
    return (a.fn, a.fd) == (b.fn, b.fd)

def classify(expected, evidence, *, used_keys=(), used_events=(), synthetic=False, registry_complete=False):
    """Pure classifier over explicitly artificial inputs only.

    Returns fixed codes, never an actual receipt, financial operation or
    production authorization. No network, storage or provider status claims.
    """
    if synthetic is not True:
        return "blocked_no_wire_contract"
    if type(expected) is not Expected or not all(_synthetic_id(v) for v in (
            expected.order, expected.operation, expected.event, expected.seller_tax_code,
            expected.cash_register, expected.fiscal_policy)):
        return "blocked_invalid_expectation"
    if (type(expected.amount_minor) is not int or expected.amount_minor <= 0
            or expected.kind not in ("sale","advance","settlement","refund")
            or (expected.kind == "refund" and not _key(expected.original_fiscal_key))
            or (expected.kind != "refund" and expected.original_fiscal_key is not None)):
        return "blocked_invalid_expectation"
    if (registry_complete is not True or type(used_keys) is not tuple or not all(_key(k) for k in used_keys)
            or type(used_events) is not tuple or len(used_events) != len(used_keys)
            or not all(_synthetic_id(v) for v in used_events) or len(set(used_events)) != len(used_events)):
        return "blocked_registry_incomplete"
    if len({(k.fn,k.fd) for k in used_keys}) != len(used_keys):
        return "blocked_registry_incomplete"
    if (expected.kind == "refund" and expected.original_fiscal_key not in used_keys):
        return "blocked_original_receipt_unknown"
    if evidence is None:
        return "pending"
    if type(evidence) is not Evidence:
        return "blocked_untrusted"
    if evidence.source not in ("fixture-ofd", "fixture-fns", "fixture-cashbox-journal"):
        # Bank APPROVED, PDF/email provided by customer, unsigned callback etc. not proof.
        return "blocked_untrusted"
    if evidence.operator_verified_source is not True or evidence.independent_correlation_verified is not True:
        return "blocked_untrusted"
    if (evidence.order, evidence.operation, evidence.event, evidence.amount_minor,
        evidence.seller_tax_code, evidence.cash_register, evidence.fiscal_policy,
        evidence.original_fiscal_key) != (expected.order, expected.operation, expected.event,
        expected.amount_minor, expected.seller_tax_code, expected.cash_register,
        expected.fiscal_policy, expected.original_fiscal_key) or type(evidence.amount_minor) is not int:
        return "mismatch"
    if evidence.kind in ("correction_sale","correction_refund"):
        return "manual_correction_required"
    if evidence.kind != expected.kind:
        return "mismatch"
    if evidence.stage in ("pending","not_found"):
        # Absence from FNS/OFD may be delayed transmission, not proven failure.
        if evidence.fiscal_key is not None:
            return "mismatch"
        return "pending"
    if evidence.stage == "failed":
        if evidence.source != "fixture-cashbox-journal" or evidence.fiscal_key is not None:
            return "blocked_untrusted"
        return "failed"
    if evidence.stage != "registered":
        return "blocked_untrusted"
    if evidence.source not in ("fixture-ofd","fixture-fns"):
        return "blocked_independent_confirmation_missing"
    if not _key(evidence.fiscal_key) or not _valid_date(evidence.document_time):
        return "blocked_malformed_document"
    for prior in used_keys:
        if _same_fiscal_number(prior, evidence.fiscal_key):
            return "duplicate" if prior == evidence.fiscal_key else "mismatch"
    if expected.event in used_events:
        return "duplicate_event"
    if evidence.contents_verified is not True or evidence.delivery_verified is not True:
        return "blocked_manual_verification_incomplete"
    if expected.kind in ("advance","settlement"):
        # No pair reconciliation in this model; each document needs its own match
        # and a separately approved method to conclude the advance is offset.
        return "manual_advance_settlement_required"
    return "synthetic_match_only"
