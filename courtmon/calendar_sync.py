"""Заседания и процессуальные сроки в календаре: файл iCalendar (.ics) и синхронизация с календарём iCloud
(стандартный «Календарь» iPhone) по протоколу CalDAV.

Для iCloud нужен пароль приложения (appleid.apple.com → «Вход и безопасность» → «Пароли приложений»):
обычный пароль Apple ID по CalDAV не принимается. Программа ведёт отдельный календарь (по умолчанию
«Судебные дела»): добавляет и обновляет события, удаляет ставшие неактуальными; события, созданные вами
вручную в других календарях, не затрагиваются.
"""
import json
import re
import uuid
import unicodedata
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

from . import deadlines as DL
from .lazynet import requests   # requests - при первом сетевом обращении (W6-A, backlog №8)
from .monitor import HEARING_RE

MSK = timezone(timedelta(hours=3))
PRODID = "-//CourtMonitor//Monitoring sudebnyh del//RU"
PAST_DAYS = 14          # прошедшие заседания остаются в календаре две недели


# ---------- события ----------
def _esc(s):
    text = str(s or "").replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_url(value):
    """URI property: preserve valid address bytes, omit raw line/control chars."""
    if not isinstance(value, str) or not value:
        return ""
    if any(ch.isspace() or unicodedata.category(ch) in {"Cc", "Cf", "Cs"} for ch in value):
        return ""
    # Do not apply TEXT escaping or percent-decode a URI.
    return value


def _fold(line):
    """Строки длиннее 75 байт переносятся (RFC 5545, п. 3.1)."""
    b = line.encode("utf-8")
    if len(b) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        cb = ch.encode("utf-8")
        if len(cur) + len(cb) > (75 if not parts else 74):
            parts.append(cur.decode("utf-8")); cur = b""
        cur += cb
    parts.append(cur.decode("utf-8"))
    return "\r\n ".join(parts)


def _utc(dt):
    # Existing court dates are naive Moscow civil time. Aware instants
    # already carry their intended offset or IANA-zone fold.
    if dt.utcoffset() is None:
        dt = dt.replace(tzinfo=MSK)
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


TALK_RE = re.compile(r"беседа|собеседовани|подготовка дела|подготовка к судебному разбирательству", re.I)


def is_talk(name):
    """Подготовка дела к судебному разбирательству (беседа, собеседование) — в календаре «Беседа», а не «Заседание».
    «Вынесено определение о подготовке…» — не мероприятие и сюда не относится."""
    n = name or ""
    return bool(TALK_RE.search(n)) and not re.match(r"\s*вынесено|\s*определени", n, re.I)


def instance_label(c):
    """«Апелляция», «Кассация» или «ВС РФ» для заседаний вышестоящих инстанций, иначе ''."""
    inst = (c["instance"] if "instance" in c.keys() else "") or ""
    if inst == "Апелляция":
        return "Апелляция"
    if inst == "Кассация":
        return "Кассация"
    if inst == "Верховный Суд РФ":
        return "ВС РФ"
    if inst:
        return ""
    url = c["url"] or ""
    try:
        from . import mosgorsud as MG
        if MG.is_mos(url):
            s = MG.section_of(url)
            return "Апелляция" if s.startswith("appeal") else "Кассация" if s.startswith("cassation") else ""
    except Exception:  # noqa
        pass
    court = (c["court_name"] if "court_name" in c.keys() else "") or ""
    if "верховный суд российской" in court.lower():
        return "ВС РФ"
    return "Кассация" if "кассационн" in court.lower() else ""


def collect(db, today=None, *, public_feed=False, public_parties=False, past_days=PAST_DAYS):
    """События существующего ICS/CalDAV/Gist: по умолчанию прежний период и UID."""
    return _collect(db, today, public_feed=public_feed, public_parties=public_parties,
                    past_days=past_days)


