"""Clock precision for local court hearing slots; never invent midnight."""
from datetime import datetime

def event_slot(day, clock):
    try:
        d=datetime.strptime(day, "%d.%m.%Y")
    except (TypeError, ValueError):
        return None
    try:
        t=datetime.strptime((clock or "").strip(), "%H:%M")
        return d.replace(hour=t.hour,minute=t.minute).strftime("%Y-%m-%d %H:%M")
    except (AttributeError, TypeError, ValueError):
        return d.strftime("%Y-%m-%d")

def parse_slot(value):
    if not isinstance(value,str):
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt=datetime.strptime(value,fmt)
            return dt,fmt=="%Y-%m-%d"
        except ValueError:
            pass
    return None

def pending(value, now):
    parsed=parse_slot(value)
    if not parsed:
        return False
    dt,unknown=parsed
    return dt.date()>=now.date() if unknown else dt>=now

def order(value):
    dt,unknown=parse_slot(value)
    return dt.date(),unknown,dt.time()

def within_days(value,now,days):
    parsed=parse_slot(value)
    return bool(parsed and pending(value,now) and (parsed[0].date()-now.date()).days<=days)

def display(value):
    parsed=parse_slot(value)
    if not parsed:
        return value or ""
    dt,unknown=parsed
    return dt.strftime("%d.%m.%Y") + " (время не указано)" if unknown else dt.strftime("%d.%m.%Y %H:%M")

def canonical_next_hearing(value, source_events=()):
    """Normalize legacy scalar clocks for read-only projections.

    A stored midnight alone is not proof of an appointment time; an exact
    timed hearing row is required. A callable supplies rows lazily so other
    slots do not introduce new per-case database queries.
    """
    parsed = parse_slot(value)
    if not parsed:
        if isinstance(value, str) and " " in value:
            # Keep a valid ISO day when only the legacy clock is malformed.
            parsed = parse_slot(value.split(" ", 1)[0])
        if not parsed:
            return None
    dt, unknown = parsed
    if unknown:
        return dt.strftime("%Y-%m-%d")
    exact = dt.strftime("%Y-%m-%d %H:%M")
    if dt.hour or dt.minute:
        return exact
    from .monitor_base import HEARING_RE
    rows = source_events() if callable(source_events) else source_events
    if any(HEARING_RE.search(row["name"] or "") and
           not ("removed" in row.keys() and row["removed"]) and
           event_slot(row["event_date"], row["event_time"]) == exact
           for row in rows):
        return exact
    return dt.strftime("%Y-%m-%d")


def projected_event_clock(row):
    """Keep actual non-hearing history untouched; avoid invalid hearing clocks."""
    from .monitor_base import HEARING_RE
    if not HEARING_RE.search(row["name"] or ""):
        return row["event_time"]
    parsed = parse_slot(event_slot(row["event_date"], row["event_time"]))
    if not parsed or parsed[1]:
        return None
    return parsed[0].strftime("%H:%M")
