"""Pure one-time SBP provider wire contract; NOT a payment implementation.

The public Tochka API documents a unique paymentLinkId, not an idempotent
POST or a lookup by that ID. A started request whose outcome is unknown must
be reconciled separately, never blindly sent again. This module has no HTTP,
credential, DB, route, license or receipt-registration authority. Even a
fully valid prepared request and response cannot enable real payment.

Source contract reviewed against:
https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post
https://developers.tochka.com/docs/tochka-api/api/get-payment-operation-info-acquiring-v-1-0-payments-operation-id-get
https://developers.tochka.com/docs/tochka-api/api/get-payment-operation-list-acquiring-v-1-0-payments-get
"""
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
import hashlib
import json
import re
import unicodedata
from urllib.parse import urlsplit

from . import tochka_contract as TC
from .tochka_retailer_fiscal_admission import (
    ExpectedAgency, ReadOnlyContext, FiscalAdmissionError, assess_retailer,
)

CREATE_PATH = "/acquiring/v1.0/payments_with_receipt"
_DIGEST = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z", re.ASCII)
_EMAIL_LOCAL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_{}|~-]+\Z", re.ASCII)


class ProviderContractError(ValueError):
    """Fixed diagnostic codes only; no raw response, receipt email or link."""


class ProductionProviderDisabled(ProviderContractError):
    pass


def _match(value, regex):
    return type(value) is str and regex.fullmatch(value) is not None


def _text(value, maximum):
    return (type(value) is str and 0 < len(value) <= maximum and value == value.strip()
            and all(not unicodedata.category(ch).startswith("C") for ch in value))


def _email(value):
    if type(value) is not str or len(value) > 254 or value.count("@") != 1:
        return False
    local, domain = value.rsplit("@", 1)
    return (0 < len(local) <= 64 and _match(local, _EMAIL_LOCAL)
            and not local.startswith(".") and not local.endswith(".") and ".." not in local
            and _match(domain.lower(), _DOMAIN))


def _origin(value):
    """Exact canonical DNS HTTPS origin; reject userinfo, wildcard, IP and extras."""
    if type(value) is not str or not value.startswith("https://"):
        return False
    host = value[len("https://"):]
    return len(host) <= 253 and _match(host, _DOMAIN)


def _link_allowed(value, origins):
    if not TC._payment_link_shape(value):
        return False
    try:
        # Exact scheme + host match; no suffix matching, no wildcard or
        # alternate textual spelling of the approved origin. :443 is not
        # silently normalized because the reviewed origin is canonical.
        p = urlsplit(value)
        return ("https://" + p.netloc in origins and p.netloc == p.hostname
                and p.path.startswith("/") and not p.path.startswith("//")
                and "\\" not in value)
    except (ValueError, TypeError):
        return False


@dataclass(frozen=True)
class FiscalInstructions:
    """Shape of a future reviewed policy, not proof it was actually approved.

    policy_id and evidence_digest must ultimately come from verified durable
    merchant/fiscal configuration. A user-supplied digest is not authority.
    There are no defaults for tax, VAT, item classification or payment timing.
    Full prepayment requires a separate final-receipt contract, not implemented.
    """
    policy_id: str
    evidence_digest: str
    tax_system: str
    vat_type: str
    payment_object: str
    payment_method: str
    payment_link_origins: tuple[str, ...]

    def __post_init__(self):
        if not _match(self.policy_id, TC._ID) or not _match(self.evidence_digest, _DIGEST):
            raise ProviderContractError("missing_policy_reference")
        if (self.tax_system != "usn_income" or self.vat_type != "none"
                or self.payment_object != "service"):
            raise ProviderContractError("unsupported_fiscal_classification")
        if self.payment_method != "full_payment":
            # Do not assume full_payment is legally correct. This shape is
            # usable only if the written policy selects it. Prepayment needs
            # independent final settlement receipt handling.
            raise ProviderContractError("unsupported_receipt_timing")
        origins = self.payment_link_origins
        if (type(origins) is not tuple or not 1 <= len(origins) <= 8
                or not all(_origin(origin) for origin in origins)
                or len(set(origins)) != len(origins)):
            raise ProviderContractError("missing_or_invalid_link_origins")


