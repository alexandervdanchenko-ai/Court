"""Unregistered, closed one-order production pilot composition.

No app factory registration, no public route or default activation. A reviewed
operator must provision a root-owned pilot manifest, protected rotated JWT and
CA, approve exact canonical order, install reviewed additive schema, and run
the controlled pilot separately. Buyer/webhook values are never direct evidence.
"""
from dataclasses import dataclass

from . import tochka_production_transport as L
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from . import tochka_canonical_settlement_rehearsal as S
from . import tochka_settlement_kernel as K


# Same immutable ledger contract as the exercised kernel, with a different
# table and triggers. Never install the fixture schema on a live database.
_SCHEMA={name.replace("tochka_financial_settlement_rehearsal","tochka_financial_settlement"):
         sql.replace("tochka_financial_settlement_rehearsal","tochka_financial_settlement")
            .replace("fixture settlement","production settlement")
         for name,sql in S._SCHEMA.items()}


def install_pilot_schema(connection,*,transport):
    """Explicit additive operator migration; no startup auto-installation."""
    if type(transport) is not L.ProductionTransport or transport.authority._marker is not L._MARKER:
        raise P.ProductionProviderDisabled("production_provider_disabled")
    journal=R.PurchaseReservations(connection)
    transport._check_database(journal)
    if not connection.in_transaction:
        raise L.LiveTransportError("migration_transaction_required")
    for sql in _SCHEMA.values():
        connection.execute(sql)
    R._assert_schema(connection,_SCHEMA)


@dataclass(frozen=True)
class SettlementResult:
    state: str
    credited_until: str
    receipt_status: str = "not_observed"


class ProductionCheckout:
    def __init__(self,connection,*,transport=None):
        if type(transport) is not L.ProductionTransport or transport.authority._marker is not L._MARKER:
            raise P.ProductionProviderDisabled("production_provider_disabled")
        self.r=R.PurchaseReservations(connection)
        transport._check_database(self.r)
        R._assert_schema(connection,_SCHEMA)
        self.transport=transport

    @classmethod
    def from_protected_pilot(cls,connection,*,enabled=False):
        return cls(connection,transport=L.ProductionTransport.from_protected_pilot(enabled=enabled))

    def dispatch(self,prepared,token):
        """One canonical claim. Link hidden until independently corroborated."""
        now=int(L.time())
        self.transport._bind(prepared)
        self.transport._approved_offer(self.r,prepared)
        link=self.r.readback_link(prepared,token,now)
        if link is not None:
            return link
        self.transport._bind(prepared,dispatch=True)
        # Reconfirm pinned agency, active retailer, SBP and bank receipt flow
        # before consuming a claim. This is read-only transport.
        reservation=self.r.reserve(prepared,token,now)
        if reservation.phase is not P.AttemptPhase.RESERVED:
            return self.r.readback_link(prepared,token,now)
        self.transport._admit(prepared)
        claim=self.r.claim(prepared,token,now)
        if claim is None:
            return self.r.readback_link(prepared,token,now)
        digest=L._digest(claim.claim_key.encode("ascii"))
        try:
            post=self.transport._request(prepared,method="POST",claim_digest=digest,reservations=self.r,claim=claim)
            raw=self.transport._verify(post,prepared,method="POST",claim_digest=digest)
            tentative=P._parse_created(prepared,raw,corroborate=True)
            get=self.transport._request(prepared,method="GET",operation=tentative.operation_id,
                                       claim_digest=digest,reservations=self.r)
            # Do not keep raw POST response, link or candidate until GET has
            # been validated in the atomic durable finalization below.
            finished=max(now,post.observed_at,get.observed_at)
            self.r.finalize(prepared,claim,finished,_live_pair=(self.transport,post,get))
        except (ValueError,TypeError):
            self.r.finalize(prepared,claim,max(now,int(L.time())))
            return None
        return self.r.readback_link(prepared,token,finished)

    def review_original(self,prepared):
        """Operator-only read projection, never unlocks terminal review."""
        return self.transport._review_list(self.r,prepared)

    def reconcile(self,prepared):
        """Independent authenticated GET; one durable 30-day credit, no receipt gate."""
        self.transport._bind(prepared)
        self.r._bound(prepared)
        attempt=self.r._attempt(prepared.order.order_id)
        if attempt is None or attempt["phase"]!="operation_bound":
            raise L.LiveTransportError("operation_not_bound")
        response=self.transport._request(prepared,method="GET",operation=attempt["operation_id"],
            claim_digest=attempt["claim_digest"],reservations=self.r)
        with self.r._tx():
            R._assert_schema(self.r.c,_SCHEMA)
            a,o=self.r._bound(prepared)
            attempt=self.r._attempt(prepared.order.order_id)
            if attempt is None or attempt["phase"]!="operation_bound":
                raise L.LiveTransportError("operation_not_bound")
            raw=self.transport._verify(response,prepared,method="GET",operation=attempt["operation_id"],
                claim_digest=attempt["claim_digest"])
            observation=P.observe_known_operation(self.r._view(attempt),prepared,raw)
            if observation.status == "pending":
                o = prepared.order
                expected = P.TC.ExpectedOrder(o.customer_code, o.merchant_id, o.order_id,
                                              attempt["operation_id"], o.amount_minor)
                if P.TC.is_clean_pending_created(P.TC._parse_json(raw), expected):
                    raise L.LiveTransportError("financial_confirmation_pending")
            if observation.status!="sbp_approved_candidate" or observation.candidate is None:
                raise L.LiveTransportError("financial_confirmation_required")
            now=max(response.observed_at,int(L.time()))
            state,until=K.commit_credit(self.r.c,self.r,K.PRODUCTION_EVIDENCE,a,o,observation.candidate,
                S._moment(now),now,prepared=prepared,live_proof=(self.transport,response))
            return SettlementResult(state,until)
