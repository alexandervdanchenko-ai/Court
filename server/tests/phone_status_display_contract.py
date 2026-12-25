"""Synthetic-only consumer contract around existing dormant signed status.

No route, remote handshake, credentials persisted, native UI or data grant.
Local admission is independently verified context supplied by trusted tests.
"""
from dataclasses import dataclass
import hmac
import json
import re
from threading import Lock

from admincenter.keys import canonical
from admincenter.mobile_status import (
    issue_mobile_status, verify_mobile_status, _nonce, _time, MAX_TIME,
)
from durable_link_channel_lab import _digest

MAX_STATUS_BYTES = 4096
HEX = re.compile(r"[0-9a-f]{64}\Z")


class StatusUnavailable(ValueError):
    """Fixed diagnostic only; never raw payload, key, identifier or credential."""


def _deny():
    raise StatusUnavailable("Phone status not confirmed") from None


@dataclass(frozen=True, repr=False)
class DisplayAdmission:
    # Same opaque LOCAL scope/session/device/generation shape as existing
    # receiver Admission. Not an addition to the signed status payload.
    account_scope: str
    role: int
    session_digest: str
    device_digest: str
    generation: str
    issued: int
    expires: int
    consent: bool


@dataclass(frozen=True, repr=False)
class StatusRequest:
    nonce: str


@dataclass(frozen=True)
class DisplayStatus:
    state: str
    checked_at: int | None = None
    access_until: int | None = None


UNKNOWN = DisplayStatus("unknown")
OFFLINE = DisplayStatus("unknown_offline")


def _hex(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def _admit(expected, current, now):
    if (type(expected) is not DisplayAdmission or expected.consent is not True
            or type(expected.role) is not int or expected.role != 1
            or not all(_hex(v) for v in (expected.account_scope, expected.session_digest,
                                        expected.device_digest, expected.generation))
            or any(type(v) is not int for v in (expected.issued, expected.expires, now))
            or not 1 <= expected.issued <= now < expected.expires <= MAX_TIME
            or not 0 < expected.expires-expected.issued <= 900
            or current() != expected):
        _deny()


def _bind(expected, raw, device):
    # Existing durable LAB domain digest, not a new token format or remote
    # credential derivation. The actual verified device handshake must supply
    # matching opaque context before using a real client.
    try:
        if (type(raw) is not str or type(device) is not str
                or not hmac.compare_digest(expected.session_digest,_digest("session",raw).hex())
                or not hmac.compare_digest(expected.device_digest,_digest("device",device).hex())):
            _deny()
    except Exception:
        _deny()


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            _deny()
        out[key] = value
    return out


def _parse_wire(raw):
    # Only existing ASCII status fields. Bound structure before parsing.
    # Do NOT parse/canonicalize away duplicate keys before signature checks.
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_STATUS_BYTES:
        _deny()
    quoted, depth = False, 0
    for value in raw:
        if not 32 <= value <= 126 or value == 92:
            _deny()
        if value == 34:
            quoted = not quoted
        elif not quoted:
            if value == 123:
                depth += 1
                if depth > 2:
                    _deny()
            elif value == 125:
                depth -= 1
                if depth < 0:
                    _deny()
            elif value in (91,93):
                _deny()
    if depth or quoted:
        _deny()
    try:
        value = json.loads(raw.decode("ascii"),object_pairs_hook=_unique,
                           parse_constant=lambda _: _deny())
    except Exception:
        _deny()
    if type(value) is not dict:
        _deny()
    return value


def issue_fixture_status(authority, raw, device, nonce, *, expected, current, now,
                         durable_check, key_id, signer):
    """Trusted in-process test issuer; not a new status endpoint or PoP.

    Reuse existing issue_mobile_status and durable admission before/after.
    No issuance during a nested admission transaction. As elsewhere final
    local check cannot retract bytes already delivered.
    """
    try:
        started=now()
        _admit(expected,current,started)
        _bind(expected,raw,device)
        durable_check()
        value=issue_mobile_status(authority,raw,device,nonce,key_id=key_id,signer=signer)
        durable_check()
        finished=now()
        if finished < started:
            _deny()
        _admit(expected,current,finished)
        return canonical(value)
    except Exception:
        _deny()


class ForegroundNonceFence:
    """Synthetic controller-lifetime nonce claim; share across re-pair/rekey.

    This is NOT a durable server nonce store or remote proof. Future native
    callers need an approved CSPRNG and process/restart lifecycle handling.
    """
    def __init__(self):
        self._seen=set()
        self._lock=Lock()

    def claim(self,nonce):
        _nonce(nonce)
        with self._lock:
            if nonce in self._seen:
                _deny()
            self._seen.add(nonce)


class PhoneStatusDisplay:
    """One local context, one outstanding foreground request, display only.

    The caller obtains nonce through approved request/bootstrap logic; real
    remote one-use nonce admission and pinned transport/key are still absent.
    Raw token is passed only transiently to the existing verifier.
    """
    def __init__(self, *, expected, current, now, key_id, verifier, nonce_fence):
        self._expected,self._current,self._now=expected,current,now
        if type(nonce_fence) is not ForegroundNonceFence:
            _deny()
        self._key_id,self._verifier=key_id,verifier
        self._nonce_fence=nonce_fence
        self._last_time=-1
        self._epoch=0
        self._pending=None
        self._shown=UNKNOWN

    def _gate(self,online):
        if online is not True:
            _deny()
        now=self._now()
        _time(now)
        if now < self._last_time:
            _deny()
        _admit(self._expected,self._current,now)
        self._last_time=now
        return now

    def _clear(self):
        self._epoch+=1
        self._pending=None
        self._shown=UNKNOWN

    def begin(self,nonce,*,online):
        self._clear()
        try:
            self._gate(online)
            self._nonce_fence.claim(nonce)
            request=StatusRequest(nonce)
            self._pending=request
            return request
        except Exception:
            self._clear()
            _deny()

    def accept(self,request,wire,raw,device,*,online):
        # A late callback cannot consume a newer request or replace its display.
        if request is not self._pending or request is None:
            return False
        # Spend BEFORE parsing/signature validation: a failed/replayed request
        # cannot become admissible later. No raw bearer saved or emitted.
        epoch=self._epoch
        self._pending=None
        self._shown=UNKNOWN
        try:
            started=self._gate(online)
            _bind(self._expected,raw,device)
            status=verify_mobile_status(_parse_wire(wire),raw,device,request.nonce,
                key_id=self._key_id,now=started,verifier=self._verifier)
            finished=self._gate(online)
            # Status is not a data grant. Local generation may expire before
            # existing authority's signed 60s bound; never extend it.
            end=min(status.access_until,self._expected.expires)
            if not status.checked_at <= finished < end:
                _deny()
            if self._epoch!=epoch or self._pending is not None:
                # A newer foreground request or invalidation won during verify.
                return False
            self._shown=DisplayStatus("confirmed",status.checked_at,end)
            return True
        except Exception:
            if self._epoch==epoch:
                self._clear()
            return False

    def display(self,*,online):
        if online is not True:
            self._clear()
            return OFFLINE
        try:
            now=self._gate(online)
            if (self._shown.state=="confirmed"
                    and self._shown.checked_at <= now < self._shown.access_until):
                return self._shown
        except Exception:
            self._clear()
            return UNKNOWN
        self._shown=UNKNOWN
        return UNKNOWN