def collect_internal(db, today=None, *, past_days=None):
    """Локальный источник внутреннего календаря, отдельный от экспорта.

    UID строки движения устойчив при изменении результата/зала, но НЕ
    обещает тождества заседаний после переноса: DB ekey включает дату/время,
    а ekey не обновляется в db.update_event. Смена даты может создать новую
    строку. Скаляр next_hearing — лишь текущая карточка ближайшего заседания,
    не ID заседания. Не связывать личную запись с этим UID; case_ref —
    локальный ID дела, не глобальный идентификатор и не разрешение на экспорт.
    """
    # Dates in the source are Moscow civil dates; a non-Moscow view can
    # request a two-day look-back buffer before its own exact 30-day filter.
    from .internal_calendar import PAST_COURT_DAYS
    if today is not None and not isinstance(today, datetime):
        from datetime import date
        if type(today) is not date:
            raise ValueError("Invalid calendar day")
        today = datetime.combine(today, datetime.min.time())
    elif today is not None and today.utcoffset() is not None:
        today = today.astimezone(MSK).replace(tzinfo=None)
    return _collect(db, today, past_days=PAST_COURT_DAYS if past_days is None else past_days,
                    internal=True)


def _local_row_uid(case_id, row, index):
    # Local SQLite id is normally available; detected_at + immutable ekey
    # mitigate id reuse after deletion. This identity is neither portable
    # across restored databases nor a guaranteed court-issued hearing ID.
    import hashlib
    keys = row.keys()
    rid = row["id"] if "id" in keys else None
    if type(rid) is int and rid > 0:
        data = (row["detected_at"] if "detected_at" in keys else "",
                row["ekey"] if "ekey" in keys else "",
                row["name"], row["event_date"], row["event_time"])
        label = f"row-{rid}"
        source = "local_row"
    else:
        # Without a source id, retain separate candidates by occurrence:
        # do not collapse unrelated hearings with equal date/time/title.
        data = (row["name"], row["event_date"], row["event_time"], row["result"],
                row["place"] if "place" in keys else "")
        label = f"snapshot-{index}"
        source = "snapshot_only"
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:24]
    return f"hearing-{case_id}-{label}-{digest}@courtmonitor-local", source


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


def _arbitration_case(case):
    """Movement dates of arbitration cases are not appointments.

    The official KAD host or explicitly named arbitrazh court is enough to
    skip movement rows, never enough to accept a structured card identity.
    """
    from urllib.parse import urlsplit
    try:
        host = urlsplit(case["url"] or "").hostname
    except (ValueError, TypeError):
        host = None
    court = (case["court_name"] if "court_name" in case.keys() else "") or ""
    return host == "kad.arbitr.ru" or "арбитраж" in court.casefold()


