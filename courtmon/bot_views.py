"""Поиск по реестру и оформление сообщений бота (без обращения к Telegram)."""
import html
import io
import re
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook

from .monitor import HEARING_RE
from . import chains as CH

MSK = timezone(timedelta(hours=3))  # в Москве перехода на летнее время нет


def msk_now():
    return datetime.now(MSK).replace(tzinfo=None)


def e(s):
    return html.escape(str(s or ""))


def link(url, word="ДЕЛО"):
    """Ссылка на карточку дела на сайте суда, спрятанная в слово «ДЕЛО»."""
    return f' <a href="{html.escape(url, quote=True)}">{word}</a>' if url else ""


def norm(s):
    return (s or "").lower().replace("ё", "е")


# ---------- поиск по реестру ----------
def search_cases(db, query):
    q = norm(query).strip()
    tokens = [t for t in re.split(r"\s+", q) if t]
    if not tokens:
        return []
    res = []
    for c in db.cases():
        hay = norm(" ".join(str(c[k] or "") for k in ("client", "number", "uid", "court_name", "parties", "notes", "status", "category")))
        if all(t in hay for t in tokens):
            num = norm(c["number"])
            score = 0 if (num == q or num.startswith(q) or norm(c["uid"]) == q) else 1
            res.append((score, c))
    res.sort(key=lambda x: (x[0], x[1]["next_hearing"] or "9999"))
    return [c for _, c in res]


def cases_by_state(db, state):
    now = msk_now()
    out = []
    for c in db.cases():
        if state == "stale":
            lc = c["last_checked"]
            if c["monitored"] and (not lc or datetime.strptime(lc[:16], "%Y-%m-%d %H:%M") < now - timedelta(days=3)):
                out.append(c)
        elif state == "all":
            out.append(c)
        elif c["state"] == state:
            out.append(c)
    return out


def parse_period(arg: str):
    """'сегодня', 'завтра', 'неделя', 'месяц', 'ДД.ММ', 'ДД.ММ.ГГГГ', 'ДД.ММ-ДД.ММ' -> (начало, конец)."""
    today = msk_now().replace(hour=0, minute=0, second=0, microsecond=0)
    a = norm(arg).strip()
    if a in ("", "неделя", "week"):
        return today, today + timedelta(days=7)
    if a in ("сегодня", "today"):
        return today, today + timedelta(days=1)
    if a in ("завтра", "tomorrow"):
        return today + timedelta(days=1), today + timedelta(days=2)
    if a in ("месяц", "month"):
        return today, today + timedelta(days=31)

    def d(x):
        x = x.strip()
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%d.%m"):
            try:
                dt = datetime.strptime(x, fmt)
                if fmt == "%d.%m":
                    dt = dt.replace(year=today.year)
                return dt
            except ValueError:
                pass
        raise ValueError(x)
    parts = re.split(r"\s*[-–—]\s*", a)
    try:
        if len(parts) == 2:
            return d(parts[0]), d(parts[1]) + timedelta(days=1)
        start = d(parts[0])
        return start, start + timedelta(days=1)
    except ValueError:
        return None


def hearings(db, start, end):
    """Заседания из движения дел (сайт) и из вручную указанных дат; без повторов."""
    out = {}
    for c in db.cases():
        for ev in db.events(c["id"]):
            if not HEARING_RE.search(ev["name"] or ""):
                continue
            try:
                dt = datetime.strptime(f"{ev['event_date']} {ev['event_time'] or '00:00'}", "%d.%m.%Y %H:%M")
            except ValueError:
                continue
            if start <= dt < end:
                out[(c["id"], dt)] = (dt, c, ev["name"], ev["result"])
        if c["next_hearing"]:
            try:
                dt = datetime.strptime(c["next_hearing"], "%Y-%m-%d %H:%M")
            except ValueError:
                continue
            if start <= dt < end and (c["id"], dt) not in out:
                out[(c["id"], dt)] = (dt, c, "Судебное заседание", "")
    return sorted(out.values(), key=lambda x: x[0])


# ---------- оформление ----------
def case_line(c):
    parts = [f"<b>{e(c['number'] or c['uid'] or 'без номера')}</b>{link(c['url'])}"]
    if c["client"]:
        parts.append(e(c["client"]))
    from .display import short_category, short_parties
    parts.append(e(c["court_name"]))
    s = " — ".join(parts)
    sp = short_parties(c["parties"])
    if sp:
        s += f"\n    {e(sp)} ({e(short_category(c['category']))})"
    if c["next_hearing"]:
        s += f"\n    заседание: {e(fmt_dt(c['next_hearing']))}"
    if c["state"]:
        s += f" · {e(c['state'])}"
    return s


def fmt_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M").strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return s or ""