@dataclass(frozen=True)
class ProviderOrder:
    """Immutable projection of an already accepted local 30-day order.

    This module does not validate account ownership, offer version, consent
    signature, storage uniqueness or expiry. Those remain the kernel's job.
    """
    customer_code: str
    merchant_id: str
    order_id: str
    amount_minor: int
    period_days: int
    policy_id: str
    consent_digest: str
    purpose: str
    item_name: str
    receipt_email: str = field(repr=False)
    ttl_minutes: int = 30

    def __post_init__(self):
        if not all(_match(value, pattern) for value, pattern in (
            (self.customer_code, TC._CUSTOMER), (self.merchant_id, TC._MERCHANT),
            (self.order_id, TC._ORDER), (self.policy_id, TC._ID),
            (self.consent_digest, _DIGEST),
        )):
            raise ProviderContractError("invalid_order_identity")
        if type(self.amount_minor) is not int or not 0 < self.amount_minor <= 10**12:
            raise ProviderContractError("invalid_amount_minor")
        if type(self.period_days) is not int or self.period_days != 30:
            raise ProviderContractError("invalid_period")
        if not _text(self.purpose, 140) or not _text(self.item_name, 256):
            raise ProviderContractError("invalid_fiscal_description")
        if not _email(self.receipt_email):
            raise ProviderContractError("invalid_receipt_email")
        if type(self.ttl_minutes) is not int or not 1 <= self.ttl_minutes <= 44640:
            raise ProviderContractError("invalid_ttl")


@dataclass(frozen=True)
class PreparedCreate:
    """Pure wire projection, not permission to transmit anything."""
    order: ProviderOrder
    policy: FiscalInstructions

    def __post_init__(self):
        if (type(self.order) is not ProviderOrder or type(self.policy) is not FiscalInstructions
                or self.order.policy_id != self.policy.policy_id):
            raise ProviderContractError("order_policy_mismatch")

    @property
    def endpoint_path(self):
        return CREATE_PATH

    @property
    def production_enabled(self):
        return False

    def body(self):
        # Official generated example expresses RUB as decimal text; never
        # round or convert through float. Return a fresh, ephemeral object.
        o, p = self.order, self.policy
        rubles = f"{o.amount_minor // 100}.{o.amount_minor % 100:02d}"
        return {"Data": {
            "customerCode": o.customer_code, "merchantId": o.merchant_id,
            "paymentLinkId": o.order_id, "amount": rubles, "purpose": o.purpose,
            "paymentMode": ["sbp"], "saveCard": False, "preAuthorization": False,
            "ttl": o.ttl_minutes, "taxSystemCode": p.tax_system,
            "Client": {"email": o.receipt_email},
            "Items": [{
                "name": o.item_name, "amount": rubles, "quantity": 1,
                "vatType": p.vat_type, "paymentMethod": p.payment_method,
                "paymentObject": p.payment_object, "measure": "шт.",
            }],
        }}

    @property
    def request_digest(self):
        # Bind non-wire authority identifiers as well as exact wire values.
        # Store only this digest with a durable attempt; never log the body.
        value = {"path": self.endpoint_path, "body": self.body(),
                 "period_days": self.order.period_days, "consent": self.order.consent_digest,
                 "policy": self.policy.policy_id, "evidence": self.policy.evidence_digest,
                 "link_origins": self.policy.payment_link_origins}
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def prepare_create(order, policy, *, expected, context, customers, retailers):
    """Reuse the pinned retailer check; no bank calls or actual fiscal approval.

    A successful read-only merchant observation is only a precondition. The
    provider remains disabled even when the source wire shape is valid.
    """
    if (type(order) is not ProviderOrder or type(policy) is not FiscalInstructions
            or type(expected) is not ExpectedAgency or type(context) is not ReadOnlyContext
            or order.customer_code != expected.customer_code or order.merchant_id != expected.merchant_id):
        raise ProviderContractError("merchant_order_mismatch")
    try:
        admission = assess_retailer(customers, retailers, expected=expected, context=context)
    except FiscalAdmissionError:
        raise ProviderContractError("retailer_not_confirmed") from None
    if not admission.retailer_admitted or admission.receipt_mode != "payments_with_receipt":
        raise ProviderContractError("retailer_not_confirmed")
    return PreparedCreate(order, policy)


