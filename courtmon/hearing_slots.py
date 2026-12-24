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

def projected_next_hearing(case, source_events=()):
    """Canonical read-only clock; retain exact midnight unless unknown row proves legacy placeholder."""
    raw = case["next_hearing"]
    parsed = parse_slot(raw)
    if not parsed and isinstance(raw, str) and " " in raw:
        parsed = parse_slot(raw.split(" ", 1)[0])
    if not parsed:
        return None
    dt, unknown = parsed
    day = dt.strftime("%Y-%m-%d")
    if unknown:
        return day
    exact = dt.strftime("%Y-%m-%d %H:%M")
    if dt.hour or dt.minute:
        return exact
    from . import kad
    if "url" in case.keys() and kad.is_card_url(case["url"] or ""):
        return exact
    from .monitor_base import HEARING_RE
    rows = source_events() if callable(source_events) else source_events
    slots = {event_slot(row["event_date"], row["event_time"]) for row in rows
             if HEARING_RE.search(row["name"] or "")
             and not ("removed" in row.keys() and row["removed"])}
    return day if day in slots and exact not in slots else exact


def projected_event_clock(row):
    """Preserve non-hearing history, never invent a hearing clock."""
    from .monitor_base import HEARING_RE
    if not HEARING_RE.search(row["name"] or ""):
        return row["event_time"]
    parsed = parse_slot(event_slot(row["event_date"], row["event_time"]))
    return parsed[0].strftime("%H:%M") if parsed and not parsed[1] else None