def _collect(db, today=None, *, public_feed=False, public_parties=False,
             past_days=PAST_DAYS, internal=False):
    if type(past_days) is not int or not 0 <= past_days <= 366:
        raise ValueError("Invalid calendar history window")
    if internal and public_feed:
        raise ValueError("Internal calendar data cannot be a public feed")
    from .bot_views import defn, hall
    from . import kad, kad_calendar
    from .display import court_short, initials
    import html
    today = today or datetime.now(MSK).replace(tzinfo=None)
    day = today.date()
    cutoff = type(day).fromordinal(max(day.toordinal()-past_days,1))
    out = []
    cases = db.cases()
    batches = None
    # Only the internal local calendar uses the bounded event read. Existing
    # ICS/CalDAV/Gist projection and legacy fake adapters retain their path.
    batch_method = getattr(db, "iter_calendar_events", None) if internal else None
    if callable(batch_method):
        cases = list(cases)
        ids = (c["id"] for c in cases if (c["state"] or "") != "Архив"
               and not _arbitration_case(c))
        batches = iter(batch_method(ids))
    for c in cases:
        if (c["state"] or "") == "Архив":
            continue
        num = (c["number"] or c["uid"] or "дело").split("~")[0].strip()
        if public_feed:
            # Do not use editable parties/opponent/client fields in an unlisted Gist.
            who = _public_party_label(c) if public_parties else ""
        else:
            who = re.sub(r"<[^>]+>", "", defn(c))
        seen = set()
        cands = []
        # KAD event_date is the act date, not the assigned hearing. Use only
        # explicit structured appointments or the legacy scalar fallback.
        is_kad = _arbitration_case(c)
        # Conservative classification only skips movement rows. Structured
        # appointments still pass the original card URL + snapshot gate.
        structured = kad_calendar.rows_for_case(c) if kad.is_card_url(c["url"] or "") else None
        if structured is not None:
            out.extend(kad_calendar.project(c, structured, html.unescape(who), cutoff,
                                            internal=internal, public_feed=public_feed))
        if is_kad:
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
            # A determination mentioning a hearing isn't an asserted appointment.
            if not HEARING_RE.search(ev["name"] or "") or re.match(r"^\s*(?:вынесен[оа]?|определени[ея])\b", ev["name"] or "", re.I):
                continue
            try:
                dt = datetime.strptime(ev["event_date"], "%d.%m.%Y")
            except (ValueError,TypeError):
                continue
            if internal and dt.date() < cutoff:
                continue
            clock = (ev["event_time"] or "").strip()
            unknown = not bool(clock)
            if clock:
                try:
                    parsed=datetime.strptime(clock,"%H:%M")
                    dt=dt.replace(hour=parsed.hour,minute=parsed.minute)
                except (ValueError,TypeError):
                    unknown=True
            place = ev["place"] if "place" in ev.keys() else ""
            uid, source = _local_row_uid(c["id"], ev, index) if internal else (None, None)
            missing = ev["missing_since"] if internal and "missing_since" in ev.keys() else None
            cands.append((dt,unknown,ev["name"],ev["result"] or "",place or "",uid,source,missing))
        if c["next_hearing"] and not (structured is not None and kad_calendar.matches_scalar(structured, c["next_hearing"])):
            raw=c["next_hearing"].strip()
            slot_uid = f"hearing-{c['id']}-next-slot@courtmonitor-local" if internal else None
            slot_source = "case_next_slot" if internal else None
            try:
                next_dt = datetime.strptime(raw,"%Y-%m-%d %H:%M")
                # _dt in the older monitor can derive 00:00 for missing
                # clocks. Without an explicit matching court row don't
                # present midnight as an assigned hearing time.
                next_unknown = ((internal or is_kad) and next_dt.hour == next_dt.minute == 0
                                and not any(dt == next_dt and not unknown
                                            for dt, unknown, *_ in cands))
                cands.append((next_dt,next_unknown,"Судебное заседание","","",slot_uid,slot_source,None))
            except ValueError:
                try:
                    cands.append((datetime.strptime(raw,"%Y-%m-%d"),True,"Судебное заседание","","",slot_uid,slot_source,None))
                except ValueError:
                    pass
        for dt, unknown, name, result, place, uid, source, missing in cands:
            key=(dt.date(),None if unknown else dt.time())
            # Preserve distinct local rows even if times overlap. A scalar
            # next_hearing with precisely matching date/time is merely a
            # redundant card summary, not an additional asserted hearing.
            # If precision differs, show the explicitly labelled separate slot.
            if dt.date() < cutoff:
                continue
            if key in seen and (not internal or source == "case_next_slot"):
                continue
            seen.add(key)
            # hall() falls back to another hearing's room. For internal rows
            # only use the exact source's place, no guessed/other hearing room.
            h = _public_room(place) if public_feed else place if (internal or unknown or is_kad) else hall(db,c,dt)
            if h and not re.search(r"зал|каб",h,re.I):
                h="зал "+h
            desc=[f"Дело № {num}",html.unescape(who)]
            if unknown:
                desc.append("Время заседания не указано судом. Проверьте карточку дела.")
            if c["client"] and not public_feed:
                desc.append(f"Доверитель: {c['client']}")
            if c["judge"] and not public_feed:
                desc.append(f"Судья: {initials(c['judge'])}")
            if internal and result and result.strip() != place.strip():
                # Keep the actual source text, including future changes, but
                # do not guess that removal/cancellation occurred.
                desc.append(f"Сведения суда: {result}")
            elif not public_feed and not internal and result and result.split(";")[0].strip() not in (h or "") and (dt.date()<today.date() if unknown else dt<today):
                desc.append(f"Результат: {result}")
            url=_public_case_url(c["url"]) if public_feed else _ics_url(c["url"])
            if url:
                desc.append(url)
            side=html.unescape(who).split(": ",1)[-1].strip()
            stage=instance_label(c)
            if internal:
                from .internal_calendar import PROCEDURAL_LABELS
                procedure = "hearing" if source == "case_next_slot" else _procedural_type(name)
                label = PROCEDURAL_LABELS[procedure]
                identity = f"{side} — {num}" if side else num
                if stage:
                    identity = f"{stage} · {identity}"
                summary = f"{label}: {identity}"
                uncertain = bool(missing or (source == "case_next_slot" and
                                 (structured is not None or ("check_status" in c.keys() and c["check_status"] in ("partial", "error")))))
                if source == "case_next_slot":
                    desc.append("Идентификатор конкретного заседания не передан.")
                if missing:
                    desc.append("Событие временно не найдено; отмена или перенос не подтверждены.")
                elif uncertain:
                    desc.append("Карточка проверена не полностью; назначение требует проверки.")
                if uncertain:
                    summary += " (требуется проверка)"
            else:
                label="Беседа" if is_talk(name) else stage or ("Предв. заседание" if "предвар" in name.lower() else "Заседание")
                summary=f"{label}: {side} — {num}" if side else f"{label}: {num}"
                if source == "case_next_slot":
                    summary = "Ближайшее по карточке: " + summary
                    desc.append("Дата ближайшего заседания из карточки; идентификатор конкретного заседания отсутствует.")
                if is_kad and structured is not None:
                    summary += " (требуется проверка)"
                    desc.append("Назначение из сводной карточки отсутствует среди подтверждённых записей.")
                if missing:
                    summary += " (требуется проверка)"
                    desc.append("Событие временно не найдено при проверке сайта; перенос или отмена не подтверждены.")
            if unknown:
                summary+=" (время не указано)"
            legacy_uid = (f"hearing-{c['id']}-{dt:%Y%m%d}-unknown@courtmonitor" if unknown
                          else f"hearing-{c['id']}-{dt:%Y%m%d%H%M}@courtmonitor")
            item={
                "uid":uid if internal else legacy_uid,
                "summary":summary,"stage":stage,
                "location":court_short(c["court_name"] or "")+(f", {h}" if h else ""),
                "description":"\n".join(x for x in desc if x),
                "alarms":["-PT15H"] if unknown else ["-P1D","-PT2H"],"url":url,
            }
            if internal:
                item.update(kind="hearing",case_ref=str(c["id"]),source_identity=source,
                            procedural_type=procedure,status="unconfirmed" if uncertain else "open",
                            last_checked=c["last_ok"] if "last_ok" in c.keys() else None,
                            check_status=c["check_status"] if "check_status" in c.keys() else None)
            if unknown:
                item["all_day"]=dt.date()  # a reminder, never an invented time of hearing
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
    if public_feed:
        return out
    for r in DL.open_deadlines(db):
        due = DL.parse_date(r["due_date"])
        if not due:
            continue
        c = db.case(r["case_id"])
        num = ((c["number"] if c else "") or "дело").split("~")[0].strip()
        who = re.sub(r"<[^>]+>", "", defn(c)) if c else ""
        url = _ics_url(c["url"] if c else "")
        item = {
            "uid": f"deadline-{r['id']}@courtmonitor",
            "summary": f"⚠ Срок: {r['title']} — {num}",
            "all_day": due,
            "location": court_short(r["court_name"] or ""),
            "description": "\n".join(x for x in (html.unescape(who), f"Основание: {r['basis']}" if r["basis"] else "",
                                                 r["note"] or "", url) if x),
            # за 3 дня и накануне, в 9:00
            "alarms": ["-P2DT15H", "-PT15H"], "url": url,
        }
        if internal:
            item.update(kind="deadline",case_ref=str(r["case_id"]) if c else None,
                        source_identity="local_deadline_row",
                        last_checked=c["last_ok"] if c and "last_ok" in c.keys() else None,
                        check_status=c["check_status"] if c and "check_status" in c.keys() else None)
        out.append(item)
    return out


