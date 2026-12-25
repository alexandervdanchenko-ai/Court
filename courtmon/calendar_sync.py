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

from . import personal_test_scope as _test_scope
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
    # The court collector emits naive Moscow civil time; aware instants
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


def _public_room(place):
    """Only room-like explicit values, never free-text results or past fallback."""
    value = place.strip() if isinstance(place, str) else ""
    if re.fullmatch(r"(?:(?:зал|каб(?:инет)?\.?)[\s№-]*)?[A-Za-zА-Яа-яЁё]?\d{1,4}[A-Za-zА-Яа-яЁё]?",
                    value, re.I):
        return value
    return ""


def collect(db, today=None):
    """Список событий календаря: [{uid, kind, summary, start, end|all_day, location, description, alarms}]."""
    from .bot_views import defn
    from .display import court_short, initials
    from .calendar_projection import _arbitration
    from . import kad_calendar
    import html
    today = today or datetime.now(MSK).replace(tzinfo=None)
    if today.utcoffset() is not None:
        today = today.astimezone(MSK).replace(tzinfo=None)
    cutoff = today.date() - timedelta(days=PAST_DAYS)
    out = []
    for c in db.cases():
        if (c["state"] or "") == "Архив":
            continue
        num = (c["number"] or c["uid"] or "дело").split("~")[0].strip()
        who = re.sub(r"<[^>]+>", "", defn(c))
        url = _ics_url(c["url"])
        seen = set()
        cands = []
        # KAD movement rows are acts/publication dates, not appointments.
        # The legacy export retains its scalar UID format; the local typed
        # calendar is the source of the full multi-proceeding hearing list.
        is_arb = _arbitration(c)
        rows = () if is_arb else db.events(c["id"])
        for ev in rows:
            name = ev["name"] or ""
            if not HEARING_RE.search(name) or re.match(r"^\s*(?:вынесен[оа]?|определени[ея])\b", name, re.I):
                # A determination about a hearing does not assert that the
                # chronological row date is the appointment date.
                continue
            try:
                dt = datetime.strptime(ev["event_date"], "%d.%m.%Y")
            except (TypeError, ValueError):
                continue
            clock = (ev["event_time"] or "").strip()
            unknown = not clock
            if clock:
                try:
                    parsed = datetime.strptime(clock, "%H:%M")
                    dt = dt.replace(hour=parsed.hour, minute=parsed.minute)
                except (TypeError, ValueError):
                    unknown = True
            place = ev["place"] if "place" in ev.keys() else ""
            if not place:
                first = (ev["result"] or "").split(";")[0].strip()
                place = _public_room(first)
            cands.append((dt, unknown, ev["name"], ev["result"] or "", place or ""))
        if c["next_hearing"]:
            raw = c["next_hearing"].strip()
            try:
                dt = datetime.strptime(raw, "%Y-%m-%d %H:%M")
                # Older sources sometimes use 00:00 for absent hearing clocks.
                # A scalar midnight is only confirmed by an exact timed row.
                unknown = dt.hour == dt.minute == 0 and not any(
                    other == dt and not missing for other, missing, *_ in cands)
                # For KAD, only matching identity-bound typed appointment
                # evidence can corroborate an actual midnight. A movement
                # row or previously unconfirmed slot cannot do this.
                if unknown and is_arb and "check_status" in c.keys() and c["check_status"] == "ok":
                    appointments = kad_calendar.rows_for_case(c) or ()
                    unknown = not any(r["date"] == dt.date().isoformat()
                                      and r["time"] == "00:00" and r["status"] == "open"
                                      for r in appointments)
                cands.append((dt, unknown, "Судебное заседание", "", ""))
            except ValueError:
                try:
                    cands.append((datetime.strptime(raw, "%Y-%m-%d"), True, "Судебное заседание", "", ""))
                except ValueError:
                    pass
        for dt, unknown, name, result, place in cands:
            key = (dt.date(), None if unknown else dt.time())
            if dt.date() < cutoff or key in seen:
                continue
            seen.add(key)
            # Room only from this exact court row, never another hearing.
            h = place
            if h and not re.search(r"зал|каб", h, re.I):
                h = "зал " + h
            desc = [f"Дело № {num}", html.unescape(who)]
            if c["client"]:
                desc.append(f"Доверитель: {c['client']}")
            if c["judge"]:
                desc.append(f"Судья: {initials(c['judge'])}")
            if unknown:
                desc.append("Время заседания не указано; дата по сведениям суда.")
            if result and result.split(";")[0].strip() not in (h or "") and (
                    dt.date() < today.date() or not unknown and dt < today):
                desc.append(f"Результат: {result}")
            if url:
                desc.append(url)
            side = html.unescape(who).split(": ", 1)[-1].strip()
            stage = instance_label(c)
            # «Заседание: Ромашка — 2-1234/2026», «Апелляция: Ромашка — 33-1234/2026», «ВС РФ: …»
            label = "Беседа" if is_talk(name) else stage or ("Предв. заседание" if "предвар" in name.lower() else "Заседание")
            summary = f"{label}: {side} — {num}" if side else f"{label}: {num}"
            public_h = _public_room(h)
            public_location = court_short(c["court_name"] or "") + (f", {public_h}" if public_h else "")
            event = {
                "_minimal_location": public_location,
                "uid": (f"hearing-{c['id']}-{dt:%Y%m%d}-date@courtmonitor" if unknown
                        else f"hearing-{c['id']}-{dt:%Y%m%d%H%M}@courtmonitor"),
                "summary": summary + (" (время не указано)" if unknown else ""), "stage": stage,
                "location": court_short(c["court_name"] or "") + (f", {h}" if h else ""),
                "description": "\n".join(x for x in desc if x),
                "alarms": ["-PT15H"] if unknown else ["-P1D", "-PT2H"], "url": url,
            }
            if unknown:
                event["all_day"] = dt.date()
            else:
                event.update(start=dt, end=dt + timedelta(hours=1))
            out.append(event)
    for r in DL.open_deadlines(db):
        due = DL.parse_date(r["due_date"])
        if not due:
            continue
        c = db.case(r["case_id"])
        num = ((c["number"] if c else "") or "дело").split("~")[0].strip()
        who = re.sub(r"<[^>]+>", "", defn(c)) if c else ""
        url = _ics_url(c["url"] if c else "")
        out.append({
            "_minimal_location": court_short(r["court_name"] or ""),
            "uid": f"deadline-{r['id']}@courtmonitor",
            "summary": f"⚠ Срок: {r['title']} — {num}",
            "all_day": due,
            "location": court_short(r["court_name"] or ""),
            "description": "\n".join(x for x in (html.unescape(who), f"Основание: {r['basis']}" if r["basis"] else "",
                                                 r["note"] or "", url) if x),
            # за 3 дня и накануне, в 9:00
            "alarms": ["-P2DT15H", "-PT15H"], "url": url,
        })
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
    url = _ics_url(e.get("url"))
    if url:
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
        _test_scope.deny_unverified_external_operation()
        self.base = url or "https://caldav.icloud.com/"
        self.s = requests.Session()
        self.s.auth = (user, password)
        self.s.headers.update({"User-Agent": "CourtMonitor CalDAV"})
        self.timeout = timeout

    def _req(self, method, url, body=None, depth=None, ctype="application/xml; charset=utf-8", ok=(200, 201, 204, 207)):
        _test_scope.deny_unverified_external_operation()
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
        _test_scope.deny_unverified_external_operation()
        body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>' + props + "</d:prop></d:propfind>")
        r = self._req("PROPFIND", url, body, depth)
        return r.url, ET.fromstring(r.content)

    def calendar_url(self, name):
        _test_scope.deny_unverified_external_operation()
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
        _test_scope.deny_unverified_external_operation()
        text = calendar_text([e])
        self._req("PUT", cal_url + _fname(e["uid"]), text, ctype="text/calendar; charset=utf-8", ok=(200, 201, 204))

    def delete(self, cal_url, uid):
        _test_scope.deny_unverified_external_operation()
        self._req("DELETE", cal_url + _fname(uid), ok=(200, 204, 404))


