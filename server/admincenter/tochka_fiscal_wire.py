"""Pure synthetic contract for Tochka acquiring links WITH receipt.

No HTTP, credential, provider mutation, database, callback, or entitlement code.
Financial operation readback NEVER establishes fiscal receipt registration.
Only an explicitly approved test fixture policy, not production authority.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import datetime
import os
import re

WITH_RECEIPT_PATH = "/acquiring/v1.0/payments_with_receipt"
TAX_SYSTEMS = frozenset(("osn", "usn_income", "usn_income_outcome", "esn", "patent"))
VAT_TYPES = frozenset(("none", "vat0", "vat5", "vat7", "vat10", "vat22",
                       "vat105", "vat107", "vat110", "vat122"))
OBJECTS = frozenset(("goods", "service", "work"))
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z", re.ASCII)
_ORDER = re.compile(r"[A-Za-z0-9_-]{1,45}\Z", re.ASCII)
_CUSTOMER = re.compile(r"[A-Za-z0-9]{9}\Z", re.ASCII)
_MERCHANT = re.compile(r"[0-9]{15}\Z", re.ASCII)
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_\x60{|}~-]+@[A-Za-z0-9.-]+\.invalid\Z", re.ASCII)
_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,10})(?:\.[0-9]{1,8})?\Z", re.ASCII)


class FiscalWireError(ValueError):
    """Intentionally fixed error messages; no raw response/contact details."""


def _gate(synthetic):
    if synthetic is not True or os.environ.get("COURTMON_LICENSE_MODE") != "development":
        raise FiscalWireError("Explicit synthetic development only")


def _match(value, pattern):
    return type(value) is str and pattern.fullmatch(value) is not None


def _text(value, maximum):
    return (type(value) is str and 0 < len(value) <= maximum
            and value == value.strip() and all(ch.isprintable() for ch in value))


def _minor(value):
    if type(value) not in (str, int, Decimal) or not _match(str(value), _MONEY):
        raise FiscalWireError("Invalid money")
    number = Decimal(value) * 100
    if number != number.to_integral_value() or not 0 < number <= 10**12:
        raise FiscalWireError("Invalid money")
    return int(number)


def _rubles(minor):
    return f"{minor // 100}.{minor % 100:02d}"


def _rub_echo(value):
    # The published acquiring GET has no currency echo. Do not require an
    # undocumented field, but contradictory present extensions are not RUB proof.
    return all(type(value[k]) is str and value[k] == "RUB"
               for k in ("currency", "currencyCode") if k in value)


@dataclass(frozen=True)
class SyntheticReceiptLink:
    customer_code: str
    merchant_id: str
    order_id: str
    amount_minor: int
    period_days: int
    policy_id: str
    tax_system: str
    vat_type: str
    payment_method: str
    payment_object: str
    purpose: str
    item_name: str
    receipt_email: str = field(repr=False)
    ttl_minutes: int = 30

    def __post_init__(self):
        if not all(_match(value, pattern) for value, pattern in
                   ((self.customer_code, _CUSTOMER), (self.merchant_id, _MERCHANT),
                    (self.order_id, _ORDER), (self.policy_id, _ID))):
            raise FiscalWireError("Invalid order identifiers")
        if not self.policy_id.startswith("synthetic-"):
            raise FiscalWireError("Synthetic policy required")
        if type(self.amount_minor) is not int or not 0 < self.amount_minor <= 10**12:
            raise FiscalWireError("Invalid paid tariff amount")
        if type(self.period_days) is not int or self.period_days != 30:
            raise FiscalWireError("Only one 30-day paid period")
        # No defaults: the caller supplies the approved *synthetic* tax policy.
        # Full prepayment needs an independent settlement receipt contract.
        if (type(self.tax_system) is not str or self.tax_system not in TAX_SYSTEMS
                or type(self.vat_type) is not str or self.vat_type not in VAT_TYPES
                or type(self.payment_method) is not str or self.payment_method != "full_payment"
                or type(self.payment_object) is not str or self.payment_object not in OBJECTS):
            raise FiscalWireError("Unsupported or missing fiscal policy")
        if not _text(self.purpose, 140) or not _text(self.item_name, 256):
            raise FiscalWireError("Invalid fiscal item")
        if not (_match(self.receipt_email, _EMAIL) and len(self.receipt_email) <= 254):
            raise FiscalWireError("Synthetic receipt email required")
        if type(self.ttl_minutes) is not int or not 1 <= self.ttl_minutes <= 44640:
            raise FiscalWireError("Invalid link TTL")


def validate_cashbox_fixture(row, expected, *, synthetic=False):
    """Precondition only; configured cashbox is not proof of receipt registration."""
    _gate(synthetic)
    modes = row.get("paymentModes") if type(row) is dict else None
    if (type(expected) is not SyntheticReceiptLink or type(row) is not dict
            or row.get("merchantId") != expected.merchant_id
            or row.get("status") != "REG" or row.get("isActive") is not True
            or type(modes) is not list or "sbp" not in modes
            or type(row.get("cashbox")) is not dict or not row["cashbox"]):
        raise FiscalWireError("Merchant/cashbox fixture not ready")
    # Does not claim an arbitrary cashbox configuration is legally approved.


def build_receipt_link(expected, retailer_fixture, *, synthetic=False):
    """Construct an offline request body; caller must NOT transmit it."""
    _gate(synthetic)
    validate_cashbox_fixture(retailer_fixture, expected, synthetic=synthetic)
    return {"Data": {
        "customerCode": expected.customer_code,
        "merchantId": expected.merchant_id,
        "paymentLinkId": expected.order_id,
        "purpose": expected.purpose,
        "amount": _rubles(expected.amount_minor),
        "paymentMode": ["sbp"],
        "saveCard": False,
        "preAuthorization": False,
        "ttl": expected.ttl_minutes,
        "taxSystemCode": expected.tax_system,
        "Client": {"email": expected.receipt_email},
        "Items": [{
            "name": expected.item_name,
            "amount": _rubles(expected.amount_minor),
            "quantity": 1,
            "vatType": expected.vat_type,
            "paymentMethod": expected.payment_method,
            "paymentObject": expected.payment_object,
            "measure": "шт.",
        }],
    }}


@dataclass(frozen=True)
class RefundReference:
    order_id: str
    amount_minor: int


@dataclass(frozen=True)
class PaymentReadback:
    """Financial fixture only, not a ReceiptObservation or license proof."""
    operation_id: str
    financial_status: str
    approval_order_id: str | None
    refunds: tuple[RefundReference, ...]
    # No field can represent authenticated fiscal registration.
    @property
    def receipt_status(self):
        return "unknown"


def _time(value):
    if type(value) is not str or not 1 <= len(value) <= 64:
        raise FiscalWireError("Invalid operation time")
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError()
    except ValueError:
        raise FiscalWireError("Invalid operation time") from None


def read_operation(expected, operation_id, response, *, synthetic=False):
    """Check exact saved order/receipt instructions in a synthetic GET fixture.

    Bank's Operation/Order approval and refund rows do not carry a separately
    authenticated fiscal receipt ID or status. Do not normalize these as a
    registered ReceiptObservation or modify payment/access/refund state.
    """
    _gate(synthetic)
    if type(expected) is not SyntheticReceiptLink or not _match(operation_id, _ID):
        raise FiscalWireError("Invalid expected operation")
    data = response.get("Data") if type(response) is dict else None
    rows = data.get("Operation") if type(data) is dict else None
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise FiscalWireError("Ambiguous operation")
    row = rows[0]
    if (row.get("customerCode") != expected.customer_code
            or row.get("merchantId") != expected.merchant_id
            or row.get("operationId") != operation_id
            or row.get("paymentLinkId") != expected.order_id
            or not _rub_echo(row)
            or _minor(row.get("amount")) != expected.amount_minor
            or row.get("purpose") != expected.purpose
            or row.get("taxSystemCode") != expected.tax_system
            or row.get("paymentMode") != ["sbp"]
            or row.get("preAuthorization", False) is not False):
        raise FiscalWireError("Operation/order mismatch")
    client = row.get("Client")
    items = row.get("Items")
    if (type(client) is not dict or client.get("email") != expected.receipt_email
            or type(items) is not list or len(items) != 1 or type(items[0]) is not dict):
        raise FiscalWireError("Receipt instructions missing or changed")
    item = items[0]
    quantity = item.get("quantity")
    if (not _rub_echo(item) or item.get("name") != expected.item_name
            or _minor(item.get("amount")) != expected.amount_minor
            or type(quantity) not in (int, Decimal) or quantity != 1
            or item.get("vatType") != expected.vat_type
            or item.get("paymentMethod") != expected.payment_method
            or item.get("paymentObject") != expected.payment_object
            or item.get("measure") != "шт."
            or "Supplier" in row or "Supplier" in item):
        raise FiscalWireError("Fiscal policy mismatch")
    status = row.get("status")
    operations = row.get("Order")
    if type(operations) is not list or len(operations) > 1024:
        raise FiscalWireError("Missing or unavailable operation journal")
    if status in ("CREATED", "EXPIRED"):
        if operations or "paymentType" in row:
            raise FiscalWireError("Unexpected action journal")
        return PaymentReadback(operation_id, status, None, ())
    if status not in ("APPROVED", "REFUNDED", "REFUNDED_PARTIALLY"):
        # ON-REFUND/WAIT_FULL_PAYMENT/etc are not final, fail closed.
        raise FiscalWireError("Non-final or unsupported status")
    if row.get("paymentType") != "sbp" or not _match(row.get("transactionId"), _ID):
        raise FiscalWireError("Not a confirmed SBP operation")
    seen = set()
    approval_id = None
    refunds = []
    for entry in operations:
        if type(entry) is not dict or not _rub_echo(entry):
            raise FiscalWireError("Invalid operation journal")
        oid = entry.get("orderId")
        if not _match(oid, _ID) or oid in seen:
            raise FiscalWireError("Duplicate or unknown journal identity")
        seen.add(oid)
        _time(entry.get("time"))
        amount = _minor(entry.get("amount"))
        if entry.get("type") == "approval":
            if approval_id is not None or amount != expected.amount_minor:
                raise FiscalWireError("Ambiguous approval")
            approval_id = oid
        elif entry.get("type") == "refund":
            refunds.append(RefundReference(oid, amount))
        else:
            raise FiscalWireError("Unsupported journal type")
    if approval_id is None:
        raise FiscalWireError("Approval absent")
    refunded = sum(r.amount_minor for r in refunds)
    if ((status == "APPROVED" and refunded != 0)
            or (status == "REFUNDED" and refunded != expected.amount_minor)
            or (status == "REFUNDED_PARTIALLY" and not 0 < refunded < expected.amount_minor)):
        raise FiscalWireError("Refund amount/status mismatch")
    return PaymentReadback(operation_id, status, approval_id, tuple(refunds))