def vevent(e, stamp=None):
    stamp = stamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VEVENT", f"UID:{e['uid']}", f"DTSTAMP:{stamp}"]
    if e.get("all_day"):
        d = e["all_day"]
        lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", "TRANSP:TRANSPARENT"]
    else:
        lines += [f"DTSTART:{_utc(e['start'])}", f"DTEND:{_utc(e['end'])}"]
    lines += [f"SUMMARY:{_esc(e['summary'])}"]
    if e.get("location"):
        lines.append(f"LOCATION:{_esc(e['location'])}")
    if e.get("description"):
        lines.append(f"DESCRIPTION:{_esc(e['description'])}")
    url=_ics_url(e.get("url"))
    # Retain this edition's existing HTTP(S) scheme gate as well.
    if url.startswith(("https://","http://")):
        lines.append(f"URL:{url}")
    for trig in e.get("alarms", []):
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(e['summary'])}", f"TRIGGER:{trig}", "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


def calendar_text(events, name="Судебные дела", refresh=None):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             f"X-WR-CALNAME:{_esc(name)}", "X-WR-TIMEZONE:Europe/Moscow"]
    if refresh:     # календарь по подписке: как часто клиенту запрашивать обновление
        lines += [f"REFRESH-INTERVAL;VALUE=DURATION:{refresh}", f"X-PUBLISHED-TTL:{refresh}"]
    for e in events:
        lines += vevent(e)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def ics_bytes(db, name="Судебные дела"):
    return calendar_text(collect(db), name).encode("utf-8")


