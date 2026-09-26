"""Проверка дел на сайтах судов и выявление изменений."""
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import kartoteki as K
from . import sudrf
from .paths import cases_root

HEARING_RE = re.compile(r"заседани|собеседовани|подготовка дела", re.I)
FINAL_RE = re.compile(r"удовлетвор|отказано|прекращено|оставлен без рассмотрения|возвращ|вынесено решение|рассмотрено", re.I)
SUSPEND_RE = re.compile(r"приостановлен", re.I)


class NeedsCaptcha(Exception):
    """Для дела неизвестна ссылка на карточку; её нужно один раз найти поиском (с капчей)."""


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\n\r\t]+', "-", s or "").strip(" .")
    return (s or "без названия")[:120]


def case_folder(c) -> Path:
    """Папка дела: указанная в карточке (например, существующая папка в OneDrive), иначе —
    «Папка для дел\Доверитель\Номер дела»."""
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    if own and Path(own).exists():
        return Path(own)
    p = cases_root() / safe_name(c["client"] or "Без доверителя") / safe_name(c["number"] or c["uid"] or f"дело {c['id']}")
    p.mkdir(parents=True, exist_ok=True)
    return p


def suggest_folder(c):
    """Поиск существующей папки дела в «Папке для дел» по номеру дела или фамилии доверителя (до 3 уровней)."""
    root = cases_root()
    keys = []
    num = (c["number"] or "").split("~")[0].strip()
    if num:
        keys.append(num.replace("/", "-").lower()); keys.append(num.split("/")[0].lower())
    if c["client"]:
        keys.append(c["client"].split()[0].lower())
    best = None
    try:
        for depth, pattern in ((1, "*"), (2, "*/*"), (3, "*/*/*")):
            for d in root.glob(pattern):
                if not d.is_dir():
                    continue
                name = d.name.lower().replace("/", "-")
                score = sum(2 if k and k == keys[0] and k in name else 1 for k in keys if k and k in name)
                if score and (best is None or score > best[0]):
                    best = (score, d)
    except OSError:
        return None
    return str(best[1]) if best else None


def _dt(date, time_="00:00"):
    try:
        return datetime.strptime(f"{date} {time_ or '00:00'}", "%d.%m.%Y %H:%M")
    except ValueError:
        return None


def _num(n):
    return (n or "").split("~")[0].strip().lower()


def pick_row(rows, number="", uid=""):
    """Выбор строки результатов поиска, соответствующей делу; при неоднозначности — None."""
    if number:
        exact = [r for r in rows if _num(r.number) == _num(number) or _num(r.number).startswith(_num(number) + " ")]
        if len(exact) == 1:
            return exact[0]
    if len(rows) == 1:
        return rows[0]
    return None


def court_of(db, c):
    return db.court(c["court_id"]) if c["court_id"] else None


def uid_candidates(session, court, uid, kart):
    """Карточки дел с данным УИД на сайте суда (без капчи): переход по УИД, а для кассационных
    судов с проверенной картотекой — поиск по УИД через форму (капчи там нет)."""
    uid = K.normalize_uid(uid)
    vnkod = court["vnkod"] or sudrf.KNOWN_VNKOD.get(urlparse(sudrf.base_url(court["url"])).netloc.lower().replace("--", "."))
    if court["level"] == "district":
        vnkod = uid[:8]
    if vnkod:
        url = sudrf.uid_lookup_url(court["url"], uid, vnkod, kart["delo_id"])
    elif kart.get("fields") and "captcha" not in kart["fields"]:
        url = sudrf.search_url(court["url"], kart, uid=uid)
    else:
        return []
    html = session.get(url)
    try:
        card = sudrf.parse_card(html, url)
        return [(url, card)] if K.normalize_uid(card.uid) == uid else []
    except sudrf.SudrfError:
        pass
    out = []
    for row in sudrf.parse_search(html, url)[:6]:
        card = sudrf.parse_card(session.get(row.url), row.url)
        if K.normalize_uid(card.uid) == uid:
            out.append((row.url, card))
    return out


def resolve_card_url(session, db, c):
    """Ссылка на карточку дела: из дела, либо переход по УИД (без капчи) с проверкой совпадения УИД."""
    if c["url"] and sudrf.is_card_url(c["url"]):
        return c["url"]
    court = court_of(db, c)
    if c["uid"] and court and court["url"]:
        kart = K.for_case(db, c["category"], court["level"])
        if kart:
            found = uid_candidates(session, court, c["uid"], kart)
            if found:
                return found[0][0]
    raise NeedsCaptcha()


