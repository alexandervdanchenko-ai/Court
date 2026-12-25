"""Read-only local judicial projection for the personal desktop calendar.

Not an ICS/CalDAV/Gist feed. No publication, worker, monitoring, database
migration or automatic write. Court history remains in the source database.
Local IDs are not global court IDs, nor proof that a rescheduled row is the
same hearing. The UI must resolve case_ref against the current profile.
"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import html
import json
import re
from urllib.parse import urlsplit

from . import deadlines as DL
from .internal_calendar import PAST_COURT_DAYS, PROCEDURAL_LABELS
from .monitor_base import HEARING_RE
from .calendar_sync import instance_label
from .display import court_short, initials

MSK = timezone(timedelta(hours=3))


def _get(row, key, default=None):
    return row[key] if key in row.keys() else default


def _case_ref(row):
    value = _get(row, "id")
    return str(value) if type(value) is int and 0 < value < 2**63 else None


def _row_uid(ref, row, index):
    rid = _get(row, "id")
    if type(rid) is int and rid > 0:
        # ekey includes original event date/clock; do not identify a rescheduled
        # row by a guessed immutable hearing ID. Detected_at mitigates ID reuse.
        payload = (_get(row, "detected_at"), _get(row, "ekey"), row["name"],
                   row["event_date"], row["event_time"])
        label, source = f"row-{rid}", "local_row"
    else:
        # Retain separate occurrences when source IDs are missing.
        payload = (row["name"], row["event_date"], row["event_time"],
                   row["result"], _get(row, "place"))
        label, source = f"snapshot-{index}", "snapshot_only"
    digest = sha256(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:24]
    return f"hearing-{ref}-{label}-{digest}@courtmonitor-local", source


def _arbitration(row):
    # KAD's movement date is usually the act date, not the assigned hearing.
    # Treat cases without a reliable KAD URL but clearly labelled arbitrazh
    # court conservatively too. Use only explicit next_hearing.
    try:
        host = urlsplit(_get(row, "url") or "").hostname
    except ValueError:
        host = None
    return host == "kad.arbitr.ru" or "арбитраж" in (_get(row, "court_name") or "").casefold()


def _procedural_type(name):
    """Only assert a procedural type expressly named by this source row."""
    text = " ".join((name or "").casefold().replace("ё", "е").split())
    specific = []
    if re.search(r"предварительн\w*[^.;]*заседан", text):
        specific.append("preliminary")
    if re.search(r"\bбесед\w*\b", text):
        specific.append("conversation")
    if "собеседовани" in text:
        specific.append("interview")
    if len(specific) == 1:
        return specific[0]
    if specific:
        return "unknown"
    if re.search(r"подготовк\w*\s+(?:дела|к судебному разбирательству)", text):
        return "preparation"
    return "hearing" if "заседан" in text else "unknown"


def _room(row):
    # Only an explicit room field on this row. No guess from result text or
    # fallback to another hearing's last-known room.
    return (_get(row, "place") or "").strip()


def _local_day(today):
    if today is None:
        return datetime.now(MSK).date()
    if isinstance(today, datetime):
        return today.astimezone(MSK).date() if today.utcoffset() is not None else today.date()
    if type(today) is date:
        return today
    raise ValueError("Invalid calendar day")


def collect_internal(db, today=None, *, past_days=PAST_COURT_DAYS):
    """Project active-case hearings and open deadlines. No source mutation.

    Only court hearings older than the local 30-day window are omitted; open
    overdue deadlines remain independently visible. A caller can request a
    two-day history buffer for a different display timezone; project_calendar
    then applies its exact visible window.
    """
    from .bot_views import defn
    if type(past_days) is not int or not 0 <= past_days <= 366:
        raise ValueError("Invalid calendar history window")
    day = _local_day(today)
    cutoff = date.fromordinal(max(1, day.toordinal()-past_days))
    out = []
    cases = []
    for c in db.cases():
        ref = _case_ref(c)
        if ref is not None and (_get(c, "state") or "") != "Архив":
            cases.append((c, ref, _arbitration(c)))
    # One ordered, bounded read for each 100 ordinary case histories. No cache
    # crosses refreshes; legacy/fake adapters without the batch API still work.
    batch_method = getattr(db, "iter_calendar_events", None)
    batches = iter(batch_method(c["id"] for c, _, is_arb in cases if not is_arb)) if callable(batch_method) else None
    for c, ref, is_arb in cases:
        num = (c["number"] or c["uid"] or "дело").split("~")[0].strip()
        who = html.unescape(re.sub(r"<[^>]+>", "", defn(c)))
        cands = []
        if is_arb:
            from . import kad_calendar
            kad_rows = kad_calendar.rows_for_case(c)
            if kad_rows is not None:
                out.extend(kad_calendar.project(c,kad_rows,ref,who,cutoff))
                continue
        if is_arb:
            rows = ()
        elif batches is None:
            rows = db.events(c["id"])
        else:
            try:
                case_id, rows = next(batches)
            except StopIteration as exc:
                raise ValueError("Incomplete calendar event batch") from exc
            if type(case_id) is not int or case_id != c["id"]:
                raise ValueError("Calendar event batch identity mismatch")
        for index, ev in enumerate(rows):
            name = ev["name"] or ""
            if not HEARING_RE.search(name) or re.match(r"^\s*(?:вынесен[оа]?|определени[ея])\b", name, re.I):
                # A procedural determination may mention a hearing; its row
                # date is not itself an asserted appointment.
                continue
            try:
                dt = datetime.strptime(ev["event_date"], "%d.%m.%Y")
            except (TypeError, ValueError):
                continue
            if dt.date() < cutoff:
                continue
            clock = (ev["event_time"] or "").strip()
            unknown = not clock
            if clock:
                try:
                    parsed = datetime.strptime(clock, "%H:%M")
                    dt = dt.replace(hour=parsed.hour, minute=parsed.minute)
                except (TypeError, ValueError):
                    unknown = True
            uid, source = _row_uid(ref, ev, index)
            cands.append((dt, unknown, ev["name"], ev["result"] or "", _room(ev),
                          uid, source, _get(ev, "missing_since")))
        if c["next_hearing"]:
            raw = c["next_hearing"].strip()
            uid = f"hearing-{ref}-next-slot@courtmonitor-local"
            try:
                dt = datetime.strptime(raw, "%Y-%m-%d %H:%M")
                # The older scalar next_hearing may contain synthetic midnight.
                unknown = dt.hour == dt.minute == 0 and not any(
                    other == dt and not missing for other, missing, *_ in cands)
                cands.append((dt, unknown, "Судебное заседание", "", "", uid, "case_next_slot", None))
            except ValueError:
                try:
                    dt = datetime.strptime(raw, "%Y-%m-%d")
                    cands.append((dt, True, "Судебное заседание", "", "", uid, "case_next_slot", None))
                except ValueError:
                    pass
        seen = set()
        for dt, unknown, name, result, room, uid, source, missing in cands:
            if dt.date() < cutoff:
                continue
            key = (dt.date(), None if unknown else dt.time())
            # Distinct exact source rows remain separate, even at same minute.
            # Only a scalar summary with exact matching precision is redundant.
            if source == "case_next_slot" and key in seen:
                continue
            seen.add(key)
            h = room
            if h and not re.search(r"зал|каб", h, re.I):
                h = "зал " + h
            desc = [f"Дело № {num}", who]
            if c["client"]:
                desc.append(f"Доверитель: {c['client']}")
            if c["judge"]:
                desc.append(f"Судья: {initials(c['judge'])}")
            if result and result.strip() != room.strip():
                desc.append("Сведения суда: " + result)
            if unknown:
                desc.append("Время заседания не указано судом. Проверьте карточку дела.")
            else:
                desc.append("Время по данным суда; часовой пояс не указан. Отображение по МСК.")
            if _get(c, "url"):
                desc.append(c["url"])
            side = who.split(": ",1)[-1].strip()
            stage = instance_label(c)
            # The scalar slot confirms a generic hearing, not a preliminary
            # hearing or conversation; row-level evidence remains independent.
            procedure = "hearing" if source == "case_next_slot" else _procedural_type(name)
            label = PROCEDURAL_LABELS[procedure]
            identity = f"{side} - {num}" if side else num
            if stage:
                identity = f"{stage} · {identity}"
            summary = f"{label}: {identity}"
            uncertain = bool(missing or (source == "case_next_slot" and
                                          _get(c, "check_status") in ("partial", "error")))
            if source == "case_next_slot":
                desc.append("Идентификатор конкретного заседания не передан.")
            if missing:
                desc.append("Событие временно не найдено; отмена или перенос не подтверждены.")
            elif uncertain:
                desc.append("Карточка проверена не полностью; назначение требует проверки.")
            if uncertain:
                summary += " (требуется проверка)"
            if unknown:
                summary += " (время не указано)"
            item = {"uid":uid,"kind":"hearing","case_ref":ref,"source_identity":source,
                    "procedural_type":procedure,"status":"unconfirmed" if uncertain else "open","summary":summary,
                    "location":court_short(c["court_name"] or "")+(f", {h}" if h else ""),
                    "description":"\n".join(x for x in desc if x),
                    "last_checked":_get(c,"last_ok"),"check_status":_get(c,"check_status")}
            if unknown:
                item["all_day"] = dt.date()
            else:
                item.update(start=dt,end=dt+timedelta(hours=1))
            out.append(item)

    if batches is not None:
        try:
            next(batches)
        except StopIteration:
            pass
        else:
            raise ValueError("Unexpected calendar event batch")
    for r in DL.open_deadlines(db):
        due = DL.parse_date(r["due_date"])
        if not due:
            continue
        c = db.case(r["case_id"])
        ref = _case_ref(c) if c and _get(c,"id")==r["case_id"] else None
        num = ((c["number"] if ref else "") or "дело").split("~")[0].strip()
        who = html.unescape(re.sub(r"<[^>]+>", "", defn(c))) if ref else ""
        out.append({"uid":f"deadline-{r['id']}@courtmonitor","kind":"deadline",
                    "case_ref":ref,"source_identity":"local_deadline_row","status":"open",
                    "summary":f"Срок: {r['title']} - {num}","all_day":due,
                    "location":court_short(r["court_name"] or ""),
                    "description":"\n".join(x for x in (who,f"Основание: {r['basis']}" if r["basis"] else "",
                         r["note"] or "",c["url"] if ref and c["url"] else "") if x),
                    "last_checked":_get(c,"last_ok") if ref else None,
                    "check_status":_get(c,"check_status") if ref else None})
    return out