# ---------- CalDAV ----------
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}


class CalDavError(Exception):
    pass


class CalDav:
    def __init__(self, url, user, password, timeout=40):
        self.base = url or "https://caldav.icloud.com/"
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.s.headers.update({"User-Agent": "CourtMonitor CalDAV"})
        self.timeout = timeout

    def _req(self, method, url, body=None, depth=None, ctype="application/xml; charset=utf-8", ok=(200, 201, 204, 207)):
        h = {"Content-Type": ctype}
        if depth is not None:
            h["Depth"] = str(depth)
        try:
            r = self.s.request(method, url, data=body.encode("utf-8") if isinstance(body, str) else body,
                               headers=h, timeout=self.timeout)
        except requests.RequestException as ex:
            raise CalDavError(f"Сервер календаря не отвечает: {ex}")
        if r.status_code == 401:
            raise CalDavError("Сервер календаря отклонил вход: проверьте Apple ID и пароль приложения "
                              "(нужен именно пароль приложения, а не пароль Apple ID).")
        if r.status_code not in ok:
            raise CalDavError(f"Сервер календаря вернул код {r.status_code} ({method}).")
        return r

    def _propfind(self, url, props, depth=0):
        body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>' + props + "</d:prop></d:propfind>")
        r = self._req("PROPFIND", url, body, depth)
        return r.url, ET.fromstring(r.content)

    def calendar_url(self, name):
        from urllib.parse import urljoin
        url, x = self._propfind(self.base, "<d:current-user-principal/>")
        href = x.find(".//d:current-user-principal/d:href", NS)
        if href is None:
            raise CalDavError("Сервер календаря не сообщил адрес учётной записи.")
        principal = urljoin(url, href.text.strip())
        url, x = self._propfind(principal, "<c:calendar-home-set/>")
        href = x.find(".//c:calendar-home-set/d:href", NS)
        if href is None:
            raise CalDavError("Сервер календаря не сообщил адрес календарей.")
        home = urljoin(url, href.text.strip())
        url, x = self._propfind(home, "<d:displayname/><d:resourcetype/>", depth=1)
        for resp in x.findall("d:response", NS):
            is_cal = resp.find(".//d:resourcetype/c:calendar", NS) is not None
            dn = resp.find(".//d:displayname", NS)
            if is_cal and dn is not None and (dn.text or "").strip() == name:
                return urljoin(url, resp.find("d:href", NS).text.strip())
        new = urljoin(home if home.endswith("/") else home + "/", f"{uuid.uuid4()}/")
        body = ('<?xml version="1.0" encoding="utf-8"?><c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                f"<d:set><d:prop><d:displayname>{name}</d:displayname>"
                "<c:supported-calendar-component-set><c:comp name=\"VEVENT\"/></c:supported-calendar-component-set>"
                "</d:prop></d:set></c:mkcalendar>")
        self._req("MKCALENDAR", new, body, ok=(200, 201))
        return new

    def put(self, cal_url, e):
        text = calendar_text([e])
        self._req("PUT", cal_url + _fname(e["uid"]), text, ctype="text/calendar; charset=utf-8", ok=(200, 201, 204))

    def delete(self, cal_url, uid):
        self._req("DELETE", cal_url + _fname(uid), ok=(200, 204, 404))


def _fname(uid):
    return re.sub(r"[^A-Za-z0-9._-]", "_", uid) + ".ics"


