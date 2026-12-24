"""Pure projection of published court-card facts into local mobile v5 details.

No DB, network, files, user notes, manually edited parties or transport.
The caller must have an authenticated, encrypted explicit details grant and
must supply only the existing read-only public-card snapshot and event rows.
The legacy snapshot is not cryptographically signed; this is a conservative
provenance filter for the normal CourtMonitor parser-written local database.
"""
from __future__ import annotations

from datetime import datetime
import json
import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit


# Public court-card parser families with monitor._apply_card site_snapshot.
# KAD uses another schema and is deliberately not assumed to have provenance.
_SUDRF = re.compile(r"(?:[a-z0-9-]+\.)+sudrf\.ru\Z")
_MOS = re.compile(r"/(?:mgs|(?:rs|ms)/[a-z0-9-]+)/services/cases/[a-z0-9-]+/details/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_PLAINTIFF = {"ИСТЕЦ", "СОИСТЕЦ", "АДМИНИСТРАТИВНЫЙ ИСТЕЦ"}
_DEFENDANT = {"ОТВЕТЧИК", "СООТВЕТЧИК", "АДМИНИСТРАТИВНЫЙ ОТВЕТЧИК"}
_OTHER = {"ТРЕТЬЕ ЛИЦО", "ПРЕДСТАВИТЕЛЬ", "ПРОКУРОР", "ЗАЯВИТЕЛЬ",
          "ЗАИНТЕРЕСОВАННОЕ ЛИЦО", "ПРЕДСТАВИТЕЛЬ ИСТЦА", "ПРЕДСТАВИТЕЛЬ ОТВЕТЧИКА"}
_REDACTED = re.compile(r"(?:скрыт|обезлич|не публику|не указан|нет данных|информация недоступ|\*{2,}|<[^>]*>)", re.I)
_CONTACT = re.compile(
    r"(?:@|https?://|www\.|\b(?:инн|огрн|снилс|паспорт|адрес|телефон|тел\.|e-mail|email|дата рождения|д\.р\.)\b|"
    r"(?:\+?\d[\s().-]*){7,})", re.I,
)
_HEARING = re.compile(r"^(?!Документ:|Местонахождение).*?(?:заседани|собеседовани|подготовка дела|\bбеседа\b|"
                      r"подготовка к судебному разбирательству)", re.I)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}\Z")


def _source_family(url):
    """A second conservative provenance check after canonical v4 URL validation."""
    try:
        if (not isinstance(url, str) or not 1 <= len(url) <= 512
                or any(not 33 <= ord(ch) <= 126 for ch in url)
                or any(ch in url for ch in ("\\", "%", "#", "@"))):
            return None
        p = urlsplit(url)
        if (p.scheme != "https" or p.username is not None or p.password is not None
                or p.port is not None or p.fragment or p.netloc != p.hostname):
            return None
        if p.hostname in ("mos-gorsud.ru", "www.mos-gorsud.ru") and not p.query and _MOS.fullmatch(p.path):
            return "mos"
        if _SUDRF.fullmatch(p.hostname or "") and p.path == "/modules.php":
            pairs = parse_qsl(p.query, keep_blank_values=True, strict_parsing=True, max_num_fields=12)
            q = dict(pairs)
            if len(q) != len(pairs) or q.get("name") != "sud_delo" or q.get("name_op") != "case":
                return None
            refs = set(q) & {"case_id", "case_uid", "_uid"}
            if len(refs) != 1 or ("delo_id" in q and "_deloId" in q) or ("new" in q and "_new" in q):
                return None
            for key, val in q.items():
                if key in ("name", "name_op"):
                    continue
                if key == "case_id":
                    valid = bool(re.fullmatch(r"[0-9]{1,20}", val)) and int(val) > 0
                elif key in ("case_uid", "_uid"):
                    valid = bool(re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|"
                                              r"[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}", val))
                elif key in ("delo_id", "_deloId", "srv_num"):
                    valid = bool(re.fullmatch(r"[0-9]{1,10}", val)) and int(val) > 0
                elif key in ("new", "_new", "_hideJudge"):
                    valid = val in ("0", "1")
                else:
                    valid = False
                if not valid:
                    return None
            return "sudrf"
    except (TypeError, ValueError):
        return None
    return None


def _text(value):
    """Strict non-control single-line source text; no hidden bidi or controls."""
    if not isinstance(value, str) or any(unicodedata.category(ch).startswith("C") for ch in value):
        return ""
    return " ".join(value.split())


def _name(value):
    name = _text(value)
    if not name or len(name) > 512 or _CONTACT.search(name) or _REDACTED.search(name) or not any(ch.isalpha() for ch in name):
        return ""
    return name


