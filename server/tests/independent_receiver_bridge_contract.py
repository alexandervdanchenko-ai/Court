"""Synthetic-only adapter shape for existing Android SharedLinkPageReceiver.

No route, remote handshake, credentials, durable key store, actual publication
or registry writes. The supplied channel callbacks are trusted lab fixtures.
"""
import base64
from dataclasses import dataclass
import hashlib
import json
import re

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from admincenter.keys import canonical
from courtmon import sync
from courtmon.shared_link_view import canonical_link

MAX_PAGE = 512 * 1024
MAX_WIRE = MAX_PAGE + 28  # AES-GCM nonce + tag
MAX_ITEMS = 2048
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
HEX32 = re.compile(r"[0-9a-f]{32}\Z")
FIELDS = frozenset({"snapshot", "revision", "offset", "total", "links", "complete", "next"})


class BridgeRejected(ValueError):
    """Fixed generic diagnostic, never print the packet, link or key."""


def _deny():
    raise BridgeRejected("Shared-link receiver proof not established") from None


@dataclass(frozen=True, repr=False)
class Admission:
    account_scope: str
    role: int
    session_digest: str
    device_digest: str
    generation: str
    issued: int
    expires: int
    consent: bool


@dataclass(frozen=True, repr=False)
class VerifiedPageReply:
    admission: Admission
    request_cursor: str | None
    request_digest: str
    body: bytes


def _hex(value, pattern=HEX64):
    return type(value) is str and pattern.fullmatch(value) is not None


def _integer(value):
    return type(value) is int and 0 <= value < 2**63


def _check(grant, now):
    if (type(grant) is not Admission or grant.consent is not True
            or type(grant.role) is not int or grant.role != 1
            or not all(_hex(v) for v in (grant.account_scope, grant.session_digest,
                                        grant.device_digest, grant.generation))
            or not all(_integer(v) for v in (grant.issued, grant.expires, now))
            or not 0 < grant.issued <= now < grant.expires
            or not 0 < grant.expires-grant.issued <= 900):
        _deny()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _deny()
        result[key] = value
    return result


def _bounded_ascii(raw):
    # This wire is only ASCII envelope/page/URL strings. Reject escapes and
    # excess structure before JSON parsing; duplicate keys then checked.
    if not 1 <= len(raw) <= MAX_PAGE:
        _deny()
    depth, quoted = 0, False
    for value in raw:
        if not 32 <= value <= 126 or value == 92:
            _deny()
        if value == 34:
            quoted = not quoted
        elif not quoted:
            if value in (123, 91):
                depth += 1
                if depth > 3:
                    _deny()
            elif value in (125, 93):
                depth -= 1
                if depth < 0:
                    _deny()
    if depth or quoted:
        _deny()


def _open_response(key, packet):
    if (type(packet) is not str or not 1 <= len(packet) <= 4*((MAX_WIRE+2)//3)
            or len(packet) % 4):
        _deny()
    try:
        combined = base64.b64decode(packet, validate=True)
        if (not 28 < len(combined) <= MAX_WIRE
                or base64.b64encode(combined).decode("ascii") != packet):
            _deny()
        raw = AESGCM(key).decrypt(combined[:12], combined[12:], None)
        _bounded_ascii(raw)
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=_unique,
                         parse_constant=lambda _: _deny())
        # Do not silently normalize arbitrary wire encodings. The existing
        # sync.seal emits compact insertion-order JSON, which can differ from
        # the receiver's sorted canonical format. Preserve exact duplicates
        # rejection BEFORE canonicalizing the authenticated decoded object.
        if json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("ascii") != raw:
            _deny()
        return obj
    except Exception:
        _deny()


def _page_body(obj, digest):
    if type(obj) is not dict or set(obj) != {"reply_to", "result"} or obj["reply_to"] != digest:
        _deny()
    page = obj["result"]
    if (type(page) is not dict or set(page) != FIELDS
            or not _hex(page["snapshot"], HEX32)
            or not all(_integer(page[k]) for k in ("revision", "offset", "total"))
            or page["offset"] > page["total"] or page["total"] > page["revision"]
            or type(page["complete"]) is not bool
            or type(page["links"]) is not list or len(page["links"]) > MAX_ITEMS):
        _deny()
    if (page["complete"] is True and page["next"] is not None
            or page["complete"] is False and not _hex(page["next"])):
        _deny()
    for url in page["links"]:
        if type(url) is not str or canonical_link(url) != url:
            _deny()
    raw = canonical(obj)
    _bounded_ascii(raw)
    return raw


class PhonePageBridge:
    """One read attempt; no generic request, writes, retries or credential API.

    The expected/current authority and key come from a trusted synthetic
    handshake fixture. This is not a remote PoP authorizer or a production
    cryptographic grant factory. A fresh read attempt must begin at cursor None.
    """
    def __init__(self, *, expected, current, now, challenge, exchange,
                 key=None, request_key=None, response_key=None):
        # The older explicit single-key fixture remains a separate test mode.
        # Newer encrypted PoP lab derives separate directional keys; never
        # silently fall back or permit an ambiguous/mixed mode.
        if key is not None:
            if request_key is not None or response_key is not None:
                _deny()
            request_key = response_key = key
        elif (type(request_key) is not bytes or type(response_key) is not bytes
              or request_key == response_key):
            _deny()
        if any(type(k) is not bytes or len(k) != 32 for k in (request_key, response_key)):
            _deny()
        self._expected, self._current, self._now = expected, current, now
        self._request_key, self._response_key = request_key, response_key
        self._challenge, self._exchange = challenge, exchange
        self._time = -1
        self._started = False
        self._next = None
        self._closed = False
        self._seen_nonces = set()
        self._seen_cursors = set()

    def __repr__(self):
        return "<PhonePageBridge redacted>"

    def _gate(self):
        time = self._now()
        _check(self._expected, time)
        if time < self._time or self._current() != self._expected:
            _deny()
        self._time = time

    def fetch_verified(self, cursor):
        if self._closed or (not self._started and cursor is not None) or (
                self._started and (cursor is None or cursor != self._next)):
            self._closed = True
            _deny()
        if cursor is not None and (not _hex(cursor) or cursor in self._seen_cursors):
            self._closed = True
            _deny()
        # Any failure abandons the current read and its continuation; caller
        # must discard staged pages and start a fresh read on current authority.
        self._closed = True
        try:
            self._gate()
            nonce = self._challenge()
            self._gate()
            if not _hex(nonce) or nonce in self._seen_nonces:
                _deny()
            self._seen_nonces.add(nonce)
            if cursor is not None:
                self._seen_cursors.add(cursor)
            packet = sync.seal(self._request_key, [nonce, ["page/1", cursor]])
            digest = hashlib.sha256(packet.encode("ascii")).hexdigest()
            response = self._exchange(packet)  # exactly one call; no retry
            self._gate()
            obj = _open_response(self._response_key, response)
            body = _page_body(obj, digest)
            self._gate()
            self._started = True
            self._next = obj["result"]["next"]
            self._closed = obj["result"]["complete"]
            return VerifiedPageReply(self._expected, cursor, digest, body)
        except Exception:
            _deny()