def _digest(e):
    import hashlib
    return hashlib.md5(json.dumps({k: str(v) for k, v in e.items()}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sync(db, client=None):
    """Синхронизация с календарём CalDAV. Возвращает (добавлено/обновлено, удалено).
    Отправляются только изменившиеся события (по контрольной сумме)."""
    user, pwd = db.get_setting("caldav_user", ""), db.get_setting("caldav_password", "")
    if not (user and pwd) and client is None:
        raise CalDavError("Не указаны Apple ID и пароль приложения.")
    name = db.get_setting("caldav_calendar", "") or "Судебные дела"
    client = client or CalDav(db.get_setting("caldav_url", ""), user, pwd)
    cal = db.get_setting("caldav_cal_url", "")
    if not cal or db.get_setting("caldav_cal_name", "") != name:
        cal = client.calendar_url(name)
        db.set_setting("caldav_cal_url", cal); db.set_setting("caldav_cal_name", name)
        db.set_setting("caldav_state", "{}")
    try:
        state = json.loads(db.get_setting("caldav_state", "{}") or "{}")
    except ValueError:
        state = {}
    events = collect(db)
    put = removed = 0
    new_state = {}
    for e in events:
        dg = _digest(e)
        new_state[e["uid"]] = dg
        if state.get(e["uid"]) != dg:
            client.put(cal, e); put += 1
    for uid in set(state) - set(new_state):
        client.delete(cal, uid); removed += 1
    db.set_setting("caldav_state", json.dumps(new_state))
    db.set_setting("caldav_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return put, removed


def enabled(db):
    return db.get_setting("caldav_enabled", "0") == "1" and bool(db.get_setting("caldav_user", ""))


# ---------- календарь по ссылке-подписке (без Apple ID) ----------
# Файл календаря публикуется в секретном gist на GitHub (не виден в поиске и в профиле; открыть его можно только по
# ссылке). На iPhone ссылка добавляется как «Календарь по подписке» — Apple ID программе не нужен; одну ссылку могут
# добавить все коллеги. По умолчанию в календаре по ссылке нет ФИО сторон и доверителя — только номер дела, суд,
# зал, судья и ссылка на карточку дела на сайте суда (эти сведения и так опубликованы на сайте суда).
FEED_FILE = "court-calendar.ics"
FEED_REFRESH = "PT1H"
GH_API = "https://api.github.com"


class FeedError(Exception):
    pass


def _feed_key(suffix):
    from . import license as LIC
    return ("cal_feed_commercial_" if LIC.COMMERCIAL_BUILD else "cal_feed_")+suffix


def feed_enabled(db):
    return db.get_setting(_feed_key("enabled"), "0") == "1"


def feed_url(db):
    gid, login = db.get_setting(_feed_key("gist"), ""), db.get_setting(_feed_key("login"), "")
    return f"https://gist.githubusercontent.com/{login}/{gid}/raw/{FEED_FILE}" if gid and login else ""


def webcal_url(db):
    u = feed_url(db)
    return "webcal://" + u.split("://", 1)[1] if u else ""


def _public_case_url(url):
    # Only public court origins: never publish local/GAS authenticated links or
    # credentials contained in URL userinfo, fragments or unknown query fields.
    from urllib.parse import urlsplit, parse_qsl
    url = _ics_url(url)
    try:
        p=urlsplit(url)
        host=p.hostname or ""
        if p.scheme not in ("http","https") or p.username or p.password or p.fragment or p.port:
            return ""
        if any(ord(x)<32 or x.isspace() for x in url) or "\\" in url:
            return ""
        if host=="kad.arbitr.ru":
            from . import kad
            if not kad.is_card_url(url) or p.query:
                return ""
        elif host=="sudrf.ru" or host.endswith(".sudrf.ru"):
            if p.path!="/modules.php":
                return ""
            query=dict(parse_qsl(p.query,keep_blank_values=True))
            allowed={"name","srv_num","delo_id","case_type","case_id","case_uid","new","case_number","number","id","op","judicial_uid","name_op","_uid","_deloid","_new"}
            if query.get("name")!="sud_delo" or query.get("name_op","case")!="case" or any(k.lower() not in allowed for k in query):
                return ""
        elif host in ("mos-gorsud.ru","www.mos-gorsud.ru"):
            if p.query or not re.fullmatch(r"/(?:rs/[a-z0-9-]+|mgs)/services/cases/[a-z0-9-]+/details/[a-z0-9-]+/?",p.path,re.I):
                return ""
        elif host in ("vsrf.ru","www.vsrf.ru"):
            if p.query or not re.fullmatch(r"/lk/practice/claims/[a-z0-9-]+/?",p.path,re.I):
                return ""
        else:
            return ""
        return url
    except (ValueError,TypeError):
        return ""


def _public_party_label(c):
    """At most one unambiguous public-site defendant, never the editable roster."""
    from .display import SECOND_SIDE, HIDDEN_RE, initials, short_org
    import unicodedata
    if not _public_case_url(c["url"]) or "site_snapshot" not in c.keys():
        return ""
    raw = c["site_snapshot"]
    if not isinstance(raw, str) or not raw or len(raw) > 2_000_000:
        return ""
    try:
        roster = json.loads(raw).get("parties")
        if not isinstance(roster, list) or not roster:
            return ""
        defendants = []
        for party in roster:
            # Source rows normally contain role/name (KAD may include an INN).
            # Do not assume malformed rows are harmless or deduplicate namesakes.
            if (not isinstance(party, list) or len(party) not in (2, 3) or
                    not isinstance(party[0], str) or not isinstance(party[1], str)):
                return ""
            role, name = party[:2]
            if any(role.strip().upper().startswith(prefix) for prefix in SECOND_SIDE):
                defendants.append(name.strip())
                if len(defendants) > 1:
                    return ""
        if len(defendants) != 1:
            return ""
        name = defendants[0]
        if (not name or len(name) > 160 or HIDDEN_RE.search(name) or
                any(unicodedata.category(ch).startswith("C") or ch in ";,\u2028\u2029" for ch in name) or
                any(ch in name for ch in ("@", "://")) or
                re.search(r"\b(?:ИНН|СНИЛС|паспорт|адрес|телефон)\b", name, re.I) or
                sum(ch.isdigit() for ch in name) > 5):
            return ""
        return short_org(initials(name))
    except (ValueError, TypeError, AttributeError, RecursionError):
        return ""


def _public_room(place):
    """Only room-like explicit values, never free-text results or past fallback."""
    value = place.strip() if isinstance(place, str) else ""
    if re.fullmatch(r"(?:(?:зал|каб(?:инет)?\.?)[\s№-]*)?[A-Za-zА-Яа-яЁё]?\d{1,4}[A-Za-zА-Яа-яЁё]?",
                    value, re.I):
        return value
    return ""


def public_party_setting():
    """Local-only explicit opt-in; legacy cal_feed_full was a shared setting."""
    from . import license as LIC
    return "cal_feed_commercial_parties" if LIC.COMMERCIAL_BUILD else "cal_feed_legacy_public_parties"


def feed_events(db, minimal=None):
    """Public link: hearing schedule, optional single verified public-site defendant.

    minimal=True can only narrow access. Neither passing minimal=False nor
    synchronization of old cal_feed_full enables disclosure.
    """
    parties = minimal is not True and db.get_setting(public_party_setting(), "0") == "1"
    return collect(db, public_feed=True, public_parties=parties)


def _gh(session, token, method, path, **kw):
    if not token:
        raise FeedError("Не указан токен GitHub для публикации календаря (классический токен с отметкой «gist» или детализированный "
                        "с разрешением «Gists: Read and write» в разделе «Account permissions»).")
    r = session.request(method, GH_API + path, timeout=40, allow_redirects=False, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CourtMonitor"}, **kw)
    if r.status_code in (401, 403):
        raise FeedError("GitHub отклонил токен: для календаря по ссылке нужен токен с правом на gist — либо классический токен "
                        "(Tokens (classic) → Generate new token (classic) → отметить «gist»), либо детализированный "
                        "(Fine-grained tokens → раздел «Account permissions», не «Repository permissions» → "
                        "«Gists: Read and write»). github.com → Settings → Developer settings → Personal access tokens.")
    return r


def _feed_token(db):
    from .github_tokens import dedicated_token
    return dedicated_token(db, "cal_feed_token")


def _verified_calendar_gist(db,session,token,gid):
    # Verify identity, visibility and the dedicated calendar file before update
    # or destructive rotation. Never delete a Gist containing other files.
    if not re.fullmatch(r"[a-fA-F0-9]{6,64}",gid):
        raise FeedError("Некорректный идентификатор календаря.")
    existing=_gh(session,token,"GET",f"/gists/{gid}")
    if existing.status_code==404:
        raise FeedError("Прежний календарь недоступен. Проверьте его в своём GitHub; автоматической замены нет.")
    if existing.status_code!=200:
        raise FeedError("Не удалось проверить прежний календарь.")
    try:
        meta=existing.json()
        owner=(meta.get("owner") or {}).get("login","")
        listing=meta.get("files") or {}
        if (meta.get("id")!=gid or meta.get("public") is not False or
            not owner or owner.casefold()!=db.get_setting(_feed_key("login"),"").casefold() or
            set(listing)!={FEED_FILE}):
            raise ValueError()
    except (TypeError,AttributeError,ValueError):
        raise FeedError("Прежний Gist не подтверждён как отдельный непубличный календарь вашего аккаунта.") from None


def publish_feed(db, session=None, force=False):
    """Опубликовать календарь по ссылке. Возвращает (ссылка, обновлён ли файл)."""
    session = session or requests.Session()
    token = _feed_token(db)
    if not token:
        raise FeedError("Укажите отдельный токен GitHub для календаря с правом записи Gist; токен обновлений или Pages не используется.")
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD and not feed_enabled(db):
        raise FeedError("Сначала включите публикацию календаря по ссылке в настройках.")
    name = "Судебные дела" if LIC.COMMERCIAL_BUILD else db.get_setting("caldav_calendar", "") or "Судебные дела"
    text = calendar_text(feed_events(db), name, refresh=FEED_REFRESH)
    digest = __import__("hashlib").sha256(re.sub(r"DTSTAMP:[^\r\n]*", "", text).encode("utf-8")).hexdigest()
    gid = db.get_setting(_feed_key("gist"), "")
    if gid and not force and db.get_setting(_feed_key("digest"), "") == digest:
        return feed_url(db), False
    files = {"files": {FEED_FILE: {"content": text}}}
    r = None
    if gid:
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            _verified_calendar_gist(db,session,token,gid)
        r = _gh(session, token, "PATCH", f"/gists/{gid}", json=files)
        if r.status_code == 404 and not LIC.COMMERCIAL_BUILD:
            gid, r = "", None          # gist удалён — создаётся новый (ссылка изменится)
    if not gid:
        r = _gh(session, token, "POST", "/gists",
                json=dict(files, description="Судебные дела — календарь (CourtMonitor)", public=False))
    if r.status_code not in (200, 201):
        raise FeedError(f"GitHub: HTTP {r.status_code}; календарь не опубликован.")
    data = r.json()
    if LIC.COMMERCIAL_BUILD:
        try:
            if (data.get("public") is not False or
                not re.fullmatch(r"[a-fA-F0-9]{6,64}",data.get("id","")) or
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}",(data.get("owner") or {}).get("login",""))):
                raise ValueError()
        except (ValueError,TypeError,AttributeError):
            raise FeedError("GitHub не подтвердил непубличный календарь; проверьте его в своём аккаунте.") from None
    db.set_setting(_feed_key("gist"), data["id"])
    db.set_setting(_feed_key("login"), (data.get("owner") or {}).get("login", "") or db.get_setting(_feed_key("login"), ""))
    db.set_setting(_feed_key("digest"), digest)
    db.set_setting(_feed_key("last"), datetime.now().strftime("%Y-%m-%d %H:%M"))
    return feed_url(db), True


def rotate_feed(db, session=None):
    """Новая ссылка: прежний gist удаляется (старая ссылка перестаёт работать у всех), создаётся новый."""
    session = session or requests.Session()
    token = _feed_token(db)
    if not token:
        raise FeedError("Укажите отдельный токен календаря перед заменой ссылки; прежняя ссылка не изменена.")
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD and not feed_enabled(db):
        raise FeedError("Сначала включите публикацию календаря по ссылке в настройках.")
    gid = db.get_setting(_feed_key("gist"), "")
    if gid:
        if not re.fullmatch(r"[a-fA-F0-9]{6,64}",gid):
            raise FeedError("Некорректный идентификатор календаря.")
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            _verified_calendar_gist(db,session,token,gid)
        r=_gh(session, token, "DELETE", f"/gists/{gid}")
        if r.status_code!=204:
            raise FeedError("Не удалось подтвердить отзыв прежней ссылки; проверьте Gist в своём аккаунте GitHub.")
    for k in (_feed_key("gist"), _feed_key("digest")):
        db.set_setting(k, "")
    return publish_feed(db, session, force=True)[0]


IPHONE_HOWTO = ("На iPhone: «Настройки» → «Приложения» → «Календарь» → «Учетные записи календаря» → «Добавить учетную "
                "запись» → «Другое» → «Добавить календарь по подписке» → вставьте ссылку → «Далее» → «Сохранить» "
                "(в iOS 17 и ранее: «Настройки» → «Календарь» → «Учетные записи»). Календарь обновляется сам; частоту "
                "можно выбрать там же: «Учетные записи» → «Получение данных».")
