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


def resolve_card_url(session, db, c):
    """Ссылка на карточку дела: из дела, либо переход по УИД (без капчи) с проверкой совпадения УИД."""
    if c["url"] and sudrf.is_card_url(c["url"]):
        return c["url"]
    court = db.court(c["court_id"]) if c["court_id"] else None
    court_url = (court["url"] if court else "") or (sudrf.base_url(c["url"]) if c["url"] else "")
    if c["uid"] and court_url:
        delo_id = sudrf.DELO_IDS.get(c["category"], "1540005")
        url = sudrf.uid_lookup_url(court_url, c["uid"], delo_id)
        html = session.get(url)
        try:
            card = sudrf.parse_card(html, url)
            if card.uid.upper() == c["uid"].upper():
                return url
        except sudrf.SudrfError:
            for row in sudrf.parse_search(html, url)[:5]:
                card = sudrf.parse_card(session.get(row.url), row.url)
                if card.uid.upper() == c["uid"].upper():
                    return row.url
    raise NeedsCaptcha()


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
        elif any(FINAL_RE.search(e.result or "") for e in card.events[-3:]):
            fields["state"] = "Рассмотрено"
        elif c["state"] == "Приостановлено" and re.search(r"возобновлен", txt, re.I):
            fields["state"] = "В производстве"
    db.update_case_fields(cid, **fields)

    if download_acts:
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
    court = db.court(c["court_id"]) if c["court_id"] else None
    platform = (court["platform"] if court else None)
    if c["url"] and "mos-gorsud.ru" in c["url"] or platform == "mos-gorsud":
        raise sudrf.SudrfError("Разборщик сайта mos-gorsud.ru будет подключён после получения образцов страниц.")
    url = resolve_card_url(session, db, c)
    html = session.get(url)
    card = sudrf.parse_card(html, url)
    return apply_card(db, c, card, session)
