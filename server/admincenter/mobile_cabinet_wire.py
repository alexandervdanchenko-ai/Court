"""Offline cabinet assertion verifier; no route, issuance, or grant authority.

This proposed wire contract must be jointly accepted by Android and backend.
It is intentionally not imported by the server runtime. Caller supplies a
purpose-approved pinned public verifier and request context, not a bearer.
"""
from dataclasses import dataclass
import base64
import binascii
import hmac
import json
import re
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

AUDIENCE = "courtmonitor-commercial-mobile-cabinet"
DOMAIN = b"courtmon-phone-cabinet/1\0"
MAX_TIME = 4102444800
FIELDS = frozenset(("v","audience","key_id","device_id","grant_tag","nonce",
                    "email","kind","checked_at","access_until","display_until"))

class CabinetUnavailable(ValueError):
    pass

def _deny():
    raise CabinetUnavailable("Cabinet unavailable")

def _duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _deny()
        result[key] = value
    return result

def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

def _matches(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None

def _nonce(value):
    if not _matches(value, r"[A-Za-z0-9_-]{22}"):
        return False
    return base64.urlsafe_b64encode(base64.urlsafe_b64decode(value+"==")).decode().rstrip("=")==value

def _email(value):
    return (type(value) is str and 3<=len(value)<=254 and value.count("@")==1
            and all(c.isprintable() and not c.isspace() for c in value))

@dataclass(frozen=True, repr=False)
class CabinetRequest:
    key_id: str
    device_id: str
    grant_tag: str
    nonce: str
    email: str

@dataclass(frozen=True, repr=False)
class CabinetAssertion:
    kind: str
    checked_at: int
    access_until: int
    display_until: int

def verify_cabinet_wire(wire, expected, *, now, pinned_key):
    """Validate a read-only display assertion; never authorize another operation.

    Expected identity originates from the current authenticated phone request
    and must be fenced against replacement/nonce replay by its transport.
    """
    if (type(wire) is not bytes or not 1<=len(wire)<=4096
            or type(expected) is not CabinetRequest
            or not isinstance(pinned_key, Ed25519PublicKey)
            or not _matches(expected.key_id,r"[A-Za-z0-9_-]{1,32}")
            or not _matches(expected.device_id,r"[A-Za-z0-9_-]{16,64}")
            or not _matches(expected.grant_tag,r"[a-f0-9]{64}")
            or not _nonce(expected.nonce) or not _email(expected.email)
            or type(now) is not int or not 1<=now<=MAX_TIME):
        _deny()
    try:
        envelope = json.loads(wire.decode("utf-8"), object_pairs_hook=_duplicates,
                              parse_constant=lambda _: _deny())
        if type(envelope) is not dict or set(envelope)!={"payload","sig"}:
            _deny()
        p = envelope["payload"]
        if type(p) is not dict or set(p)!=FIELDS:
            _deny()
        if (type(p["v"]) is not int or p["v"]!=1 or p["audience"]!=AUDIENCE
                or p["key_id"]!=expected.key_id or p["device_id"]!=expected.device_id
                or not _matches(p["grant_tag"],r"[a-f0-9]{64}")
                or not hmac.compare_digest(p["grant_tag"],expected.grant_tag)
                or p["nonce"]!=expected.nonce or p["email"]!=expected.email
                or type(p["kind"]) is not str or p["kind"] not in ("trial","paid","complimentary")):
            _deny()
        checked,end,display=(p[k] for k in ("checked_at","access_until","display_until"))
        if (any(type(t) is not int or not 1<=t<=MAX_TIME for t in (checked,end,display))
                or not checked<=now<display<=end
                or not 0<display-checked<=60 or not 0<end-checked<=30*86400
                or (p["kind"]=="complimentary" and end-checked>15*60)):
            _deny()
        encoded=envelope["sig"]
        if type(encoded) is not str or len(encoded)!=88:
            _deny()
        signature=base64.b64decode(encoded, validate=True)
        if len(signature)!=64 or base64.b64encode(signature).decode()!=encoded:
            _deny()
        pinned_key.verify(signature, DOMAIN+_canonical(p))
        return CabinetAssertion(p["kind"],checked,end,display)
    except (ValueError,TypeError,UnicodeError,RecursionError,binascii.Error,InvalidSignature):
        _deny()