@dataclass(frozen=True)
class CreatedLinkCandidate:
    """Validated CREATED response only; no approval/receipt/access authority."""
    order_id: str
    operation_id: str
    amount_minor: int
    payment_link: str = field(repr=False)

    @property
    def receipt_status(self):
        return "unknown"

    @property
    def can_credit(self):
        return False


def _parse_created(prepared, raw, *, corroborate=False):
    if type(prepared) is not PreparedCreate:
        raise ProviderContractError("invalid_prepared_order")
    o, p = prepared.order, prepared.policy
    value = TC._data(TC._parse_json(raw))
    operation = value.get("operationId")
    # Official Create Payment Operation With Receipt response schema:
    # https://developers.tochka.com/docs/tochka-api/api/create-payment-operation-with-receipt-acquiring-v-1-0-payments-with-receipt-post
    # Data requires purpose, amount, operationId, paymentLink, paymentMode,
    # customerCode, Client.email and Items.{name,amount,quantity}.
    # Fiscal classification echoes are optional, not receipt issuance proof.
    # Require the exact signed-off request policy regardless; when echoed,
    # all values must agree. Keep the stricter order/merchant/status/TTL/
    # preAuthorization business gates; missing identity or lifetime evidence
    # stays in review rather than exposing a possibly misbound payment link.
    if (value.get("status", "CREATED" if corroborate else None) != "CREATED"
            or value.get("customerCode") != o.customer_code
            or ((not corroborate or "merchantId" in value) and value.get("merchantId") != o.merchant_id)
            or ((not corroborate or "paymentLinkId" in value) and value.get("paymentLinkId") != o.order_id)
            or value.get("purpose") != o.purpose
            or TC._minor(value.get("amount")) != o.amount_minor
            or value.get("paymentMode") != ["sbp"]
            or ((not corroborate or "preAuthorization" in value) and value.get("preAuthorization") is not False)
            or ("saveCard" in value and value["saveCard"] is not False)
            or ((not corroborate or "ttl" in value) and (type(value.get("ttl")) is not int or value["ttl"] != o.ttl_minutes))
            or ("taxSystemCode" in value and value["taxSystemCode"] != p.tax_system)
            or not _match(operation, TC._ID)
            or any(value.get(k) for k in ("consumerId", "CofToken", "redirectUrl", "failRedirectUrl", "Supplier"))
            or any(value[k] != "RUB" for k in ("currency", "currencyCode") if k in value)):
        raise ProviderContractError("create_echo_mismatch")
    client, items = value.get("Client"), value.get("Items")
    if (type(client) is not dict or client.get("email") != o.receipt_email
            or type(items) is not list or len(items) != 1 or type(items[0]) is not dict):
        raise ProviderContractError("create_fiscal_echo_mismatch")
    item = items[0]
    qty = item.get("quantity")
    if (item.get("name") != o.item_name or TC._minor(item.get("amount")) != o.amount_minor
            or type(qty) not in (int, Decimal) or qty != 1
            or any(item[k] != expected for k, expected in (
                ("vatType", p.vat_type), ("paymentMethod", p.payment_method),
                ("paymentObject", p.payment_object), ("measure", "шт."))
                if k in item)
            or item.get("Supplier")
            or any(item[k] != "RUB" for k in ("currency", "currencyCode") if k in item)):
        raise ProviderContractError("create_fiscal_echo_mismatch")
    link = value.get("paymentLink")
    if not _link_allowed(link, p.payment_link_origins):
        raise ProviderContractError("unapproved_payment_link_origin")
    return CreatedLinkCandidate(o.order_id, operation, o.amount_minor, link)