def _region_ok(court, uid, fi_court=""):
    """Суд подходит по региону: 50 — Московская область, 77 — Москва; кассационные — любые."""
    if court["level"] == "cassation":
        return True
    from .courts_seed import REGION_CODES
    reg = REGION_CODES.get(K.uid_region(uid))
    return reg is None or court["region"] == reg


def find_all_instances(session, db, c):
    """Поиск того же дела (по УИД) во всех инстанциях, где его ещё нет в реестре; капча не требуется.
    Возвращает список (суд, ссылка, карточка)."""
    uid = K.normalize_uid(c["uid"] or "")
    if not uid:
        raise sudrf.SudrfError("У дела не указан УИД; другие инстанции можно найти поиском по номеру дела "
                               "первой инстанции (апелляция, кассация) или связать дела вручную.")
    from .chains import members, court_stem
    chain, _ = members(db, c["id"])
    have_levels = {x["court_level"] for x in chain}
    known = {x["url"] for x in db.cases() if x["url"]}
    fi_courts = {court_stem(x["fi_court"]) for x in chain if x["fi_court"]}
    kind_cat = c["category"]
    out, errors = [], []
    for court in db.courts():
        if court["platform"] != "sudrf" or not court["url"] or not court["enabled"] and court["level"] == "district":
            continue
        if court["level"] in have_levels and court["level"] != "cassation":
            continue
        if not _region_ok(court, uid):
            continue
        if court["level"] == "district":
            # суд первой инстанции: код суда совпадает с началом УИД либо суд назван в карточке вышестоящего суда
            if not (court["vnkod"] == uid[:8] or court_stem(court["name"]) in fi_courts):
                continue
        kart = K.for_case(db, kind_cat, court["level"])
        if not kart:
            continue
        try:
            for url, card in uid_candidates(session, court, uid, kart):
                dup = any(url == u or (cc["id"] == court["id"] and k.number == card.number) for cc, u, k in out)
                if url not in known and not dup:
                    out.append((court, url, card))
        except sudrf.SudrfError as ex:
            errors.append(f"{court['name']}: {ex}")
    return out, errors


def find_other_instances(session, db, c):
    """Совместимость с предыдущей версией."""
    return find_all_instances(session, db, c)[0]