def _stamp(value):
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _case_number(value):
    return _text(value).split("~", 1)[0].strip().casefold()


def _date(value):
    if not isinstance(value, str):
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _hearing_type(name):
    if not _HEARING.search(name):
        return None
    low = name.casefold()
    if "предварительн" in low and "заседани" in low:
        return "preliminary"
    if "собеседован" in low:
        return "interview"
    if re.search(r"\bбеседа\b", low):
        return "conversation"
    if "подготовка" in low:
        return "preparation"
    if "заседани" in low:
        return "hearing"
    return "unknown"


def _hearing(next_hearing, events):
    """Only emit a public event matching the current scheduled hearing."""
    if not isinstance(next_hearing, str):
        return "unknown", None, None, ""
    parts = next_hearing.split(" ")
    if len(parts) not in (1, 2) or not _DATE.fullmatch(parts[0]):
        return "unknown", None, None, ""
    day = _date(parts[0])
    clock = parts[1] if len(parts) == 2 else None
    if not day or (clock is not None and not _TIME.fullmatch(clock)):
        return "unknown", None, None, ""
    candidates = set()
    for row in events:
        # Input is the sidecar's allowlisted public event tuple. Never access
        # result (which encodes notes/basis), case notes, acts or user parties.
        if row.get("removed") != 0 or row.get("missing_since"):
            continue
        name = _text(row.get("name"))
        kind = _hearing_type(name)
        date = _date(row.get("event_date"))
        raw_time = row.get("event_time")
        event_time = None
        if isinstance(raw_time, str) and re.fullmatch(r"\d{1,2}:\d{2}", raw_time):
            try:
                event_time = datetime.strptime(raw_time, "%H:%M").strftime("%H:%M")
            except ValueError:
                pass
        if raw_time not in ("", None) and event_time is None:
            continue
        if kind is None or date != day:
            continue
        # Existing desktop stores unknown time as 00:00. Distinguish it by
        # checking the actual event_time, never copy synthetic midnight.
        if clock and clock != (event_time or "00:00") or clock is None and event_time is not None:
            continue
        room = _text(row.get("place"))
        if len(room) > 512 or _CONTACT.search(room) or _REDACTED.search(room):
            room = ""
        candidates.add((kind, day, event_time, room))
    if len(candidates) == 1:
        return next(iter(candidates))
    # Two competing source rows must not silently pick one room or hearing type.
    return "unknown", None, None, ""


def project_details(*, source_url, case_number, next_hearing, snapshot_raw,
                    check_status, last_checked, last_ok, events=()):
    """Return nested schema5 details, or None if public provenance is unavailable.

    source_url must already be validated by the v4 public card URL allowlist.
    snapshot_raw must come from cases.site_snapshot (never cases.parties).
    events are dict-like rows selected only from this case's parser-written
    events table, not calendar/task rows. No totals are invented.
    """
    if _source_family(source_url) is None or check_status != "ok":
        return None
    checked, ok = _stamp(last_checked), _stamp(last_ok)
    if checked is None or ok is None or ok < checked:
        return None
    if not isinstance(snapshot_raw, str) or not _case_number(case_number):
        return None
    try:
        snap = json.loads(snapshot_raw)
    except (TypeError, ValueError, RecursionError):
        return None
    if (not isinstance(snap, dict) or _case_number(snap.get("number")) != _case_number(case_number)
            or snap.get("miss") or not isinstance(snap.get("parties"), list)
            or not isinstance(snap.get("tabs"), list)):
        return None
    plaintiffs, defendants = [], []
    seen = (set(), set())
    party_tab = any("СТОРОНЫ" in _text(t).upper() or "УЧАСТНИК" in _text(t).upper() for t in snap["tabs"])
    complete = party_tab
    for item in snap["parties"]:
        if not isinstance(item, list) or len(item) != 2:
            complete = False
            continue
        role, value = item
        role = _text(role).upper()
        if role in _PLAINTIFF:
            index, dest = 0, plaintiffs
        elif role in _DEFENDANT:
            index, dest = 1, defendants
        else:
            if role not in _OTHER:
                complete = False
            continue
        name = _name(value)
        if not name:
            complete = False
            continue
        key = name.casefold()
        if key not in seen[index]:
            seen[index].add(key)
            dest.append(name)
        else:
            # A duplicate may be an identical name of different parties.
            # Don't invent totals or assert that the list is complete.
            complete = False
    kind, day, clock, room = _hearing(next_hearing, events)
    return {
        "hearing_type": kind, "hearing_date": day, "hearing_time": clock, "room": room,
        "plaintiffs": plaintiffs, "defendants": defendants,
        "participants_complete": bool(complete and plaintiffs and defendants),
    }