def case_card(db, c):
    lines = [f"<b>Дело {e(c['number'] or c['uid'] or '(номер будет получен с сайта суда)')}</b>{link(c['url'])}",
             f"Суд: {e(c['court_name'])}",
             f"Категория: {e(c['category'])}"]
    if c["uid"]:
        lines.append(f"УИД: <code>{e(c['uid'])}</code>")
    for label, key in (("Доверитель", "client"), ("Статус", "status"), ("Инстанция", "instance"),
                       ("Состояние", "state"), ("Стороны", "parties"), ("Примечания", "notes")):
        if c[key]:
            lines.append(f"{label}: {e(c[key])}")
    lines.append(f"Ближайшее заседание: {e(fmt_dt(c['next_hearing'])) if c['next_hearing'] else 'не назначено / не известно'}")
    evs = db.events(c["id"])
    if evs:
        last = evs[-1]
        lines.append(f"Последнее событие: {e(last['event_date'])} {e(last['event_time'])} — {e(last['name'])}"
                     + (f" ({e(last['result'])})" if last["result"] else ""))
    lines.append(f"Отслеживание: {'включено' if c['monitored'] else 'выключено'}; "
                 f"последняя проверка: {e(c['last_checked'] or 'не проводилась')}")
    return "\n".join(lines)


INST_SHORT = {"Первая инстанция": "I инст.", "Апелляция": "Апелляция", "Кассация": "Кассация"}


def group_chains(db, cases):
    """Найденные дела -> список цепочек (каждая — дела всех инстанций по порядку)."""
    allc = db.cases()
    chain_of, basis = CH.build(db, allc)
    seen, out = set(), []
    for c in cases:
        root = chain_of.get(c["id"], c["id"])
        if root in seen:
            continue
        seen.add(root)
        ms = [x for x in allc if chain_of.get(x["id"]) == root]
        ms.sort(key=lambda x: (CH.inst_num(x), x["entry_date"] or "", x["id"]))
        out.append(ms)
    return out, basis


def chain_line(ms):
    """Одна строка списка: доверитель и цепочка инстанций."""
    head = e(ms[0]["client"] or "") or e(ms[0]["parties"] or "")[:60]
    parts = []
    for c in ms:
        st = f", {e(c['state'])}" if c["state"] else ""
        parts.append(f"{INST_SHORT.get(c['instance'], e(c['instance'] or ''))}: <b>{e(c['number'] or c['uid'] or '')}</b>"
                     f"{link(c['url'])} ({e(short_court(c['court_name']))}{st})")
    return f"{head}\n    " + "\n    → ".join(parts)


def short_court(name):
    n = name or ""
    for a, b in (("районный суд г. Москвы", "райсуд"), ("городской суд Московской области", "горсуд МО"),
                 ("Московский областной суд", "Мособлсуд"), ("кассационный суд общей юрисдикции", "КСОЮ"),
                 ("Первый", "1"), ("Второй", "2")):
        n = n.replace(a, b)
    return n.strip()


def chain_card(db, case_id):
    ms, basis = CH.members(db, case_id)
    base = ms[0]
    uid = next((c["uid"] for c in ms if c["uid"]), "")
    lines = [f"<b>Дело {e(base['client'] or '')}</b>" + (f" — УИД <code>{e(uid)}</code>" if uid else "")]
    if base["parties"]:
        lines.append(f"Стороны: {e(base['parties'])}")
    levels = {c["instance"] for c in ms}
    for c in ms:
        lines.append(f"\n<b>{e(c['instance'] or 'Инстанция не определена')}</b> — {e(c['court_name'])}")
        lines.append(f"№ {e(c['number'] or '—')}{link(c['url'])}; состояние: {e(c['state'] or '—')}"
                     + (f"; дата рассмотрения {e(c['decision_date'])}" if c["decision_date"] else ""))
        evs = db.events(c["id"])
        if evs:
            last = evs[-1]
            lines.append(f"Последнее: {e(last['event_date'])} {e(last['name'])}" + (f" — {e(last['result'])}" if last["result"] else ""))
        if c["next_hearing"]:
            lines.append(f"Заседание: {e(fmt_dt(c['next_hearing']))}")
        if len(ms) > 1 and basis.get(c["id"]) and basis[c["id"]] != "uid":
            lines.append(f"<i>связь: {e(CH.BASIS[basis[c['id']]])}</i>")
    missing = [x for x in ("Первая инстанция", "Апелляция", "Кассация") if x not in levels]
    if missing and len(ms) >= 1:
        lines.append("\nВ реестре нет: " + ", ".join(m.lower() for m in missing)
                     + ("" if uid else " (без УИД автоматический поиск невозможен)"))
    return "\n".join(lines), ms


