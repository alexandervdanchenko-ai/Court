"""Dormant KAD mobile detail draft; NOT the active schema-5 LAN projection.

Requires a future parser-written, source-identity/observation-stamped envelope.
Existing arb_parties and arb_hearings snapshots are deliberately not sufficient:
the former can be retained or edited independently, and neither proves atomic
freshness for all fields on the latest successful check.
"""
from datetime import datetime, timedelta
import json
import re
from urllib.parse import urlsplit

from .public_case_details import _name, _text, _CONTACT, _REDACTED, _stamp


CAPABILITY = "kad_public_details_v1"
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.I)
_NUM = re.compile(r"[АA]([0-9]{1,3})-([0-9]+)/([0-9]{4})\Z")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")
_ROLES = {
    "Истец/заявитель": "plaintiff_applicant",
    "Ответчик/должник": "defendant_debtor",
    "Кредитор (заявитель)": "creditor_applicant",
    "Должник": "debtor",
    "Третье лицо": "third_party",
    "Иное лицо": "other_party",
}
_TYPES = {"hearing", "preliminary", "conversation", "interview", "preparation", "unknown"}


def _identity(url, number):
    if not isinstance(url, str) or not isinstance(number, str):
        return None
    if not 1 <= len(url) <= 512 or any(not 33 <= ord(c) <= 126 for c in url):
        return None
    if any(c in url for c in ("%", "\\", "?", "#", "@")):
        return None
    try:
        p = urlsplit(url)
        m = re.fullmatch(r"/Card/([^/]+)", p.path)
        n = _NUM.fullmatch(number)
        if p.scheme != "https" or p.netloc != "kad.arbitr.ru" or p.query or p.fragment:
            return None
        if not m or not _UUID.fullmatch(m.group(1)) or not n:
            return None
        return m.group(1).lower(), "А" + "-".join((n.group(1), n.group(2))) + "/" + n.group(3)
    except (ValueError, TypeError):
        return None


