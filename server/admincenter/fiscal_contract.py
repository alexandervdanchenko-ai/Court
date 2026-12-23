"""Offline payment/fiscal boundary. This is not a fiscal provider adapter.

A successful payment and a registered receipt are independent observations.
No configuration switch enables live charges until an adapter and seller
policy are implemented, reviewed and tested. Never accept these objects
from clients/webhooks; future code must normalize authenticated provider GETs.
"""
import os
from dataclasses import dataclass
from enum import Enum


def new_payment_creation_allowed() -> bool:
    """Only development (sandbox) flows may initiate payments for now."""
    return os.environ.get("COURTMON_LICENSE_MODE", "development").strip().lower() == "development"


class ReceiptPurpose(str, Enum):
    SALE = "sale"
    ADVANCE = "advance"
    SETTLEMENT = "settlement"
    REFUND = "refund"


class ReceiptStatus(str, Enum):
    PENDING = "pending"
    REGISTERED = "registered"
    FAILED = "failed"
    UNKNOWN = "unknown"


def _identifier(value):
    # Opaque identifiers, not raw receipts or contact details. Keep bounded.
    return (isinstance(value, str) and 0 < len(value) <= 256
            and all(33 <= ord(ch) <= 126 for ch in value))


@dataclass(frozen=True)
class ReceiptExpectation:
    provider: str
    merchant_id: str
    order_id: str
    payment_id: str
    operation_id: str
    purpose: ReceiptPurpose
    amount_minor: int
    currency: str
    test: bool
    policy_id: str

    def __post_init__(self):
        if not all(_identifier(v) for v in (self.provider, self.merchant_id, self.order_id,
                                            self.payment_id, self.operation_id, self.policy_id)):
            raise ValueError("Invalid fiscal identifiers")
        if not isinstance(self.purpose, ReceiptPurpose):
            raise ValueError("Invalid receipt purpose")
        if type(self.amount_minor) is not int or not 0 < self.amount_minor <= 10**12:
            raise ValueError("Invalid receipt amount")
        if self.currency != "RUB" or type(self.test) is not bool:
            raise ValueError("Invalid receipt currency/environment")


@dataclass(frozen=True)
class ReceiptObservation:
    identity: ReceiptExpectation
    status: ReceiptStatus
    provider_receipt_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.identity, ReceiptExpectation) or not isinstance(self.status, ReceiptStatus):
            raise ValueError("Invalid receipt observation")
        if self.provider_receipt_id is not None and not _identifier(self.provider_receipt_id):
            raise ValueError("Invalid receipt identifier")
        if self.status is ReceiptStatus.REGISTERED and not self.provider_receipt_id:
            raise ValueError("Registered receipt requires stable provider identifier")


def receipt_confirmed(expected: ReceiptExpectation, observed: ReceiptObservation) -> bool:
    """Compare exact immutable identities, never infer a receipt from paid status.

    Only a trusted, authenticated provider adapter may construct the observation.
    Not a network verifier, and not a substitute for fiscal document/FD validation.
    An advance/settlement pair and each refund are tracked separately.
    """
    return (isinstance(expected, ReceiptExpectation)
            and isinstance(observed, ReceiptObservation)
            and observed.status is ReceiptStatus.REGISTERED
            and observed.identity == expected and bool(observed.provider_receipt_id))
