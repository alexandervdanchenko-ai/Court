"""Проверка дел на сайтах судов и выявление изменений."""
import re
from datetime import datetime
from pathlib import Path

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
    p = cases_root() / safe_name(c["client"] or "Без доверителя") / safe_name(c["number"] or c["uid"] or f"дело {c['id']}")
    p.mkdir(parents=True, exist_ok=True)
    return p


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


def kart_for(court):
    return sudrf.default_kartoteka(court["level"] if court and "level" in court.keys() else "district")


def uid_candidates(session, court_url, uid, vnkod, kart):
    """Карточки дел с данным УИД на сайте суда (переход по УИД, без капчи)."""
    url = sudrf.uid_lookup_url(court_url, uid, vnkod, kart)
    html = session.get(url)
    try:
        card = sudrf.parse_card(html, url)
        return [(url, card)] if card.uid.upper() == uid.upper() else []
    except sudrf.SudrfError:
        pass
    out = []
    for row in sudrf.parse_search(html, url)[:5]:
        card = sudrf.parse_card(session.get(row.url), row.url)
        if card.uid.upper() == uid.upper():
            out.append((row.url, card))
    return out


def resolve_card_url(session, db, c):
    """Ссылка на карточку дела: из дела, либо переход по УИД (без капчи) с проверкой совпадения УИД."""
    if c["url"] and sudrf.is_card_url(c["url"]):
        return c["url"]
    court = court_of(db, c)
    court_url = (court["url"] if court else "") or (sudrf.base_url(c["url"]) if c["url"] else "")
    if c["uid"] and court_url:
        found = uid_candidates(session, court_url, c["uid"], court["vnkod"] if court else None, kart_for(court))
        if found:
            return found[0][0]
    raise NeedsCaptcha()


def find_other_instances(session, db, c):
    """Поиск дела с тем же УИД в апелляционных судах (Мособлсуд и др. на sudrf.ru), без капчи.
    Возвращает список (суд, ссылка, карточка) для дел, которых ещё нет в реестре."""
    if not c["uid"]:
        raise sudrf.SudrfError("У дела не указан УИД — поиск в других инстанциях невозможен.")
    known = {x["url"] for x in db.cases() if x["url"]}
    out = []
    for court in db.courts():
        if court["platform"] != "sudrf" or not court["url"] or court["level"] != "regional":
            continue
        if c["court_id"] == court["id"]:
            continue
        for url, card in uid_candidates(session, court["url"], c["uid"], court["vnkod"], "civil2"):
            if url not in known and all(url != u for _, u, _ in out):
                out.append((court, url, card))
    return out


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
    from urllib.parse import urlparse
    host_court = db.court_by_host(urlparse(card.url).netloc)
    if host_court and host_court["id"] != c["court_id"]:
        fields["court_id"] = host_court["id"]
        changes.append(f"Суд уточнён по адресу сайта: {host_court['name']}")
    court = host_court or court_of(db, c)
    if court and card.vnkod and not court["vnkod"]:
        db.update_court(court["id"], vnkod=card.vnkod)
    if "апелляц" in (card.title or "").lower() and c["instance"] in (None, "", "Первая инстанция"):
        fields["instance"] = "Апелляция"
    if not c["number"] and card.number:
        fields["number"] = card.number
    if not c["uid"] and card.uid:
        fields["uid"] = card.uid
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
    return db.save_case({
        "category": base["category"], "court_id": court["id"], "number": card.number, "uid": card.uid,
        "url": url, "client": base["client"], "status": base["status"],
        "instance": "Апелляция" if "апелляц" in card.title.lower() else "Кассация" if "кассац" in card.title.lower() else "",
        "state": "В производстве", "parties": base["parties"],
        "notes": f"Связано с делом {base['number'] or base['uid']} ({base['court_name']})", "monitored": 1})
