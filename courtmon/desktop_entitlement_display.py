"""Volatile, authenticated online entitlement display; not a license authority.

No persisted state, no token storage, no request, no admission or lease mutation.
The only writer is the existing authenticated response application path.
"""
from datetime import datetime, timedelta
import hashlib
import json
import re
import threading
import time

_UNKNOWN = "Уточнить в веб-кабинете"
COMPLIMENTARY_LABEL = "Бессрочный доступ владельца"
_MAX_AGE = 300
_lock = threading.Lock()
_record = None
_KEYS = {"phase", "trial_until", "effective_until", "observed_at"}
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def _dt(value):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise ValueError("Invalid UTC timestamp")
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")


def _optional(value):
    return None if value is None else _dt(value)


def _identity(token, install_id):
    if not isinstance(token, str) or not token or not isinstance(install_id, str) or not install_id:
        raise ValueError("No current session")
    return hashlib.sha256(token.encode("utf-8")).hexdigest(), install_id


def _fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def _signed_dt(payload, field):
    return datetime.strptime(payload[field], "%Y-%m-%d %H:%M:%S")


def discard(token, install_id):
    """Invalidate the old display before a new online check (including failure)."""
    global _record
    try:
        identity = _identity(token, install_id)
    except (TypeError, ValueError):
        return
    with _lock:
        if _record is not None and _record[0] == identity:
            _record = None


def remember(token, install_id, state, projection, payload, now, monotonic=None):
    """Call only after existing signed-state application committed successfully."""
    global _record
    discard(token, install_id)
    try:
        identity = _identity(token, install_id)
        if not isinstance(projection, dict) or set(projection) != _KEYS:
            return
        phase = projection["phase"]
        if not isinstance(phase, str) or phase not in ("trial", "paid", "inactive", "complimentary"):
            return
        observed = _dt(projection["observed_at"])
        trial = _optional(projection["trial_until"])
        effective = _optional(projection["effective_until"])
        if abs(now - observed) > timedelta(seconds=_MAX_AGE):
            return
        fingerprint = None
        deadline = observed + timedelta(seconds=_MAX_AGE)
        if state == "active":
            if (phase not in ("trial", "paid", "complimentary") or not isinstance(payload, dict)
                    or payload.get("session_tag") != identity[0] or payload.get("install_id") != identity[1]
                    or _signed_dt(payload, "issued_at") != observed):
                return
            paid = _signed_dt(payload, "paid_until")
            lease = _signed_dt(payload, "lease_until")
            if phase == "complimentary":
                # Subscription has no billing end. This observation is still
                # bound to the finite, already verified operational permit.
                if (effective is not None or trial is None or observed < trial - timedelta(days=7)
                        or paid != lease or not observed < paid <= observed + timedelta(hours=72)):
                    return
            elif (effective != paid or effective <= observed
                    or (phase == "trial" and (trial is None or effective > trial))):
                return
            fingerprint = _fingerprint(payload)
            deadline = min(deadline, paid, lease)
        elif state != "subscription_inactive" or phase != "inactive" or payload is not None:
            return
        tick = time.monotonic() if monotonic is None else monotonic
        if deadline <= now:
            return
    except (KeyError, TypeError, ValueError, OverflowError):
        return
    with _lock:
        _record = (identity, state, fingerprint, phase, trial, effective, observed, deadline, tick)


def current(token, install_id, blocked, reason, payload, now, monotonic=None):
    """Returns (display text, remaining milliseconds). Unknown is always safe."""
    try:
        identity = _identity(token, install_id)
        tick = time.monotonic() if monotonic is None else monotonic
        with _lock:
            record = _record
        if record is None or record[0] != identity:
            return _UNKNOWN, 0
        _, state, fingerprint, phase, trial, effective, observed, deadline, started = record
        age = tick - started
        if not 0 <= age < _MAX_AGE or now < observed - timedelta(seconds=_MAX_AGE) or now >= deadline:
            return _UNKNOWN, 0
        if state == "active":
            if blocked or reason or not isinstance(payload, dict) or _fingerprint(payload) != fingerprint:
                return _UNKNOWN, 0
        elif not blocked or reason != "subscription_inactive" or payload:
            return _UNKNOWN, 0
        # The record is observation only, never an assertion of current entitlement.
        if phase == "trial":
            label = "Пробный, до " + effective.strftime("%d.%m.%Y %H:%M UTC")
        elif phase == "paid":
            label = "Оплаченный период"
        elif phase == "complimentary":
            label = COMPLIMENTARY_LABEL
        else:
            label = "Неактивен"
        valid_ms = int(min(_MAX_AGE - age, (deadline - now).total_seconds()) * 1000)
        return (label, valid_ms) if valid_ms > 0 else (_UNKNOWN, 0)
    except (KeyError, TypeError, ValueError, OverflowError):
        return _UNKNOWN, 0
