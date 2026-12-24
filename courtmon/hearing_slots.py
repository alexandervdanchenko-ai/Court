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