def apply_card(db, c, card: sudrf.CaseCard, session, download_acts=True):
    """Сохраняет сведения карточки; возвращает список описаний изменений."""
    cid = c["id"]
    first_load = db.events_count(cid) == 0
    new_events = [ev for ev in card.events if db.add_event(cid, ev)]
    db.commit()

    changes = []
    if first_load and new_events:
        changes.append(f"Сведения о деле загружены с сайта суда (событий: {len(new_events)})")
    else:
        for ev in new_events:
            parts = [ev.name, f"{ev.date} {ev.time}".strip()]
            if ev.place:
                parts.append(ev.place)
            if ev.result:
                parts.append("результат: " + ev.result)
            if ev.basis:
                parts.append("основание: " + ev.basis)
            changes.append(" — ".join(p for p in parts if p))

    fields = {"last_checked": datetime.now().strftime("%Y-%m-%d %H:%M"), "url": card.url}
    # суд определяется по адресу сайта (исправляет ошибочно выбранный суд)
    host_court = db.court_by_host(urlparse(card.url).netloc) or db.ensure_court(card.url, card)
    if host_court and host_court["id"] != c["court_id"]:
        fields["court_id"] = host_court["id"]
        changes.append(f"Суд уточнён по адресу сайта: {host_court['name']}")
    court = host_court or court_of(db, c)
    if court and card.vnkod and not court["vnkod"]:
        db.update_court(court["id"], vnkod=card.vnkod)
    # картотека: вид дела и инстанция — по заголовку карточки; код картотеки запоминается
    kind, inst = K.classify_title(card.title)
    if inst and K.INSTANCES[inst] != c["instance"]:
        fields["instance"] = K.INSTANCES[inst]
    if kind and K.KINDS[kind] != c["category"]:
        fields["category"] = K.KINDS[kind]
    K.learn(db, card.title, card.delo_id, card.new)
    if card.uid:
        u = K.normalize_uid(card.uid)
        if u != (c["uid"] or ""):
            fields["uid"] = u
    fi_num = card.lower("Номер дела в первой инстанции")
    fi_court = card.lower("Суд (судебный участок) первой инстанции")
    if fi_num:
        fields["fi_number"] = fi_num
    if fi_court:
        fields["fi_court"] = fi_court
    if card.info.get("Дата поступления"):
        fields["entry_date"] = card.info["Дата поступления"]
    dd = card.info.get("Дата рассмотрения") or card.info.get("Дата решения")
    if dd:
        fields["decision_date"] = dd
    if card.info.get("Судья"):
        fields["judge"] = card.info["Судья"]
    if not c["number"] and card.number:
        fields["number"] = card.number
    if not c["parties"] and card.parties:
        fields["parties"] = "; ".join(f"{k.capitalize()}: {v}" for k, v in card.parties)

    now = datetime.now()
    future = [(_dt(e.date, e.time), e) for e in card.events if HEARING_RE.search(e.name)]
    future = sorted([x for x in future if x[0] and x[0] >= now], key=lambda x: x[0])
    fields["next_hearing"] = future[0][0].strftime("%Y-%m-%d %H:%M") if future else None

    if c["state"] in (None, "", "В производстве", "Приостановлено") and card.events:
        last = card.events[-1]
        txt = " ".join([last.name, last.result, last.basis])
        if SUSPEND_RE.search(txt):
            fields["state"] = "Приостановлено"
        elif (card.info.get("Результат рассмотрения") or any(FINAL_RE.search(e.result or "") for e in card.events)) \
                and not future:
            fields["state"] = "Рассмотрено"
        elif c["state"] == "Приостановлено" and re.search(r"возобновлен", txt, re.I):
            fields["state"] = "В производстве"
    db.update_case_fields(cid, **fields)

    if download_acts:
        for name, key, body in card.inline_acts:
            if db.act_known(cid, key):
                continue
            folder = case_folder(db.case(cid))
            path = folder / (safe_name(f"{datetime.now():%Y-%m-%d} {name}") + ".html")
            path.write_text("<html><head><meta charset='utf-8'><title>" + name + "</title></head><body>"
                            + f"<p><i>Источник: {card.url}</i></p>" + body + "</body></html>", encoding="utf-8")
            db.add_act(cid, name, key, str(path))
            changes.append(f"Опубликован судебный акт «{name}» — сохранён в папку дела")
        for name, url in card.acts:
            if db.act_known(cid, url):
                continue
            try:
                html = session.get(url)
                body = sudrf.act_text(html)
                folder = case_folder(db.case(cid))
                fname = safe_name(f"{datetime.now():%Y-%m-%d} {name}") + ".html"
                path = folder / fname
                path.write_text(
                    "<html><head><meta charset='utf-8'><title>" + name + "</title></head><body>"
                    + f"<p><i>Источник: {url}</i></p>" + body + "</body></html>", encoding="utf-8")
                db.add_act(cid, name, url, str(path))
                changes.append(f"Опубликован судебный акт «{name}» — сохранён в папку дела")
            except sudrf.SudrfError as e:
                changes.append(f"Не удалось скачать судебный акт «{name}»: {e}")

    for ch in changes:
        db.add_change(cid, ch)
    return changes


def check_case(session, db, c):
    court = court_of(db, c)
    platform = (court["platform"] if court else None)
    if c["url"]:
        platform = "sudrf" if "sudrf.ru" in c["url"] else ("mos-gorsud" if "mos-gorsud.ru" in c["url"] else platform)
    if platform == "mos-gorsud":
        raise sudrf.SudrfError("Разборщик сайта mos-gorsud.ru будет подключён после получения образцов страниц.")
    url = resolve_card_url(session, db, c)
    html = session.get(url)
    card = sudrf.parse_card(html, url)
    return apply_card(db, c, card, session)


def add_linked_case(db, base, court, url, card):
    """Дело другой инстанции с тем же УИД: переносятся доверитель, статус и категория."""
    kind, inst = K.classify_title(card.title)
    return db.save_case({
        "category": K.KINDS.get(kind, base["category"]), "court_id": court["id"], "number": card.number,
        "uid": card.uid, "url": url, "client": base["client"], "status": base["status"],
        "instance": K.INSTANCES.get(inst, ""), "state": "В производстве", "parties": base["parties"],
        "notes": f"Связано с делом {base['number'] or base['uid']} ({base['court_name']})", "monitored": 1})
