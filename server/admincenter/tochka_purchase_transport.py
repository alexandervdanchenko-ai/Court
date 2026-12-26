"""One-request rehearsal for Tochka purchase transport; no live I/O.

The current TochkaClient deliberately cannot make a live POST. Keep that
boundary. Future production execution requires separately verified, committed
one-shot durable dispatch authority bound to the exact order/digest, approved
merchant and fiscal instructions (including receipt timing and independent
receipt readback), approved payment-page origin(s), and server-owned credential
and scoped TLS configuration. A PreparedCreate, a CreateAttempt, fixture
journal, environment flag or caller-supplied boolean is NOT such authority.

This module only projects a fictional request and consumes a concrete in-memory
reply. No sockets, tokens, HTTP clients, redirects, proxy, ambient config or
automatic retries. Nothing here may credit or issue a license.
"""
from dataclasses import dataclass, field
import json
import re
import threading

from . import tochka_contract as TC
from . import tochka_provider_contract as P

# Fixed official route, never a caller-controlled base URL, query or method.
PURCHASE_URL = TC.LIVE + P.CREATE_PATH
FIXTURE_CUSTOMER = "1234567ab"
FIXTURE_MERCHANT = "200000000001099"
FIXTURE_ORIGIN = "https://pay.example.invalid"
MAX_FIXTURE_CHUNKS = 1024


class PurchaseTransportError(P.ProviderContractError):
    """Fixed diagnostic codes; never response data, request body or secrets."""


@dataclass(frozen=True)
class SyntheticPost:
    body: bytes = field(repr=False)

    @property
    def url(self):
        return PURCHASE_URL

    @property
    def method(self):
        return "POST"

    @property
    def headers(self):
        # No authorization header in a rehearsal. Never request/load a token.
        return (("Accept", "application/json"), ("Accept-Encoding", "identity"),
                ("Content-Type", "application/json"))


@dataclass(frozen=True)
class SyntheticReply:
    status: int
    url: str = field(repr=False)
    headers: tuple = field(repr=False)
    chunks: tuple = field(repr=False)
    elapsed_ms: int = 0


class RecordingFakeTransport:
    """Concrete, non-network fixture. Each recorder can be consumed once.

    This in-memory limit is not a durable or production dispatch grant.
    """
    def __init__(self, reply):
        if reply is not None and type(reply) is not SyntheticReply:
            raise PurchaseTransportError("invalid_fixture_reply")
        self._reply = reply
        self._calls = 0
        self._record = None
        self._lock = threading.Lock()

    @property
    def calls(self):
        with self._lock:
            return self._calls

    @property
    def record(self):
        with self._lock:
            return self._record

    def _consume(self, request):
        if type(request) is not SyntheticPost:
            raise PurchaseTransportError("invalid_fixture_request")
        with self._lock:
            if self._calls:
                raise PurchaseTransportError("fixture_already_consumed")
            self._calls = 1
            self._record = request
            if self._reply is None:
                raise PurchaseTransportError("fixture_unknown_outcome")
            return self._reply


def _request_projection(prepared, attempt):
    # Reuse the exact immutable order/digest check from the pure provider
    # contract; fictitious identities prevent using actual customer material.
    P._bound(attempt, prepared)
    if attempt.phase is not P.AttemptPhase.DISPATCH_STARTED:
        raise PurchaseTransportError("dispatch_not_started")
    order = prepared.order
    if (order.customer_code != FIXTURE_CUSTOMER or order.merchant_id != FIXTURE_MERCHANT
            or not order.order_id.startswith(("fixture-", "synthetic-"))
            or not order.receipt_email.endswith("@example.invalid")
            or prepared.policy.payment_link_origins != (FIXTURE_ORIGIN,)):
        raise PurchaseTransportError("fixture_identity_required")
    # Body comes only from the verified projection; no path/method/body input.
    expected = prepared.body()
    try:
        raw = json.dumps(expected, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
        if TC._parse_json(raw) != expected:
            raise PurchaseTransportError("fixture_request_mismatch")
    except (TC.TochkaError, ValueError, TypeError, UnicodeError):
        raise PurchaseTransportError("invalid_fixture_request") from None
    return SyntheticPost(raw)


def _bounded_reply(reply):
    """Validate fake raw response under the existing transport's bounds.

    The elapsed value is explicitly a simulated deadline fixture, not a
    measurement of network or OS-level cancellation.
    """
    if (type(reply) is not SyntheticReply or type(reply.status) is not int
            or reply.status != 200 or reply.url != PURCHASE_URL
            or type(reply.elapsed_ms) is not int
            or not 0 <= reply.elapsed_ms < TC.REQUEST_TIMEOUT * 1000
            or type(reply.headers) is not tuple or len(reply.headers) > 64
            or type(reply.chunks) is not tuple or len(reply.chunks) > MAX_FIXTURE_CHUNKS):
        raise PurchaseTransportError("unconfirmed_response")
    headers = {}
    for pair in reply.headers:
        if (type(pair) is not tuple or len(pair) != 2 or type(pair[0]) is not str
                or type(pair[1]) is not str or len(pair[0]) > 128 or len(pair[1]) > 8192
                or not re.fullmatch(r"[A-Za-z0-9-]+", pair[0])
                or any(ord(ch) < 32 or ord(ch) > 126 for ch in pair[1])):
            raise PurchaseTransportError("unconfirmed_response")
        key = pair[0].lower()
        if key in headers:
            raise PurchaseTransportError("unconfirmed_response")
        headers[key] = pair[1]
    if (headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
            or headers.get("content-encoding", "identity").strip().lower() not in ("", "identity")):
        raise PurchaseTransportError("unconfirmed_response")
    length = headers.get("content-length")
    if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length, re.ASCII) or int(length) > TC.MAX_JSON):
        raise PurchaseTransportError("unconfirmed_response")
    raw = bytearray()
    for chunk in reply.chunks:
        if type(chunk) is not bytes or not chunk or len(chunk) > TC.MAX_JSON - len(raw):
            raise PurchaseTransportError("unconfirmed_response")
        raw.extend(chunk)
    if length is not None and len(raw) != int(length):
        raise PurchaseTransportError("unconfirmed_response")
    # The pure classify helper receives raw bytes, preserving strict JSON
    # duplicate-key and exact-decimal rules. Never reserialize bank evidence.
    return bytes(raw)


def rehearse_once(prepared, attempt, fake):
    """A fake exchange only; any missing/invalid reply is ambiguous review."""
    if type(fake) is not RecordingFakeTransport:
        raise PurchaseTransportError("concrete_fixture_required")
    request = _request_projection(prepared, attempt)
    try:
        response = fake._consume(request)
        raw = _bounded_reply(response)
    except PurchaseTransportError:
        return P.classify_create_outcome(attempt, prepared)
    return P.classify_create_outcome(attempt, prepared, http_status=200, raw=raw)


def live_purchase(*args, **kwargs):
    """Hard-disabled until an independently reviewed production integration."""
    raise P.ProductionProviderDisabled("production_provider_disabled")
