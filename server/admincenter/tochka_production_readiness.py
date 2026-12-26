"""Non-secret configuration admission. This is not a production authority.

The account-only WSGI stage deliberately denies all payment environment
variables/routes. A subsequent reviewed payment worker may consume trusted
operator metadata and a separate protected systemd credential. This module
validates metadata shape only; it neither reads the credential nor grants
access, issues orders, sends HTTP, writes a DB or enables routing.
"""
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from . import tochka_contract as TC
from . import tochka_provider_contract as P

REQUIRED=frozenset((
    "enabled", "api_base", "customer_code", "merchant_id", "seller_inn",
    "seller_kpp", "policy_id", "policy_evidence_digest", "terms_version",
    "terms_sha256", "approval_ref", "tariff_version", "amount_minor",
    "period_days", "currency", "payment_mode", "auto_renew", "receipt_delivery",
    "tax_system", "vat_type", "payment_object", "payment_method",
    "payment_link_origins", "payment_ttl_minutes", "credential_name",
))


@dataclass(frozen=True)
class Readiness:
    metadata_valid: bool
    activation_allowed: bool = False
    reason: str = "reviewed_production_transport_absent"


def _id(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value, re.ASCII) is not None


def inspect_metadata(metadata):
    """Fail closed with fixed diagnostic codes, no secret or seller outputs.

    A valid shape is not proof of owner/accountant approval, bank retailer
    admission, actual link host or signed production enablement. No environment
    flag or caller-supplied digest can make activation_allowed true.
    """
    if type(metadata) is not dict or set(metadata) != REQUIRED:
        return Readiness(False, reason="configuration_fields")
    m=metadata
    if m["enabled"] is not False:
        return Readiness(False, reason="production_switch_must_remain_off")
    if (m["api_base"] != TC.LIVE
            or not _id(m["customer_code"],r"[A-Za-z0-9]{9}")
            or not _id(m["merchant_id"],r"[0-9]{15}")
            or not _id(m["seller_inn"],r"[0-9]{10}")
            or not _id(m["seller_kpp"],r"[0-9]{9}")):
        return Readiness(False, reason="merchant_configuration")
    if (not all(_id(m[k],r"[A-Za-z0-9_-]{1,128}") and not m[k].lower().startswith(("synthetic-","fixture-"))
                for k in ("policy_id","terms_version","approval_ref"))
            or not all(_id(m[k],r"[0-9a-f]{64}") for k in ("policy_evidence_digest","terms_sha256"))
            or type(m["tariff_version"]) is not int or m["tariff_version"]<1
            or type(m["amount_minor"]) is not int or not 1<=m["amount_minor"]<=10**12
            or type(m["period_days"]) is not int or m["period_days"]!=30
            or (m["currency"],m["payment_mode"],m["auto_renew"],m["receipt_delivery"]) != ("RUB","manual_sbp",False,"bank")
            or m["auto_renew"] is not False):
        return Readiness(False, reason="offer_configuration")
    if (type(m["payment_ttl_minutes"]) is not int or not 1<=m["payment_ttl_minutes"]<=44640
            or m["credential_name"]!="tochka-jwt"):
        return Readiness(False, reason="transport_configuration")
    origins=m["payment_link_origins"]
    if type(origins) is not list:
        return Readiness(False, reason="payment_link_configuration")
    try:
        # Existing fiscal parser validates exact HTTPS origin syntax and enums.
        P.FiscalInstructions(m["policy_id"],m["policy_evidence_digest"],m["tax_system"],
            m["vat_type"],m["payment_object"],m["payment_method"],tuple(origins))
        for origin in origins:
            host=urlsplit(origin).hostname
            if (host in ("example.com","example.org","example.net")
                    or host.endswith((".invalid",".test",".example",".localhost",
                                       ".example.com",".example.org",".example.net"))):
                return Readiness(False, reason="placeholder_link_origin")
    except (ValueError,TypeError):
        return Readiness(False, reason="fiscal_or_origin_configuration")
    return Readiness(True)