def chain_buttons(ms):
    rows = []
    btn = [{"text": f"{INST_SHORT.get(c['instance'], '?')}: {(c['number'] or '')[:18]}", "callback_data": f"cs:{c['id']}"} for c in ms]
    rows += [btn[i:i + 2] for i in range(0, len(btn), 2)]
    last = ms[-1]
    rows.append([{"text": "Найти другие инстанции", "callback_data": f"ap:{last['id']}"},
                 {"text": "Проверить цепочку", "callback_data": f"cc:{last['id']}"}])
    return rows


def case_buttons(c):
    cid = c["id"]
    rows = [[{"text": "Движение дела", "callback_data": f"ev:{cid}"},
             {"text": "Судебные акты", "callback_data": f"ac:{cid}"}],
            [{"text": "Проверить сейчас", "callback_data": f"ck:{cid}"},
             {"text": "Выключить отслеживание" if c["monitored"] else "Включить отслеживание",
              "callback_data": f"mt:{cid}"}]]
    rows.append([{"text": "Вся цепочка (все инстанции)", "callback_data": f"ch:{cid}"}])
    if c["url"]:
        rows.append([{"text": "Открыть на сайте суда", "url": c["url"]}])
    return rows


def list_with_buttons(cases, limit=10):
    """Текст списка и кнопки «подробнее» (для списков до limit дел)."""
    lines, buttons = [], []
    for i, c in enumerate(cases[:limit], 1):
        lines.append(f"{i}. {case_line(c)}")
        buttons.append({"text": f"{i}. {(c['number'] or c['uid'] or '')[:20]}", "callback_data": f"cs:{c['id']}"})
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return "\n".join(lines), rows


def events_text(db, c):
    evs = db.events(c["id"])
    if not evs:
        return f"По делу {e(c['number'] or c['uid'])} движение ещё не загружено. Нажмите «Проверить сейчас»."
    lines = [f"<b>Движение дела {e(c['number'] or c['uid'])}</b>{link(c['url'])}"]
    for ev in evs[-30:]:
        lines.append(f"• {e(ev['event_date'])} {e(ev['event_time'])} — {e(ev['name'])}"
                     + (f"\n    {e(ev['result'])}" if ev["result"] else ""))
    if len(evs) > 30:
        lines.insert(1, f"(показаны последние 30 из {len(evs)} событий)")
    return "\n".join(lines)


def xlsx_cases(cases, title="Дела"):
    wb = Workbook()
    ws = wb.active; ws.title = title[:31]
    ws.append(["Номер дела", "УИД", "Доверитель", "Суд", "Категория", "Статус", "Состояние",
               "Ближайшее заседание", "Стороны", "Ссылка"])
    for c in cases:
        ws.append([c["number"], c["uid"], c["client"], c["court_name"], c["category"], c["status"],
                   c["state"], fmt_dt(c["next_hearing"]), c["parties"], c["url"]])
    for col, w in zip("ABCDEFGHIJ", [20, 28, 24, 36, 24, 18, 16, 18, 50, 40]):
        ws.column_dimensions[col].width = w
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def xlsx_rows(headers, rows, title="Результаты"):
    wb = Workbook()
    ws = wb.active; ws.title = title[:31]
    ws.append(headers)
    for r in rows:
        ws.append(list(r))
    for i in range(len(headers)):
        ws.column_dimensions[chr(65 + i)].width = 30
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def summary_text(db):
    now = msk_now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    lines = [f"<b>Сводка на {now:%d.%m.%Y}</b>"]
    for label, a, b in (("Сегодня", today, today + timedelta(days=1)),
                        ("Завтра", today + timedelta(days=1), today + timedelta(days=2)),
                        ("Далее на неделе", today + timedelta(days=2), today + timedelta(days=8))):
        hs = hearings(db, a, b)
        lines.append(f"\n<b>{label}:</b> " + ("нет заседаний" if not hs else f"заседаний — {len(hs)}"))
        for dt, c, name, _ in hs:
            lines.append(f"• {dt:%d.%m %H:%M} — {e(c['number'] or c['uid'])}{link(c['url'])}, {e(c['client'] or '')}, "
                         f"{e(c['court_name'])} ({e(name)})")
    since = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    ch = db.changes_since(since)
    lines.append(f"\n<b>Изменения за сутки:</b> " + ("нет" if not ch else str(len(ch))))
    for x in ch[:25]:
        lines.append(f"• {e(x['number'])}{link(x['url'])} ({e(x['client'] or '')}): {e(x['description'])}")
    if len(ch) > 25:
        lines.append(f"… и ещё {len(ch) - 25}; полный перечень — команда /changes")
    stale = cases_by_state(db, "stale")
    if stale:
        lines.append(f"\nДел без успешной проверки более 3 дней: {len(stale)} (команда /cases → «Давно не проверялись»).")
    return "\n".join(lines)
