"""Default-off, fixture-only composition of the actual checkout kernels.

No transport implementation, real credentials or network. A future reviewed
production adapter must supply authenticated TLS responses from exactly the
bound outbound request, never from browser/webhook input. This composition
has no HTTP route or real entitlement authority.
"""
from dataclasses import dataclass, field
import hashlib

from . import tochka_canonical_settlement_rehearsal as S
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from . import tochka_contract as TC


@dataclass(frozen=True)
class FixtureDirectResponse:
    method: str
    path: str
    request_digest: str
    claim_digest: str
    status: int
    raw: bytes = field(repr=False)
    source: str = "fictional-tls-response"


class ScriptedFixtureTransport:
    """Injected canned responses; no callbacks or external I/O."""
    def __init__(self, *, post, pending_get, approved_get=None):
        self.post = post
        self.pending_get = pending_get
        self.approved_get = approved_get
        self.post_count = 0
        self.get_count = 0

    def send(self, prepared, claim_digest):
        self.post_count += 1
        return FixtureDirectResponse("POST", prepared.endpoint_path, prepared.request_digest,
                                     claim_digest, 200, self.post)

    def get(self, prepared, claim_digest, operation, *, settlement=False):
        self.get_count += 1
        raw = self.approved_get if settlement else self.pending_get
        return FixtureDirectResponse("GET", TC.PAYMENTS + "/" + operation,
                                     prepared.request_digest, claim_digest, 200, raw)


class CheckoutComposition:
    """Fixture context only, absent from app factory and disabled by default."""
    def __init__(self, connection, transport, *, enabled=False, fixture=False):
        if enabled is not True or fixture is not True or type(transport) is not ScriptedFixtureTransport:
            raise P.ProductionProviderDisabled("production_provider_disabled")
        S._gate(connection, fixture)
        self.r = R.PurchaseReservations(connection)
        self.s = S.SettlementRehearsal(connection, fixture=True)
        self.transport = transport

    def _fixture_order(self, prepared):
        S._gate(self.r.c, True)
        if (type(prepared) is not P.PreparedCreate
                or prepared.order.customer_code != S._FIXTURE_CUSTOMER
                or prepared.order.merchant_id != S._FIXTURE_MERCHANT
                or not prepared.order.receipt_email.endswith("@example.invalid")
                or prepared.policy.payment_link_origins != ("https://pay.example.invalid",)):
            raise S.SettlementError("fixture_order_required")

    @staticmethod
    def _verify(response, *, method, path, prepared, claim_digest):
        if (type(response) is not FixtureDirectResponse or response.source != "fictional-tls-response"
                or response.method != method or response.path != path
                or response.request_digest != prepared.request_digest
                or response.claim_digest != claim_digest or type(response.status) is not int
                or response.status != 200 or type(response.raw) is not bytes
                or not 1 <= len(response.raw) <= TC.MAX_JSON):
            raise P.ProviderContractError("fixture_direct_response_mismatch")
        return response.raw

    def create_fixture(self, prepared, token, now):
        self._fixture_order(prepared)
        existing = self.r.readback_link(prepared, token, now)
        if existing is not None:
            return existing
        self.r.reserve(prepared, token, now)
        claim = self.r.claim(prepared, token, now)
        if claim is None:
            # Only current owner may retrieve an existing durable link.
            return self.r.readback_link(prepared, token, now)
        digest = hashlib.sha256(claim.claim_key.encode("ascii")).hexdigest()
        try:
            direct = self.transport.send(prepared, digest)
            post_raw = self._verify(direct, method="POST", path=prepared.endpoint_path,
                                    prepared=prepared, claim_digest=digest)
            tentative = P._parse_created(prepared, post_raw, corroborate=True)
            operation = tentative.operation_id
            pending = self.transport.get(prepared, digest, operation)
            get_raw = self._verify(pending, method="GET", path=TC.PAYMENTS + "/" + operation,
                                   prepared=prepared, claim_digest=digest)
            # Pure check before any durable publication and again transactionally
            # in the reservation journal. No missing identity is synthesized.
            P._corroborate_created(prepared, post_raw, get_raw)
        except (ValueError,TypeError):
            self.r.finalize(prepared, claim, now)
            return None
        self.r.finalize(prepared, claim, now, http_status=200, raw=post_raw,
                        _fixture_corrob=get_raw)
        return self.r.readback_link(prepared, token, now)

    def settle_fixture(self, prepared, now):
        # Server background reconciliation only, not a buyer-supplied payload.
        self._fixture_order(prepared)
        a, o, attempt = self.s._bind(prepared)
        operation = attempt["operation_id"]
        digest = attempt["claim_digest"]
        direct = self.transport.get(prepared, digest, operation, settlement=True)
        raw = self._verify(direct, method="GET", path=TC.PAYMENTS + "/" + operation,
                           prepared=prepared, claim_digest=digest)
        return self.s.reconcile_fixture(prepared, S.FixtureFinancial(raw, now), now)
