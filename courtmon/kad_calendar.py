"""Structured public KAD appointment observations for the shared calendar.

The ordinary chronology is the source, not publication dates or inferred
bankruptcy disputes. This does not activate the separate bankruptcy adapter.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from . import kad


_ADMIN_KINDS = {"Информация о принятом судебном акте", "Событие"}


def _identity(url, number):
    cid = kad.card_id_from_url(url)
    return (cid, kad.normalize_number(number)) if cid and kad.NUMBER_RE.fullmatch(number or "") else None


def _date(value):
    try:
        return datetime.strptime(value, "%d.%m.%Y").date().isoformat()
    except (ValueError, TypeError):
        return None


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _source_id(value):
    return value if isinstance(value, str) and 0 < len(value) <= 256 and not any(
        c.isspace() or ord(c) < 33 or ord(c) == 127 for c in value) else ""


def _key(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:32]


def collect(card):
    """Use actual header IDs and exact appointment evidence, never generated labels as IDs."""
    entries = {}
    groups = {}
    for rec in card.instances:
        sid = _source_id(rec.get("source_id"))
        if sid:
            groups.setdefault(sid, []).append(rec)
    instances = {sid: matches[0] for sid, matches in groups.items() if len(matches) == 1}

    def add(day, clock, room, iid="", court="", label="", question=None, anchor=""):
        day = _date(day)
        if not day:
            return
        clock = kad.hearing_time(clock) or None
        room, iid, court, label = map(_text, (room, iid, court, label))
        # The key is local, not an official hearing ID. Without a confirmed
        # clock and proceeding, distinguish explicitly observed source rows.
        key = _key(day, clock, room, iid, "" if clock and iid and room else anchor)
        row = entries.setdefault(key, {"key": key, "date": day, "time": clock,
            "room": room, "instance_id": iid, "court": court, "instance": label,
            "questions": [], "status": "open" if iid and court else "unconfirmed"})
        if question and question not in row["questions"]:
            row["questions"].append(question)

    for ev in card.events:
        if not ev.hearing_date:
            continue
        iid = _source_id(ev.instance_id)
        rec = instances.get(iid)
        if rec is None or _text(rec.get("label")) != _text(ev.instance):
            iid = ""
            rec = {}
        q = {"kind": _text(ev.kind), "text": _text(ev.text),
             "source_event_id": _text(ev.ext_id),
             "document_id": kad._card_doc_id(ev.url, card.card_id)}
        anchor = q["source_event_id"] or q["document_id"] or _key(q, ev.date, ev.who)
        add(ev.hearing_date, ev.hearing_time, ev.hearing_place, iid,
            rec.get("source_court", ""), ev.instance, q, anchor)

    # A missing room corroborates one known exact slot only. Conflicting
    # rooms do not prove separate hearings in one proceeding.
    for key, row in list(entries.items()):
        if not row["time"] or not row["instance_id"] or row["room"]:
            continue
        candidates = [x for x in entries.values() if x["room"] and
                      (x["date"], x["time"], x["instance_id"]) ==
                      (row["date"], row["time"], row["instance_id"])]
        if len(candidates) == 1:
            target = candidates[0]
            target["questions"].extend(q for q in row["questions"] if q not in target["questions"])
            del entries[key]

    for index, rec in enumerate(card.instances):
        if not rec.get("next"):
            continue
        d, t, room = kad._hearing_parts(rec["next"])
        iid = _source_id(rec.get("source_id"))
        iid = iid if iid in instances else ""
        if any(x["date"] == _date(d) and x["time"] == (kad.hearing_time(t) or None)
               and iid and x["instance_id"] == iid
               and (not room or x["room"] == _text(room)) for x in entries.values()):
            continue
        add(d, t, room, iid, rec.get("source_court", "") if iid else "",
            rec.get("label", ""), anchor="header:" + str(index))

    for row in entries.values():
        conflicts = [x for x in entries.values() if row["instance_id"] and
                     (x["date"], x["time"], x["instance_id"]) ==
                     (row["date"], row["time"], row["instance_id"])]
        if len(conflicts) > 1:
            row["status"] = "unconfirmed"

    # Existing calendar rows can explicitly supply a date/room, but their
    # label alone cannot establish a proceeding ID or court.
    for index, h in enumerate(card.calendar):
        d, t, room, label = _date(h.date), kad.hearing_time(h.time) or None, _text(h.place), _text(h.instance)
        if any(x["date"] == d and x["time"] == t and (not label or x["instance"] == label)
               and (not room or not x["room"] or x["room"] == room) for x in entries.values()):
            continue
        add(h.date, h.time, h.place, label=label, anchor="calendar:" + str(index))
    return list(entries.values())


def _read(raw, identity):
    try:
        data = json.loads(raw) if raw else {}
        obj = data.get("arb_hearings") if isinstance(data, dict) else None
        if not isinstance(obj, dict) or obj.get("version") != 2 or [obj.get("card_id"), obj.get("number")] != list(identity):
            return None
        rows = obj.get("items")
        if not isinstance(rows, list):
            return None
        for r in rows:
            if not isinstance(r, dict) or not re.fullmatch(r"[a-f0-9]{32}", r.get("key", "")) or r.get("status") not in {"open", "unconfirmed"}:
                return None
            if not all(isinstance(r.get(k), str) for k in ("date", "room", "instance_id", "court", "instance")):
                return None
            if r.get("time") is not None and (not isinstance(r["time"], str) or kad.hearing_time(r["time"]) != r["time"]):
                return None
            if datetime.strptime(r["date"], "%Y-%m-%d").date().isoformat() != r["date"]:
                return None
            if not isinstance(r.get("questions"), list) or not all(isinstance(q, dict) and
                    all(isinstance(q.get(k), str) for k in ("kind", "text", "source_event_id", "document_id"))
                    for q in r["questions"]):
                return None
        return rows if len({r["key"] for r in rows}) == len(rows) else None
    except (ValueError, TypeError, KeyError):
        return None


def snapshot(card, current, pending):
    identity = _identity(current["url"], current["number"])
    if (not identity or identity != _identity(card.url, card.number) or
            card.card_id.lower() != identity[0] or card.partial or not getattr(card, "chronology_complete", False)):
        return None
    raw = pending.get("site_snapshot", current["site_snapshot"])
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    previous = _read(raw, identity)
    items = collect(card)
    if previous is not None:
        known = {x["key"] for x in items}
        items.extend({**x, "status": "unconfirmed"} for x in previous if x["key"] not in known)
    elif not items:
        return None  # preserve legacy explicit scalar slot
    value = {"version": 2, "card_id": identity[0], "number": identity[1], "items": items}
    if value == data.get("arb_hearings"):
        return None
    data["arb_hearings"] = value
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def rows_for_case(case):
    identity = _identity(case["url"], case["number"])
    if not identity or "site_snapshot" not in case.keys():
        return None
    return _read(case["site_snapshot"], identity)


def matches_scalar(rows, value):
    if not isinstance(value, str) or not value:
        return False
    day, clock = value[:10], value[10:].strip() or None
    return any(r["date"] == day and r["time"] == clock for r in rows)


def project(case, rows, who, cutoff, *, internal=False, public_feed=False):
    from .calendar_sync import _public_room, _public_case_url, _ics_url
    from .display import court_short
    out = []
    for r in rows:
        day = datetime.strptime(r["date"], "%Y-%m-%d")
        if day.date() < cutoff:
            continue
        clock = r["time"]
        questions = [q for q in r["questions"] if q["text"] and q["kind"] not in _ADMIN_KINDS]
        subjects = list(dict.fromkeys(q["text"] for q in questions))
        number = case["number"]
        label = "Заседание"
        if not public_feed and subjects:
            label += ": " + "; ".join(subjects)
        label += " · " + number
        if not clock:
            label += " (время не указано)"
        uncertain = r["status"] != "open" or ("check_status" in case.keys() and case["check_status"] in ("partial", "error"))
        url = _public_case_url(case["url"]) if public_feed else _ics_url(case["url"])
        room = _public_room(r["room"]) if public_feed else r["room"]
        desc = [f"Дело № {number}", who]
        if not public_feed:
            desc.append(r["instance"])
            desc.extend("Вопрос по карточке: " + q["text"] for q in questions)
        if not clock:
            desc.append("Время заседания не указано судом. Проверьте карточку дела.")
        if uncertain:
            label += " (требуется проверка)"
            desc.append("Назначение требует проверки; перенос или отмена не подтверждены.")
        if url:
            desc.append(url)
        uid = f"hearing-{case['id']}-kad-{r['key']}@courtmonitor" + ("-local" if internal else "")
        item = {"uid": uid, "summary": label, "description": "\n".join(x for x in desc if x),
                "location": ", ".join(x for x in (court_short(r["court"]) if r["court"] else "", room) if x),
                "stage": r["instance"] if not public_feed else "", "url": url or "",
                "alarms": ["-PT15H"] if not clock else ["-P1D", "-PT2H"]}
        if internal:
            item.update(kind="hearing", case_ref=str(case["id"]), source_identity="kad_appointment",
                        procedural_type="hearing", status="unconfirmed" if uncertain else "open",
                        source_proceeding_id=r["instance_id"], source_court=r["court"], source_room=r["room"],
                        last_checked=case["last_ok"] if "last_ok" in case.keys() else None,
                        check_status=case["check_status"] if "check_status" in case.keys() else None)
        if clock:
            t = datetime.strptime(clock, "%H:%M")
            dt = day.replace(hour=t.hour, minute=t.minute)
            item.update(start=dt, end=dt + timedelta(hours=1))
        else:
            item["all_day"] = day.date()
        out.append(item)
    return out