def _fname(uid):
    return re.sub(r"[^A-Za-z0-9._-]", "_", uid) + ".ics"


def _digest(e):
    import hashlib
    return hashlib.md5(json.dumps({k: str(v) for k, v in e.items()}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sync(db, client=None):
    """Синхронизация с календарём CalDAV. Возвращает (добавлено/обновлено, удалено).
    Отправляются только изменившиеся события (по контрольной сумме)."""
    _test_scope.deny_unverified_external_operation()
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
    if _test_scope.enabled():
        return False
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


def feed_enabled(db):
    if _test_scope.enabled():
        return False
    return db.get_setting("cal_feed_enabled", "0") == "1"


def feed_url(db):
    if _test_scope.enabled():
        return ""
    gid, login = db.get_setting("cal_feed_gist", ""), db.get_setting("cal_feed_login", "")
    return f"https://gist.githubusercontent.com/{login}/{gid}/raw/{FEED_FILE}" if gid and login else ""


def webcal_url(db):
    if _test_scope.enabled():
        return ""
    u = feed_url(db)
    return "webcal://" + u.split("://", 1)[1] if u else ""


def feed_events(db, minimal=None):
    """Link calendar privacy: only date/time/court/confirmed room in minimal mode.

    A required stable UID and generic event kind remain for calendar clients;
    case number, parties, client, judge, case URL, result, note and deadline
    title/basis are not emitted. Full publication remains a separate opt-in.
    """
    _test_scope.deny_unverified_external_operation()
    if minimal is None:
        minimal = db.get_setting("cal_feed_full", "0") != "1"
    events = collect(db)
    if not minimal:
        return events
    out = []
    for e in events:
        # Positive allowlist, not a blacklist of known private description lines.
        minimal_event = {k:e[k] for k in ("uid","all_day","start","end","alarms") if k in e}
        minimal_event["location"] = e.get("_minimal_location", "")
        if e["uid"].startswith("deadline-"):
            minimal_event["summary"] = "Процессуальный срок"
        else:
            minimal_event["summary"] = ("Судебное заседание (время не указано)" if "all_day" in e
                                        else "Судебное заседание")
        out.append(minimal_event)
    return out


def _gh(session, token, method, path, **kw):
    _test_scope.deny_unverified_external_operation()
    if not token:
        raise FeedError("Не указан токен GitHub для публикации календаря (классический токен с отметкой «gist» или детализированный "
                        "с разрешением «Gists: Read and write» в разделе «Account permissions»).")
    r = session.request(method, GH_API + path, timeout=40, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "CourtMonitor"}, **kw)
    if r.status_code in (401, 403):
        raise FeedError("GitHub отклонил токен: для календаря по ссылке нужен токен с правом на gist — либо классический токен "
                        "(Tokens (classic) → Generate new token (classic) → отметить «gist»), либо детализированный "
                        "(Fine-grained tokens → раздел «Account permissions», не «Repository permissions» → "
                        "«Gists: Read and write»). github.com → Settings → Developer settings → Personal access tokens.")
    return r


FEED_TOKEN_ERROR = (
    "Укажите отдельный токен GitHub для календаря с правом записи Gist; "
    "токены обновлений, iPhone или Pages не используются."
)


def _feed_token(db):
    _test_scope.deny_unverified_external_operation()
    from .github_tokens import dedicated_token
    return dedicated_token(db, "cal_feed_token")


def publish_feed(db, session=None, force=False):
    """Опубликовать календарь по ссылке. Возвращает (ссылка, обновлён ли файл)."""
    _test_scope.deny_unverified_external_operation()
    token = _feed_token(db)
    if not token:
        raise FeedError(FEED_TOKEN_ERROR)
    session = session or requests.Session()
    name = db.get_setting("caldav_calendar", "") or "Судебные дела"
    text = calendar_text(feed_events(db), name, refresh=FEED_REFRESH)
    digest = __import__("hashlib").sha256(re.sub(r"DTSTAMP:[^\r\n]*", "", text).encode("utf-8")).hexdigest()
    gid = db.get_setting("cal_feed_gist", "")
    if gid and not force and db.get_setting("cal_feed_digest", "") == digest:
        return feed_url(db), False
    files = {"files": {FEED_FILE: {"content": text}}}
    r = None
    if gid:
        r = _gh(session, token, "PATCH", f"/gists/{gid}", json=files)
        if r.status_code == 404:
            gid, r = "", None          # gist удалён — создаётся новый (ссылка изменится)
    if not gid:
        r = _gh(session, token, "POST", "/gists",
                json=dict(files, description="Судебные дела — календарь (CourtMonitor)", public=False))
    if r.status_code not in (200, 201):
        raise FeedError(f"GitHub: {r.status_code} {r.text[:200]}")
    data = r.json()
    db.set_setting("cal_feed_gist", data["id"])
    db.set_setting("cal_feed_login", (data.get("owner") or {}).get("login", "") or db.get_setting("cal_feed_login", ""))
    db.set_setting("cal_feed_digest", digest)
    db.set_setting("cal_feed_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
    return feed_url(db), True


def rotate_feed(db, session=None):
    """Новая ссылка: прежний gist удаляется (старая ссылка перестаёт работать у всех), создаётся новый."""
    _test_scope.deny_unverified_external_operation()
    token = _feed_token(db)
    if not token:
        raise FeedError(FEED_TOKEN_ERROR + " Прежняя ссылка сохранена.")
    session = session or requests.Session()
    gid = db.get_setting("cal_feed_gist", "")
    if gid:
        _gh(session, token, "DELETE", f"/gists/{gid}")
    for k in ("cal_feed_gist", "cal_feed_digest"):
        db.set_setting(k, "")
    return publish_feed(db, session, force=True)[0]


IPHONE_HOWTO = ("На iPhone: «Настройки» → «Приложения» → «Календарь» → «Учетные записи календаря» → «Добавить учетную "
                "запись» → «Другое» → «Добавить календарь по подписке» → вставьте ссылку → «Далее» → «Сохранить» "
                "(в iOS 17 и ранее: «Настройки» → «Календарь» → «Учетные записи»). Календарь обновляется сам; частоту "
                "можно выбрать там же: «Учетные записи» → «Получение данных».")
