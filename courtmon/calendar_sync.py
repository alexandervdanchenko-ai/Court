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
    return (str(s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "")
            .replace("\n", "\\n"))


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
    return dt.replace(tzinfo=MSK).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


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


def collect(db, today=None, *, public_feed=False, public_parties=False):
    """Список событий календаря: [{uid, kind, summary, start, end|all_day, location, description, alarms}]."""
    from .bot_views import defn, hall
    from . import kad
    from .display import court_short, initials
    import html
    today = today or datetime.now(MSK).replace(tzinfo=None)
    out = []
    for c in db.cases():
        if (c["state"] or "") == "Архив":
            continue
        num = (c["number"] or c["uid"] or "дело").split("~")[0].strip()
        who = re.sub(r"<[^>]+>", "", defn(c))
        if public_feed:
            # Do not use manual opponent/client overrides in an unlisted Gist.
            from .display import defendant
            who = defendant(c["parties"] or "") if public_parties else ""
        seen = set()
        cands = []
        for ev in db.events(c["id"]):
            # For KAD, event_date is the date of the act (not of its assigned
            # hearing). Until a separately validated hearing snapshot exists,
            # only publish the explicit next_hearing from its case card.
            if kad.is_card_url(c["url"] or ""):
                break
            if not HEARING_RE.search(ev["name"] or ""):
                continue
            try:
                dt = datetime.strptime(ev["event_date"], "%d.%m.%Y")
            except (ValueError,TypeError):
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
            cands.append((dt,unknown,ev["name"],ev["result"] or "",place or ""))
        if c["next_hearing"]:
            raw=c["next_hearing"].strip()
            try:
                cands.append((datetime.strptime(raw,"%Y-%m-%d %H:%M"),False,"Судебное заседание","",""))
            except ValueError:
                try:
                    cands.append((datetime.strptime(raw,"%Y-%m-%d"),True,"Судебное заседание","",""))
                except ValueError:
                    pass
        for dt, unknown, name, result, place in cands:
            key=(dt.date(),None if unknown else dt.time())
            if dt.date() < (today - timedelta(days=PAST_DAYS)).date() or key in seen:
                continue
            seen.add(key)
            h = place if unknown else hall(db,c,dt)
            if h and not re.search(r"зал|каб",h,re.I):
                h="зал "+h
            desc=[f"Дело № {num}",html.unescape(who)]
            if unknown:
                desc.append("Время заседания не указано судом. Проверьте карточку дела.")
            if c["client"] and not public_feed:
                desc.append(f"Доверитель: {c['client']}")
            if c["judge"] and not public_feed:
                desc.append(f"Судья: {initials(c['judge'])}")
            if not public_feed and result and result.split(";")[0].strip() not in (h or "") and (dt.date()<today.date() if unknown else dt<today):
                desc.append(f"Результат: {result}")
            url=_public_case_url(c["url"]) if public_feed else c["url"] or ""
            if url:
                desc.append(url)
            side=html.unescape(who).split(": ",1)[-1].strip()
            stage=instance_label(c)
            label="Беседа" if is_talk(name) else stage or ("Предв. заседание" if "предвар" in name.lower() else "Заседание")
            summary=f"{label}: {side} — {num}" if side else f"{label}: {num}"
            if unknown:
                summary+=" (время не указано)"
            item={
                "uid":f"hearing-{c['id']}-{dt:%Y%m%d}-unknown@courtmonitor" if unknown else f"hearing-{c['id']}-{dt:%Y%m%d%H%M}@courtmonitor",
                "summary":summary,"stage":stage,
                "location":court_short(c["court_name"] or "")+(f", {h}" if h else ""),
                "description":"\n".join(x for x in desc if x),
                "alarms":["-PT15H"] if unknown else ["-P1D","-PT2H"],"url":url,
            }
            if unknown:
                item["all_day"]=dt.date()  # a reminder, never an invented time of hearing
            else:
                item.update(start=dt,end=dt+timedelta(hours=1))
            out.append(item)
    if public_feed:
        return out
    for r in DL.open_deadlines(db):
        due = DL.parse_date(r["due_date"])
        if not due:
            continue
        c = db.case(r["case_id"])
        num = ((c["number"] if c else "") or "дело").split("~")[0].strip()
        who = re.sub(r"<[^>]+>", "", defn(c)) if c else ""
        out.append({
            "uid": f"deadline-{r['id']}@courtmonitor",
            "summary": f"⚠ Срок: {r['title']} — {num}",
            "all_day": due,
            "location": court_short(r["court_name"] or ""),
            "description": "\n".join(x for x in (html.unescape(who), f"Основание: {r['basis']}" if r["basis"] else "",
                                                 r["note"] or "", c["url"] if c and c["url"] else "") if x),
            # за 3 дня и накануне, в 9:00
            "alarms": ["-P2DT15H", "-PT15H"], "url": (c["url"] if c else "") or "",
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
    url=e.get("url")
    # Raw URI property must not inject additional iCalendar lines.
    if isinstance(url,str) and url.startswith(("https://","http://")) and not any(ord(ch)<32 for ch in url):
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
    try:
        p=urlsplit(url or "")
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


def feed_events(db, minimal=None):
    """События для календаря по ссылке; minimal — без ФИО сторон и доверителя."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        # A separate commercial opt-in; importing legacy settings is not consent.
        parties=db.get_setting("cal_feed_commercial_parties","0")=="1"
        return collect(db,public_feed=True,public_parties=parties)
    if minimal is None:
        minimal = db.get_setting("cal_feed_full", "0") != "1"
    events = collect(db)
    if not minimal:
        return events
    out = []
    for e in events:
        e = dict(e)
        lines = (e.get("description") or "").split("\n")
        keep = [x for x in lines if x.startswith(("Дело №", "Судья:", "Результат:", "Основание:", "http"))]
        e["description"] = "\n".join(keep)
        out.append(e)
    return out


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