def _corroborate_created(prepared, post_raw, get_raw):
    """Pure wire projection; neither byte stream establishes authentication.

    Official GET requires customerCode, createdAt, amount, status,
    operationId, paymentLink, Order. Merchant/order optional on both
    responses; require evidence from at least one, never infer from request.
    A missing POST ttl is not an assertion of bank expiry; app-side expiry
    is bounded independently by durable claim time + requested lifetime.
    """
    candidate = _parse_created(prepared, post_raw, corroborate=True)
    post = TC._data(TC._parse_json(post_raw))
    rows = TC._data(TC._parse_json(get_raw)).get("Operation")
    if type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict:
        raise ProviderContractError("corroboration_ambiguous")
    row = rows[0]
    o, p = prepared.order, prepared.policy
    if (row.get("operationId") != candidate.operation_id
            or row.get("customerCode") != o.customer_code
            or TC._minor(row.get("amount")) != o.amount_minor
            or row.get("paymentLink") != candidate.payment_link
            or row.get("status") != "CREATED" or row.get("Order") != []
            or any(row.get(k) for k in ("paymentType","paymentId","transactionId","paidAt",
                                        "consumerId","CofToken","redirectUrl","failRedirectUrl","Supplier"))
            or any(row[k] != expected for k, expected in (
                ("purpose", o.purpose), ("paymentMode", ["sbp"]),
                ("preAuthorization", False), ("taxSystemCode", p.tax_system),
                ("currency", "RUB"), ("currencyCode", "RUB")) if k in row)):
        raise ProviderContractError("corroboration_mismatch")
    for key, expected in (("merchantId",o.merchant_id),("paymentLinkId",o.order_id)):
        if not (key in post or key in row) or any(v[key] != expected for v in (post,row) if key in v):
            raise ProviderContractError("corroboration_identity")
    TC._utc_time(row.get("createdAt"))
    if "Client" in row:
        if type(row["Client"]) is not dict or row["Client"].get("email") != o.receipt_email:
            raise ProviderContractError("corroboration_client")
    if "Items" in row:
        items=row["Items"]
        if type(items) is not list or len(items)!=1 or type(items[0]) is not dict:
            raise ProviderContractError("corroboration_items")
        item=items[0]
        if (item.get("name") != o.item_name or TC._minor(item.get("amount")) != o.amount_minor
                or type(item.get("quantity")) not in (int,Decimal) or item["quantity"]!=1
                or any(item[k]!=v for k,v in (("vatType",p.vat_type),("paymentMethod",p.payment_method),
                    ("paymentObject",p.payment_object),("measure","шт.")) if k in item)
                or item.get("Supplier")):
            raise ProviderContractError("corroboration_items")
    return candidate


class AttemptPhase(str, Enum):
    RESERVED = "reserved"
    DISPATCH_STARTED = "possibly_sent"
    OPERATION_BOUND = "operation_bound"
    REVIEW = "needs_review"


@dataclass(frozen=True)
class CreateAttempt:
    """Pure expected journal state, not a durable journal or execution permit.

    The production integration must use an atomic durable compare-and-set on
    the immutable order/digest before any future transmission. These
    immutable values alone cannot arbitrate concurrent processes or retries.
    """
    order_id: str
    request_digest: str
    phase: AttemptPhase
    operation_id: str = ""

    def __post_init__(self):
        if (not _match(self.order_id, TC._ORDER) or not _match(self.request_digest, _DIGEST)
                or type(self.phase) is not AttemptPhase):
            raise ProviderContractError("invalid_attempt")
        if self.phase is AttemptPhase.OPERATION_BOUND:
            if not _match(self.operation_id, TC._ID):
                raise ProviderContractError("missing_operation_id")
        elif self.operation_id != "":
            raise ProviderContractError("unexpected_operation_id")


