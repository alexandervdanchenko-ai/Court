"""Read-only deployment intent for the closed buyer, not an activation authority.

It consumes only non-secret reviewed metadata supplied by an operator. No file,
DB, bank, key, credential, app factory, scheduler or production route is opened.
The current provider contract only supports a service fiscal item. A genuine
nonexclusive software license cannot use that mapping as an inferred substitute.
"""
from dataclasses import dataclass
import hashlib
import json
import re
from . import registration_acceptance as A
from . import tochka_production_readiness as M

_FIELDS=frozenset(("mode","enabled","product","registration_ref","payment_ref","buyer_digest",
    "invitation_expires_at","offer_version","offer_sha256","consent_version","consent_sha256",
    "amount_minor","period_days","currency","payment_mode","auto_renew","auto_refund","receipt_delivery",
    "phase","approved_order_id","approved_request_digest","dispatch_expires_at","provider_metadata",
    "fiscal_review_ref"))
_DIGEST=re.compile(r"[a-f0-9]{64}\Z")
_REF=re.compile(r"[A-Za-z0-9._-]{8,128}\Z")
_ORDER=re.compile(r"order-[a-f0-9]{32}\Z")


@dataclass(frozen=True)
class PilotReadiness:
    intent_valid: bool
    registration_shape_valid: bool=False
    provider_shape_valid: bool=False
    activation_allowed: bool=False
    reason: str="invalid_manifest"


def canonical_digest(manifest):
    """Digest exact operator bytes after strict field validation; never a grant."""
    return hashlib.sha256(json.dumps(manifest,ensure_ascii=True,sort_keys=True,
                                     separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _match(regex,value):
    return type(value) is str and regex.fullmatch(value) is not None


def inspect_intent(manifest, *, manifest_sha256, offer_bytes, consent_bytes, now):
    """Separates shape readiness from actual permission. Always activation=False.

    Phase 'invite' deliberately cannot contain provider/order data. Phase 'order'
    follows buyer consent and requires exact pinned canonical order and request
    digest, time-bounded dispatch and existing transport metadata. Both remain
    unavailable for live composition until actual license fiscal semantics are
    reviewed and implemented. Return fixed codes, never payloads/IDs/PII.
    """
    if type(manifest) is not dict or set(manifest)!=_FIELDS or type(now) is not int:
        return PilotReadiness(False,reason="configuration_fields")
    m=manifest
    try:
        if not _match(_DIGEST,manifest_sha256) or canonical_digest(m)!=manifest_sha256:
            return PilotReadiness(False,reason="manifest_integrity")
    except (ValueError,TypeError,RecursionError):
        return PilotReadiness(False,reason="manifest_integrity")
    if (m["mode"]!="closed_single_buyer" or m["enabled"] is not False or
            m["product"]!="nonexclusive_software_license_30d" or
            not _match(_REF,m["registration_ref"]) or not _match(_REF,m["payment_ref"])
            or m["registration_ref"]==m["payment_ref"] or not _match(_DIGEST,m["buyer_digest"]) or
            type(m["invitation_expires_at"]) is not int or not now<m["invitation_expires_at"]<=now+86400):
        return PilotReadiness(False,reason="admission_scope")
    if ((m["amount_minor"],m["period_days"],m["currency"],m["payment_mode"],m["receipt_delivery"])
            !=(200000,30,"RUB","manual_sbp","bank") or type(m["amount_minor"]) is not int
            or type(m["period_days"]) is not int or m["auto_renew"] is not False or m["auto_refund"] is not False):
        return PilotReadiness(False,reason="commercial_terms")
    try:
        policy=A.Policy(True,m["offer_version"],m["offer_sha256"],m["consent_version"],m["consent_sha256"])
        A.verify_reviewed_document_bytes(policy,offer_bytes,consent_bytes)
        if max(len(offer_bytes),len(consent_bytes))>256*1024:
            raise ValueError()
        offer_bytes.decode("utf-8"); consent_bytes.decode("utf-8")
    except (ValueError,TypeError,UnicodeError):
        return PilotReadiness(False,reason="reviewed_documents")
    if m["phase"]=="invite":
        if any(m[k] is not None for k in ("approved_order_id","approved_request_digest","dispatch_expires_at",
                                          "provider_metadata","fiscal_review_ref")):
            return PilotReadiness(False,True,reason="premature_payment_authority")
        return PilotReadiness(True,True,reason="awaiting_verified_buyer_and_fiscal_review")
    if (m["phase"]!="order" or not _match(_ORDER,m["approved_order_id"])
            or not _match(_DIGEST,m["approved_request_digest"]) or type(m["dispatch_expires_at"]) is not int
            or not now<m["dispatch_expires_at"]<=now+86400 or not _match(_REF,m["fiscal_review_ref"])):
        return PilotReadiness(False,True,reason="order_scope")
    p=m["provider_metadata"]
    if not M.inspect_metadata(p).metadata_valid:
        return PilotReadiness(False,True,reason="provider_metadata_invalid")
    if ((p["amount_minor"],p["period_days"],p["terms_version"],p["terms_sha256"],p["approval_ref"])
            !=(200000,30,m["offer_version"],m["offer_sha256"],m["payment_ref"])):
        return PilotReadiness(False,True,True,reason="provider_terms_mismatch")
    # The existing provider parser admits only service. The chosen product
    # is use of software rights, so this is not an allowed production mapping.
    # A caller-supplied fiscal approval ref cannot override the missing enum.
    return PilotReadiness(True,True,True,reason="nonexclusive_license_fiscal_mapping_unsupported")


def compose_production_runtime(*args, **kwargs):
    """Closed until an independently reviewed later implementation exists."""
    raise RuntimeError("closed_buyer_production_runtime_not_approved")
