"""Dormant independent-phone status contract. No route, keys, or feature activation.

The status is a short-lived display assertion only. Protected operations must
still reauthorize against MobileAuthority in their own admission transaction.
The signer/verifier are injected trusted local callbacks, never network calls.
"""
from dataclasses import dataclass
import base64
import hashlib
import hmac
import re

from .accounts import Accounts, AuthError
from .keys import canonical
from .mobile_authority import MobileAuthority, Unavailable, _MOBILE, _digest

AUDIENCE = "courtmonitor-commercial-mobile"
STATUS_TTL = 60
MAX_TIME = 4_102_444_800
_KEY_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
_NONCE = re.compile(r"[A-Za-z0-9_-]{22}")
_FIELDS = frozenset(("v", "audience", "key_id", "device_id", "grant_tag", "nonce",
                     "checked_at", "access_until"))


def _deny():
    raise Unavailable("Mobile status unavailable")


def _time(value):
    if type(value) is not int or not 1 <= value <= MAX_TIME:
        _deny()
    return value


def _key_id(value):
    if type(value) is not str or not _KEY_ID.fullmatch(value):
        _deny()
    return value


def _device(value):
    try:
        return Accounts.validate_install_id(value)
    except AuthError:
        _deny()


def _nonce(value):
    if type(value) is not str or not _NONCE.fullmatch(value):
        _deny()
    try:
        data = base64.urlsafe_b64decode(value + "==")
    except (ValueError, TypeError):
        _deny()
    if len(data) != 16 or base64.urlsafe_b64encode(data).decode("ascii").rstrip("=") != value:
        _deny()
    return value


def _grant_tag(raw):
    # Distinct domain from the stored token digest. This is a recipient
    # binding, not another bearer or an authorization credential.
    _digest(raw, _MOBILE)
    return hashlib.sha256(b"courtmon-mobile-status/1\0" + raw.encode("ascii")).hexdigest()


def _signature(value):
    if type(value) is not str or len(value) != 88:
        _deny()
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        _deny()
    if len(data) != 64 or base64.b64encode(data).decode("ascii") != value:
        _deny()
    return data


@dataclass(frozen=True)
class VerifiedMobileStatus:
    checked_at: int
    access_until: int


def issue_mobile_status(authority, raw, device_id, nonce, *, key_id, signer):
    """Build a signed status using the existing authority's atomic admission.

    signer(canonical_payload_bytes) must return exactly 64 signature bytes.
    A future route must supply its pinned, purpose-approved local signer.
    No default signer, server key load or route is provided here.
    """
    if not isinstance(authority, MobileAuthority) or not callable(signer):
        _deny()
    device_id, nonce, key_id = _device(device_id), _nonce(nonce), _key_id(key_id)
    tag = _grant_tag(raw)
    with authority._transaction():
        started = _time(authority.accounts.now())
        identity = authority.authorize_locked(raw, device_id)
        now = _time(authority.accounts.now())
        if now < started or identity.device_id != device_id:
            _deny()
        expires = min(now + STATUS_TTL, _time(identity.access_until))
        if expires <= now or expires > MAX_TIME:
            _deny()
        payload = {"v": 1, "audience": AUDIENCE, "key_id": key_id,
                   "device_id": device_id, "grant_tag": tag, "nonce": nonce,
                   "checked_at": now, "access_until": expires}
        try:
            sig = signer(canonical(payload))
        except Exception:
            _deny()
        if type(sig) is not bytes or len(sig) != 64:
            _deny()
        completed = _time(authority.accounts.now())
        if completed < now or completed >= expires:
            _deny()
        return {"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}


def verify_mobile_status(envelope, raw, device_id, nonce, *, key_id, now, verifier):
    """Verify an already strictly parsed envelope for the current phone request.

    The caller must enforce duplicate-free bounded JSON parsing, pinned origin
    and key, foreground request-generation fencing and one-use nonce
    consumption. verifier(message, raw_signature) must return literal True.
    This result is neither a node grant nor offline authorization.
    """
    device_id, nonce, key_id = _device(device_id), _nonce(nonce), _key_id(key_id)
    tag, now = _grant_tag(raw), _time(now)
    if not callable(verifier) or type(envelope) is not dict or set(envelope) != {"payload", "sig"}:
        _deny()
    p = envelope["payload"]
    if type(p) is not dict or set(p) != _FIELDS:
        _deny()
    if (type(p["v"]) is not int or p["v"] != 1
            or type(p["audience"]) is not str or p["audience"] != AUDIENCE
            or type(p["key_id"]) is not str or p["key_id"] != key_id
            or type(p["device_id"]) is not str or p["device_id"] != device_id
            or type(p["nonce"]) is not str or p["nonce"] != nonce
            or type(p["grant_tag"]) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", p["grant_tag"])
            or not hmac.compare_digest(p["grant_tag"], tag)):
        _deny()
    checked, expires = _time(p["checked_at"]), _time(p["access_until"])
    if not checked <= now < expires or not 0 < expires - checked <= STATUS_TTL:
        _deny()
    sig = _signature(envelope["sig"])
    try:
        valid = verifier(canonical(p), sig)
    except Exception:
        _deny()
    if valid is not True:
        _deny()
    return VerifiedMobileStatus(checked, expires)