def _bound(attempt, prepared):
    if (type(attempt) is not CreateAttempt or type(prepared) is not PreparedCreate
            or attempt.order_id != prepared.order.order_id
            or attempt.request_digest != prepared.request_digest):
        raise ProviderContractError("attempt_order_mismatch")


def reserve_attempt(prepared):
    if type(prepared) is not PreparedCreate:
        raise ProviderContractError("invalid_prepared_order")
    return CreateAttempt(prepared.order.order_id, prepared.request_digest, AttemptPhase.RESERVED)


def mark_dispatch_started(attempt, prepared):
    """Pure transition to persist BEFORE a future request; no actual send."""
    _bound(attempt, prepared)
    if attempt.phase is not AttemptPhase.RESERVED:
        raise ProviderContractError("resend_not_allowed")
    return CreateAttempt(attempt.order_id, attempt.request_digest, AttemptPhase.DISPATCH_STARTED)


@dataclass(frozen=True)
class CreateOutcome:
    attempt: CreateAttempt
    candidate: CreatedLinkCandidate | None
    reason: str


def classify_create_outcome(attempt, prepared, *, http_status=None, raw=None):
    """Uncertain outcomes never return a dispatchable or retryable state.

    Even a timeout, 4xx/5xx, duplicate response or malformed body is not
    proof the bank did not create an operation. No automatic resend.
    """
    _bound(attempt, prepared)
    if attempt.phase is not AttemptPhase.DISPATCH_STARTED:
        raise ProviderContractError("attempt_not_dispatch_started")
    if type(http_status) is int and http_status == 200:
        try:
            candidate = _parse_created(prepared, raw)
        except (TC.TochkaError, ProviderContractError, ValueError, TypeError):
            pass
        else:
            return CreateOutcome(CreateAttempt(attempt.order_id, attempt.request_digest,
                                               AttemptPhase.OPERATION_BOUND, candidate.operation_id),
                                 candidate, "created_candidate")
    # Never retain raw body/error text, link, email, or an unverified ID.
    return CreateOutcome(CreateAttempt(attempt.order_id, attempt.request_digest, AttemptPhase.REVIEW),
                         None, "creation_outcome_unconfirmed")


@dataclass(frozen=True)
class FinancialObservation:
    status: str
    candidate: TC.TochkaGetCandidate | None = None

    @property
    def receipt_status(self):
        return "unknown"

    @property
    def can_credit(self):
        return False


def observe_known_operation(attempt, prepared, raw):
    """Pure financial GET evidence parser, using the existing strict kernel.

    It does not retrieve the operation, establish an independent receipt or
    grant access. Unknown or contradictory information stays in review.
    """
    _bound(attempt, prepared)
    if attempt.phase is not AttemptPhase.OPERATION_BOUND:
        raise ProviderContractError("operation_not_bound")
    o = prepared.order
    expected = TC.ExpectedOrder(o.customer_code, o.merchant_id, o.order_id,
                                attempt.operation_id, o.amount_minor)
    try:
        response = TC._parse_json(raw)
        status = TC.normalize_status(response, expected)
        candidate = TC.get_payment_candidate(response, expected) if status == "sbp_approved_candidate" else None
        return FinancialObservation(status, candidate)
    except (TC.TochkaError, ValueError, TypeError):
        return FinancialObservation("review")


class DisabledProductionProvider:
    """Deliberately no transport injection, environment toggle or credentials."""

    def create(self, *args, **kwargs):
        raise ProductionProviderDisabled("production_provider_disabled")

    def get_operation(self, *args, **kwargs):
        raise ProductionProviderDisabled("production_provider_disabled")