def _safe_id(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else ""


def _label(value):
    s = _text(value)
    return s if s and len(s) <= 512 and not _CONTACT.search(s) and not _REDACTED.search(s) else ""


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        d = datetime.strptime(value, "%Y-%m-%d").date()
        return value if 1900 <= d.year <= 9998 else None
    except ValueError:
        return None


def _hearing(row):
    if not isinstance(row, dict):
        return None
    day = _day(row.get("hearing_date"))
    clock = row.get("hearing_time")
    if day is None or (clock is not None and (not isinstance(clock, str) or not _CLOCK.fullmatch(clock))):
        return None
    kind = row.get("hearing_type")
    if not isinstance(kind, str) or kind not in _TYPES or row.get("observed") is not True:
        return None
    proceeding = _safe_id(row.get("proceeding_id"))
    incoming = _safe_id(row.get("incoming_id"))
    ids = row.get("source_event_ids")
    if not isinstance(ids, list) or not all(_safe_id(i) for i in ids):
        return None
    ids = sorted(set(ids))
    # No fabricated official ID. An actual source proceeding header or an
    # actual source event is required; any nested incoming ID must be observed.
    if not proceeding and not ids:
        return None
    if row.get("proceeding_id") and not proceeding or row.get("incoming_id") and not incoming:
        return None
    return {"hearing_date": day, "hearing_time": clock, "hearing_type": kind,
            "room": _label(row.get("room")), "court": _label(row.get("court")),
            "proceeding_id": proceeding, "proceeding": _label(row.get("proceeding")),
            "incoming_id": incoming, "source_event_ids": ids}


_OBSERVATION_STATE = "kad_mobile_observation"

def _observation_state(data):
    """Local check-generation marker; never part of a mobile response."""
    if not isinstance(data, dict):
        return None
    state = data.get(_OBSERVATION_STATE)
    if (type(state) is not dict or set(state) != {"version", "observation_id", "checked_at", "result"}
            or type(state["version"]) is not int or state["version"] != 1
            or not _safe_id(state["observation_id"])
            or _stamp(state["checked_at"]) is None
            or state["result"] not in ("complete", "unavailable")):
        return None
    return state


def project_kad_public_details(*, source_url, case_number, check_status, last_checked,
                               last_ok, snapshot_raw, capability, explicit_details_grant,
                               now, max_age_minutes):
    """No caller integration. A separate future negotiated mobile capability.

    The caller would need authenticated/encrypted consent, exact case
    selection, the normal allowlisted source URL, and an atomic observation
    stamp from the actual successful source check. A caller-assigned positive
    freshness window is required, in the same PC civil-clock context. Output
    is NOT accepted by existing v5 readers and must never be attached there.
    """
    if capability != CAPABILITY or explicit_details_grant is not True or check_status != "ok":
        return None
    identity = _identity(source_url, case_number)
    checked, ok = _stamp(last_checked), _stamp(last_ok)
    if (identity is None or checked is None or ok != checked or
            not isinstance(now, datetime) or now.tzinfo is not None or
            type(max_age_minutes) is not int or not 1 <= max_age_minutes <= 525600):
        return None
    if now < checked or now - checked > timedelta(minutes=max_age_minutes):
        return None
    if not isinstance(snapshot_raw, str):
        return None
    try:
        raw = json.loads(snapshot_raw)
    except (TypeError, ValueError, RecursionError):
        return None
    obj = raw.get("kad_mobile_public") if isinstance(raw, dict) else None
    if not isinstance(obj, dict) or type(obj.get("version")) is not int or obj["version"] != 1:
        return None
    # Minute timestamps alone are not one observation. A later desktop-only
    # success in that same minute must not freshen an older mobile envelope.
    state = _observation_state(raw)
    if (state is None or state["result"] != "complete"
            or state["observation_id"] != obj.get("observation_id")
            or state["checked_at"] != last_checked):
        return None
    if (_identity(obj.get("source_url"), obj.get("number")) != identity
            or obj.get("source_url") != source_url
            or obj.get("card_id") != identity[0] or obj.get("checked_at") != last_checked):
        return None
    raw_parties, raw_hearings = obj.get("participants"), obj.get("hearings")
    if not isinstance(raw_parties, list) or not isinstance(raw_hearings, list):
        return None
    complete_parties = (obj.get("participants_complete") is True and
                        (bool(raw_parties) or obj.get("participants_explicit_empty") is True))
    complete_hearings = (obj.get("hearings_complete") is True and
                         (bool(raw_hearings) or obj.get("hearings_explicit_empty") is True))
    participants = []
    for party in raw_parties:
        if not isinstance(party, dict):
            complete_parties = False
            continue
        role = party.get("role")
        name = _name(party.get("name"))
        if not isinstance(role, str) or role not in _ROLES or not name:
            complete_parties = False
            continue
        # Identical published names may be different people; preserve both.
        # No INN, address, internal client flags, or source participant IDs.
        participants.append({"role": _ROLES[role], "name": name})

    hearings = []
    for raw_row in raw_hearings:
        row = _hearing(raw_row)
        if row is None:
            complete_hearings = False
            continue
        if any(raw_row.get(k) and not row[k] for k in ("room", "court", "proceeding")):
            complete_hearings = False
        if row not in hearings:
            hearings.append(row)
    # A source event cannot confirm two different slots in the same exact
    # proceeding/incoming scope. Suppress conflicting rows, never pick a winner.
    seen, conflict = {}, set()
    for i, row in enumerate(hearings):
        for eid in row["source_event_ids"]:
            key = row["proceeding_id"], row["incoming_id"], eid
            if key in seen and hearings[seen[key]] != row:
                conflict.update((i, seen[key]))
            else:
                seen[key] = i
    if conflict:
        complete_hearings = False
        hearings = [row for i, row in enumerate(hearings) if i not in conflict]
    return {"schema": CAPABILITY, "case_url": source_url, "case_number": identity[1],
            "checked_at": last_checked, "participants": participants,
            "participants_complete": complete_parties, "hearings": hearings,
            "hearings_complete": complete_hearings}
