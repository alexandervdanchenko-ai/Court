"""Explicit public-registration transition, currently synthetic only.

No existing WSGI or app factory calls this module. Actual public launch remains
unavailable until separately reviewed nonexclusive-license fiscal mapping and
production admission/runtime composition; no setting or request can bypass it.
"""
from dataclasses import dataclass
import re

from . import accounts as AC
from . import registration_acceptance as A
from . import tochka_checkout_quote as Q
from . import tochka_closed_pilot as B
from . import tochka_production_checkout as C
from . import tochka_purchase_reservation as R
from . import tochka_settlement_kernel as K
from .owner_complimentary import has_active_grant


class PublicRegistrationUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class Approval:
    enabled: bool = False
    pilot_order_id: str = ""
    pilot_acceptance_ref: str = ""
    public_release_ref: str = ""
    policy: A.Policy | None = None

    def validate(self):
        if (self.enabled is not True or not isinstance(self.policy,A.Policy)
                or self.pilot_acceptance_ref == self.public_release_ref
                or any(not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9._-]{8,128}",value)
                       for value in (self.pilot_order_id,self.pilot_acceptance_ref,self.public_release_ref))):
            raise PublicRegistrationUnavailable("public_release_not_approved")
        self.policy.validate()


def register_production_public_signup(*args, **kwargs):
    raise PublicRegistrationUnavailable("public_license_fiscal_mapping_and_runtime_unapproved")


def _verify_settled_pilot(connection, order_id):
    """Use canonical durable evidence, not receipt status or browser claims."""
    R._assert_schema(connection,R._SCHEMA)
    R._assert_schema(connection,C._SCHEMA)
    row=connection.execute(f"""SELECT i.consumed_account,a.account_id,a.firm_id,o.amount,o.currency,
        o.period_days,o.mode,o.provider_status,o.refunded_amount,o.credited_until,e.credited_until AS evidence_until,
        e.request_digest,a.request_digest AS auth_digest,p.new_paid_until,p.amount AS ledger_amount,p.provider,
        p.period_days AS ledger_days, p.ext_id,e.payment_id,p.firm_id AS ledger_firm,
        a_quote.registration_id
        FROM ordinary_pilot_invite i
        JOIN {R.AUTH} a ON a.account_id=i.consumed_account
        JOIN payment_orders o ON o.order_id=a.order_id
        JOIN {K.PRODUCTION_EVIDENCE} e ON e.order_id=o.order_id
        JOIN payments p ON p.id=e.ledger_id
        JOIN (SELECT account_id AS registration_id FROM registration_acceptance) a_quote ON a_quote.registration_id=a.account_id
        WHERE i.singleton=1 AND a.order_id=?""",(order_id,)).fetchone()
    if (row is None or row["consumed_account"]!=row["account_id"] or row["registration_id"]!=row["account_id"]
            or (row["amount"],row["currency"],row["period_days"],row["mode"],row["provider_status"],row["refunded_amount"])
                != ("2000.00","RUB",30,"manual","succeeded","0.00")
            or row["credited_until"]!=row["evidence_until"] or row["credited_until"]!=row["new_paid_until"]
            or row["request_digest"]!=row["auth_digest"]
            or (row["ledger_amount"],row["provider"],row["ledger_days"],row["ext_id"],row["ledger_firm"])
                != ("2000.00","tochka",30,row["payment_id"],row["firm_id"])
            or has_active_grant(connection,row["firm_id"])):
        raise PublicRegistrationUnavailable("settled_ordinary_pilot_required")


def configure_fixture_public_signup(app, *, service, quotes, approval, offer_bytes, consent_bytes):
    """Only a temporary testing Flask app after separately approved closed pilot.

    This exercises the eventual switch without installing any route or live
    config. Existing Accounts challenge/verification/rate-limits remain in use.
    """
    if (not B._fixture(app,quotes) or type(service) is not AC.Accounts or service.db is not quotes.c
            or service._owner_enrollment_restricted or service._ordinary_policy is not None
            or service._ordinary_invite is not None or type(approval) is not Approval):
        raise PublicRegistrationUnavailable("isolated_fixture_required")
    approval.validate()
    A.verify_reviewed_document_bytes(approval.policy,offer_bytes,consent_bytes)
    _verify_settled_pilot(service.db,approval.pilot_order_id)
    service._ordinary_public_guard=lambda: app.testing is True
    service._install_ordinary_registration(approval.policy,offer_bytes=offer_bytes,consent_bytes=consent_bytes)
    return service
