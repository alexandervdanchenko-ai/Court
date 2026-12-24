"""Поиск по реестру и оформление сообщений бота (без обращения к Telegram)."""
import html
import io
import re
from datetime import datetime, timedelta, timezone


from .monitor import HEARING_RE
from .hearing_slots import event_slot, parse_slot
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
        elif state == "failed":
            if c["monitored"] and c["check_status"] in ("error", "partial"):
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


def _hearing_value(raw):
    parsed = parse_slot(raw)
    if not parsed:
        return None
    dt, unknown = parsed
    return dt.date() if unknown else dt


def _scalar_hearing(raw, values):
    when = _hearing_value(raw)
    if (isinstance(when, datetime) and when.time() == datetime.min.time()
            and when not in values and when.date() in values):
        return when.date()
    return when


def hearings(db, start, end):
    """Заседания из движения дел и ближайшей даты. Без времени — date (не полночь)."""
    out = {}
    def in_range(when):
        if isinstance(when,datetime):
            return start<=when<end
        day=datetime.combine(when,datetime.min.time())
        return day<end and day+timedelta(days=1)>start

    from . import kad
    for c in db.cases():
        # KAD chronology dates are dates of publication/acts, not scheduled hearings.
        is_kad=kad.is_card_url(c["url"] or "") if "url" in c.keys() else False
        values = set()
        for ev in (() if is_kad else db.events(c["id"])):
            if not HEARING_RE.search(ev["name"] or ""):
                continue
            when = _hearing_value(event_slot(ev["event_date"], ev["event_time"]))
            if when is None:
                continue
            values.add(when)
            if in_range(when):
                out[(c["id"],when)]=(when,c,ev["name"],ev["result"])
        if c["next_hearing"]:
            when = _scalar_hearing(c["next_hearing"], values)
            if when is None:
                continue
            if in_range(when) and (c["id"],when) not in out:
                out[(c["id"],when)]=(when,c,"Судебное заседание","")
    return sorted(out.values(),key=lambda x: (
        x[0].date() if isinstance(x[0],datetime) else x[0],
        not isinstance(x[0],datetime),x[0].time() if isinstance(x[0],datetime) else datetime.min.time()
    ))


def hearing_time_label(when, include_year=False):
    fmt="%d.%m.%Y" if include_year else "%d.%m"
    if isinstance(when,datetime):
        return when.strftime(fmt+" %H:%M")
    return when.strftime(fmt)+" (время не указано)"


# ---------- оформление (сжато: ДЕЛО-ссылка, ответчик, суть) ----------
def fmt_dt(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M").strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        try:
            return hearing_time_label(datetime.strptime(s,"%Y-%m-%d").date(),include_year=True)
        except (TypeError,ValueError):
            return s or ""


def head(c):
    """«ДЕЛО» (ссылка на карточку) и номер дела (без номера материала после «~»)."""
    num = e((c["number"] or "").split("~")[0].strip() or c["uid"] or "без номера")
    return (f'<a href="{html.escape(c["url"], quote=True)}">ДЕЛО</a> <b>{num}</b>' if c["url"] else f"ДЕЛО <b>{num}</b>")


def defn(c):
    """Сторона ответчика — указывается во всех ответах о делах и заседаниях.
    Порядок: указанная вручную противная сторона → ответчик (адм. ответчик, должник) по сведениям сайта →
    для уголовных дел, материалов и КоАП — лицо, в отношении которого ведётся производство → заявитель."""
    from .display import PERSON_ROLES, SECOND_SIDE, _split_roles, defendant, initials, short_org
    opp = (c["opponent"] if "opponent" in c.keys() else "") or ""
    if opp.strip():
        return f"Ответчик: {e(short_org(opp))}"
    roles = _split_roles(c["parties"])
    has_def = any(any(r.startswith(x) for x in SECOND_SIDE) for r, _n in roles) or (not roles and " к " in (c["parties"] or ""))
    if has_def:
        return f"Ответчик: {e(defendant(c['parties']))}"
    for prefixes, label in ((("ПРИВЛЕКАЕМОЕ ЛИЦО",), "Привлекаемое лицо"), (PERSON_ROLES, "Лицо"),
                            (("ЗАЯВИТЕЛЬ", "ИСТЕЦ", "АДМИНИСТРАТИВНЫЙ ИСТЕЦ", "В ИНТЕРЕСАХ"), "Заявитель")):
        names = [initials(re.sub(r"\s*\(.*?\)", "", n)) for r, n in roles if r.startswith(prefixes)]
        if names:
            return f"{label}: {e(', '.join(dict.fromkeys(names)))}"
    return "Ответчик: не указан"


def result_text(c):
    """«Рассмотрено 16.01.2026: производство прекращено» — итог рассмотрения по сведениям сайта."""
    res = (c["result"] if "result" in c.keys() else "") or ""
    if not res and not c["decision_date"]:
        return ""
    return "Итог" + (f" {e(c['decision_date'])}" if c["decision_date"] else "") + (f": {e(res)}" if res else "")


def check_mark(c):
    """Пометка о сбое последней проверки (сайт недоступен, вкладки не загрузились)."""
    st = (c["check_status"] if "check_status" in c.keys() else "") or ""
    if st == "error":
        return "⚠️ сайт суда не отвечал при последней проверке"
    if st == "partial":
        return "⚠️ сведения получены не полностью: " + e(c["check_error"] or "")
    return ""


HALL_RE = re.compile(r"зал|каб|^[A-Za-zА-Яа-я]?\s?-?\d{1,4}\b|^№", re.I)


def hall(db, c, dt=None):
    """Зал судебного заседания: для указанного (или ближайшего) заседания, иначе — последнего."""
    from . import kad
    if "url" in c.keys() and kad.is_card_url(c["url"] or ""):
        return ""
    rows = [ev for ev in db.events(c["id"]) if HEARING_RE.search(ev["name"] or "")]
    values = {_hearing_value(event_slot(ev["event_date"], ev["event_time"])) for ev in rows}
    target = dt if dt is not None else _scalar_hearing(c["next_hearing"], values)
    matches = set()
    best = None
    for ev in rows:
        place = (ev["place"] if "place" in ev.keys() else None) or ""
        if not place:
            first = (ev["result"] or "").split(";")[0].strip()
            place = first if HALL_RE.search(first) else ""
        if not place:
            continue
        if target is not None and _hearing_value(event_slot(ev["event_date"], ev["event_time"])) == target:
            matches.add(place)
        best = place
    if target is not None or c["next_hearing"]:
        return next(iter(matches)) if len(matches) == 1 else ""
    return best or ""


def venue(db, c, dt=None):
    """«Суд, зал · судья» — для запроса конкретного дела или заседаний на дату."""
    from .display import court_short, initials
    parts = [e(court_short(c["court_name"]))]
    h = hall(db, c, dt)
    if h:
        parts[0] += f", {'' if re.search(r'зал|каб', h, re.I) else 'зал '}{e(h)}"
    if c["judge"]:
        parts.append(f"судья {e(initials(c['judge']))}")
    return " · ".join(p for p in parts if p)


def change_text(kind, text):
    """Сжатая запись изменения: без повторения вида изменения в тексте."""
    t = text or ""
    if kind and t.startswith(kind + ": "):
        t = t[len(kind) + 2:]
    t = re.sub(r"^Изменено «[^»]+»: ", "", t)
    t = re.sub(r"^Изменилась дата ближайшего заседания: ", "", t)
    t = re.sub(r"^Сведения о деле загружены с сайта суда: ", "", t)
    t = re.sub(r"^(Предварительное )?[Сс]удебное заседание — ", "", t) if kind == "Назначено заседание" else t
    t = t.replace(" — сохранён в папку дела", "").replace("Опубликован судебный акт ", "опубликован ")
    t = re.sub(r"[Бб]ыло «(.*?)», стало «(.*?)»", r"\1 → \2", t)
    t = re.sub(r"[Бб]ыло ([^,]+), стало (.+)$", r"\1 → \2", t)
    t = t.replace("событий в движении — ", "событий ").replace("участников — ", "участников ")
    kind = {"Состояние дела": "Состояние"}.get(kind, kind)
    return f"{kind}: {t}" if kind else t


def case_line(c):
    """Строка списка: ДЕЛО, ответчик, состояние и ближайшее заседание."""
    parts = [head(c), defn(c)]
    tail = []
    if c["next_hearing"]:
        tail.append(f"засед. {e(fmt_dt(c['next_hearing']))}")
    if c["state"]:
        tail.append(e(c["state"]) + (f" {e(c['decision_date'])}" if c["decision_date"] and c["state"] != "В производстве" else ""))
    if (c["check_status"] if "check_status" in c.keys() else "") in ("error", "partial"):
        tail.append("⚠️")
    return " · ".join(parts) + (f" · {' · '.join(tail)}" if tail else "")


# сбои и восстановление проверки, ошибки программы (в т. ч. ошибки скачивания судебных актов) — служебные сведения:
# остаются в журнале программы, в Telegram и уведомления Windows не отправляются
SERVICE_KINDS = ("Сбой проверки", "Проверка восстановлена", "Ошибка")

# ----- настраиваемые уведомления Telegram по типам изменений -----
# Для каждого типа изменения владелец задаёт: слать ли в Telegram и когда - сразу («instant»)
# или только в утренней сводке («summary»). По умолчанию обычные изменения шлются сразу,
# а служебные (сбой/восстановление/ошибка) выключены - как было раньше.
# Настройки хранятся в таблице notify_prefs (scope, kind, send, mode); scope = «owner»
# (заложена структура для будущих отдельных наборов для коллег и групп).
from .monitor import (KIND_HEARING, KIND_HEARING_DATE, KIND_ACT, KIND_ACT_REMOVED, KIND_RESULT,
                      KIND_WRIT, KIND_APPEAL, KIND_STATE, KIND_PARTIES, KIND_JUDGE, KIND_NO_HEARING,
                      KIND_EVENT_NEW, KIND_EVENT_CHANGED, KIND_EVENT_REMOVED, KIND_INFO, KIND_NUMBER,
                      KIND_COURT, KIND_FIRST, KIND_FAIL, KIND_RESTORED, KIND_ERROR)

# порядок и состав типов в окне настроек (служебные - в конце)
NOTIFY_KINDS = [
    KIND_HEARING, KIND_HEARING_DATE, KIND_ACT, KIND_ACT_REMOVED, KIND_RESULT,
    KIND_WRIT, KIND_APPEAL, KIND_STATE, KIND_PARTIES, KIND_JUDGE, KIND_NO_HEARING,
    KIND_EVENT_NEW, KIND_EVENT_CHANGED, KIND_EVENT_REMOVED, KIND_INFO, KIND_NUMBER, KIND_COURT, KIND_FIRST,
    KIND_FAIL, KIND_RESTORED, KIND_ERROR,
]
# типы, выключенные по умолчанию (служебные - раньше в Telegram не отправлялись вовсе)
NOTIFY_OFF_BY_DEFAULT = set(SERVICE_KINDS)
NOTIFY_MODES = (("instant", "сразу"), ("summary", "в утренней сводке"))


def _notify_default_send(kind):
    # неизвестный заранее тип (например, обращения ГАС) по умолчанию шлётся - поведение сохраняется
    return kind not in NOTIFY_OFF_BY_DEFAULT


def notify_pref(db, kind, scope="owner"):
    """(send, mode) для типа изменения: send - слать ли в Telegram, mode - instant/summary."""
    row = None
    try:
        row = db.conn.execute("SELECT send, mode FROM notify_prefs WHERE scope = ? AND kind = ?",
                              (scope, kind)).fetchone()
    except Exception:  # noqa — таблицы ещё нет (очень старая база) — работаем по умолчанию
        row = None
    if row is None:
        return _notify_default_send(kind), "instant"
    return bool(row["send"]), (row["mode"] or "instant")


def notify_send(db, kind, scope="owner") -> bool:
    """Нужно ли слать изменение этого типа в Telegram сразу (мгновенным уведомлением)."""
    send, mode = notify_pref(db, kind, scope)
    return bool(send) and mode != "summary"


def set_notify_pref(db, kind, send, mode="instant", scope="owner"):
    db.conn.execute(
        "INSERT INTO notify_prefs(scope, kind, send, mode) VALUES (?,?,?,?) "
        "ON CONFLICT(scope, kind) DO UPDATE SET send = excluded.send, mode = excluded.mode",
        (scope, kind, 1 if send else 0, mode or "instant"))
    db.conn.commit()


def last_changes(db, c, n=3):
    rows = db.conn.execute("SELECT * FROM changes WHERE case_id = ? AND COALESCE(kind, '') NOT IN (" + ",".join("?" * len(SERVICE_KINDS)) + ") "
                           "ORDER BY id DESC LIMIT ?", (c["id"], *SERVICE_KINDS, n)).fetchall()
    return [f"– {e(r['detected_at'][:10][8:10] + '.' + r['detected_at'][5:7])} {e(change_text(r['kind'], r['description']))}"
            for r in rows]


def case_card(db, c):
    """Конкретное дело: ДЕЛО, ответчик, суд, зал, судья, заседание, состояние, последние изменения."""
    inst = {"Первая инстанция": "I инстанция", "Апелляция": "апелляция", "Кассация": "кассация",
            "Верховный Суд РФ": "ВС РФ", "Конституционный Суд РФ": "КС РФ"}.get(c["instance"], "")
    lines = [head(c) + (f" ({inst})" if inst else "")]
    who = [x for x in (defn(c), f"доверитель {e(c['client'])}" if c["client"] else "") if x]
    if who:
        lines.append(" · ".join(who))
    lines.append(venue(db, c))
    if c["fi_number"] and c["instance"] != "Первая инстанция":
        lines.append(f"1-я инстанция: № {e(c['fi_number'].split('~')[0].strip())} ({e(c['fi_court'] or '')})")
    lines.append(f"Заседание: {e(fmt_dt(c['next_hearing']))}" if c["next_hearing"] else "Заседание: не назначено")
    today = msk_now().strftime("%Y-%m-%d")      # даты на сайтах судов — московские
    evs = [x for x in db.events(c["id"])
           if "/".join(reversed((x["event_date"] or "").split("."))).replace("/", "-") <= today]
    st = e(c["state"] or "—")
    if evs:
        last = evs[-1]
        st += f" · последнее: {e(last['event_date'][:5])} {e(last['name'])}" + (f" — {e(last['result'].split(';')[-1].strip())}" if last["result"] else "")
    lines.append(f"Состояние: {st}")
    r = result_text(c)
    if r:
        lines.append(r)
    from . import deadlines as DL
    for d in db.conn.execute("SELECT * FROM deadlines WHERE case_id = ? AND done = 0 ORDER BY due_date", (c["id"],)):
        lines.append(f"Срок: {e(d['title'])} — до {e(DL.fmt(DL.parse_date(d['due_date'])))} "
                     f"({e(DL.left_text(DL.days_left(d['due_date'])))})")
    try:
        from . import writs as WR
        ws = WR.state(db, c)
        if ws["title"] or ws["detail"]:
            lines.append(f"Исполнительный лист: {e(ws['title'] or '')}" + (f" — {e(ws['detail'])}" if ws["detail"] else ""))
    except Exception:  # noqa
        pass
    ch = last_changes(db, c)
    if ch:
        lines.append("Изменения:"); lines += ch
    return "\n".join(lines)


def hearing_lines(db, hs):
    """Заседания: время, ДЕЛО, ответчик; суд, зал, судья."""
    out = []
    for dt, c, name, _res in hs:
        out.append(f"<b>{hearing_time_label(dt)}</b> {head(c)} · {defn(c)}"
                   + ("" if re.match(r"^Судебное заседание$", name or "") else f" · {e(name)}"))
        out.append(f"    {venue(db, c, dt)}")
    return out


def grouped_changes(db, items, keep_service=False):
    """items: [(case_id, kind, text)] -> сжатые блоки по делам: ДЕЛО · Ответчик, затем изменения.
    keep_service=True оставляет служебные типы (их отбор делает вызывающая сторона по настройкам)."""
    by = {}
    for cid, kind, text in items:
        if not keep_service and kind in SERVICE_KINDS:
            continue
        by.setdefault(cid, []).append(change_text(kind, text))
    out = []
    for cid, lst in by.items():
        c = db.case(cid) if cid else None
        if not c:
            continue
        out.append(f"{head(c)} · {defn(c)}")
        out += [f"– {e(t)}" for t in lst]
    return out


INST_SHORT = {"Первая инстанция": "I инст.", "Апелляция": "Апелляция", "Кассация": "Кассация",
              "Верховный Суд РФ": "ВС РФ", "Конституционный Суд РФ": "КС РФ"}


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
    """Одна строка списка по цепочке: ДЕЛО последней инстанции, ответчик, состояние; нижестоящие — ссылками."""
    last = ms[-1]
    s = case_line(last)
    if len(ms) > 1:
        s += "\n    " + " → ".join(f"{INST_SHORT.get(c['instance'], '')}: {head(c)}" for c in ms)
    return s


def short_court(name):
    from .display import court_short
    return court_short(name)


def chain_card(db, case_id):
    ms, basis = CH.members(db, case_id)
    base = ms[-1]
    lines = [" · ".join(x for x in (defn(base), f"доверитель {e(base['client'])}" if base["client"] else "") if x) or "Дело"]
    for c in ms:
        st = e(c["state"] or "—") + (f" {e(c['decision_date'])}" if c["decision_date"] else "") \
            + (f": {e(c['result'])}" if c["result"] else "")
        lines.append(f"\n<b>{e(INST_SHORT.get(c['instance'], c['instance'] or ''))}</b> {head(c)} · {st}")
        lines.append(venue(db, c))
        if c["next_hearing"]:
            lines.append(f"Заседание: {e(fmt_dt(c['next_hearing']))}")
        if len(ms) > 1 and basis.get(c["id"]) == "heur":
            lines.append("<i>связь предположительная</i>")
    levels = {c["instance"] for c in ms}
    missing = [x for x in ("Первая инстанция", "Апелляция", "Кассация") if x not in levels]
    if missing:
        lines.append("\nНет в реестре: " + ", ".join(m.lower() for m in missing))
        fi = next((c for c in ms if c["fi_number"]), None)
        if "Первая инстанция" in missing and fi:
            lines.append(f"1-я инстанция: № {e(fi['fi_number'].split('~')[0].strip())} ({e(fi['fi_court'] or '')})")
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
    rows.append([{"text": "Вся цепочка (все инстанции)", "callback_data": f"ch:{cid}"},
                 {"text": "Сводный отчёт (Word)", "callback_data": f"rp:{cid}"}])
    try:
        from .casebrief import existing_brief
        btn = [{"text": "План к заседанию", "callback_data": f"pl:{cid}"}]
        if existing_brief(c) is not None:
            btn.append({"text": "Анализ дела (сводка)", "callback_data": f"br:{cid}"})
        rows.append(btn)
    except Exception:  # noqa
        pass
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
    from .display import defendant, short_org
    from openpyxl import Workbook     # только при выгрузке в Excel (Н15)
    wb = Workbook()
    ws = wb.active; ws.title = title[:31]
    ws.append(["Номер дела", "УИД", "Доверитель", "Ответчик", "Суд", "Категория", "Статус", "Состояние",
               "Поступило", "Рассмотрено", "Результат", "Ближайшее заседание", "Стороны", "Ссылка"])
    for c in cases:
        k = c.keys()
        ws.append([c["number"], c["uid"], c["client"], short_org((c["opponent"] if "opponent" in k else None) or defendant(c["parties"])),
                   c["court_name"], c["category"], c["status"], c["state"], c["entry_date"], c["decision_date"],
                   c["result"] if "result" in k else "", fmt_dt(c["next_hearing"]), c["parties"], c["url"]])
    for col, w in zip("ABCDEFGHIJKLMN", [20, 28, 24, 24, 36, 24, 18, 16, 12, 12, 40, 18, 50, 40]):
        ws.column_dimensions[col].width = w
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def xlsx_rows(headers, rows, title="Результаты"):
    from openpyxl import Workbook     # только при выгрузке в Excel (Н15)
    wb = Workbook()
    ws = wb.active; ws.title = title[:31]
    ws.append(headers)
    for r in rows:
        ws.append(list(r))
    from openpyxl.utils import get_column_letter
    for i in range(len(headers)):
        ws.column_dimensions[get_column_letter(i + 1)].width = 30
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def deadline_lines(db, within_days=30):
    """Невыполненные сроки: дата, сколько осталось, ДЕЛО, ответчик, вид срока."""
    from . import deadlines as DL
    out = []
    for r in DL.open_deadlines(db, within_days):
        c = db.case(r["case_id"])
        if not c:
            continue
        n = DL.days_left(r["due_date"])
        mark = "❗" if n is not None and n <= 3 else ""
        out.append(f"{mark}<b>{e(DL.fmt(DL.parse_date(r['due_date'])))}</b> ({e(DL.left_text(n))}) {head(c)} · {defn(c)}")
        legal = r["legal_due"] if "legal_due" in r.keys() else None
        out.append(f"    {e(r['title'])}" + (f" — {e(r['basis'])}" if r["basis"] else "")
                   + (f"; крайний день по закону {e(DL.fmt(DL.parse_date(legal)))}" if legal and legal != r["due_date"] else ""))
    return out


def gas_text(db, limit=15):
    """Последние обращения в ГАС «Правосудие» со статусами."""
    rows = db.conn.execute("SELECT * FROM gas_appeals ORDER BY id DESC").fetchall()
    from . import deadlines as DL
    rows = sorted(rows, key=lambda r: DL.parse_date(r["reg_date"]) or DL.parse_date("01.01.2000"), reverse=True)[:limit]
    if not rows:
        return ("Сведений об обращениях ещё нет: откройте в программе вкладку «ГАС «Правосудие»», "
                "войдите по электронной подписи и нажмите «Обновить обращения».")
    last = db.get_setting("gas_last", "")
    out = ["<b>ГАС «Правосудие»: обращения</b>" + (f" (обновлено {e(last)})" if last else "")]
    for r in rows:
        out.append(f"• {e((r['reg_date'] or '')[:10])} <b>{e(r['status'])}</b> — {e(r['kind'])}"
                   + (f", дело № {e(r['case_number'])}" if r["case_number"] else "") + f"\n    {e(r['court'])}")
    return "\n".join(out)


def summary_text(db, with_plan=True):
    now = msk_now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    lines = [f"<b>Сводка на {now:%d.%m.%Y}</b>"]
    for label, a, b in (("Сегодня", today, today + timedelta(days=1)),
                        ("Завтра", today + timedelta(days=1), today + timedelta(days=2)),
                        ("На неделе", today + timedelta(days=2), today + timedelta(days=8))):
        hs = hearings(db, a, b)
        lines.append(f"\n<b>{label}:</b> " + ("заседаний нет" if not hs else ""))
        lines += hearing_lines(db, hs)
    try:
        from .bot_briefs import summary_lines
        pl = summary_lines(db) if with_plan else []
        if pl:
            lines.append("\n<b>Подготовка к заседаниям сегодня и завтра:</b>")
            lines += pl
    except Exception:  # noqa
        pass
    try:
        from . import writs as WR
        wl = [(c, st) for c, st in WR.overview(db) if st["state"] in ("delayed", "need_request")]
        if wl:
            lines.append("\n<b>Исполнительные листы:</b>")
            for c, st in wl[:10]:
                lines.append(f"– {head(c)} · {e(st['title'])}: {e(st['detail'])}")
            if len(wl) > 10:
                lines.append(f"… и ещё {len(wl) - 10} — /writs")
    except Exception:  # noqa
        pass
    dl = deadline_lines(db, 7)
    if dl:
        lines.append("\n<b>Процессуальные сроки (7 дней и просроченные):</b>")
        lines += dl
    since = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    ch = [x for x in db.changes_since(since) if (x["kind"] if "kind" in x.keys() else None) not in SERVICE_KINDS]
    lines.append("\n<b>Изменения за сутки:</b> " + ("нет" if not ch else ""))
    lines += grouped_changes(db, [(x["case_id"], x["kind"] if "kind" in x.keys() else None, x["description"]) for x in ch[:40]])
    if len(ch) > 40:
        lines.append(f"… и ещё {len(ch) - 40} — /changes")
    gl = db.conn.execute("SELECT * FROM gas_log WHERE detected_at >= ? ORDER BY id", (since[:16],)).fetchall()
    if gl:
        lines.append("\n<b>ГАС «Правосудие» за сутки:</b>")
        lines += [f"– {e(x['text'])}" for x in gl[:15]]
    stale = cases_by_state(db, "stale")
    if stale:
        lines.append(f"\nНе проверялись более 3 дней: {len(stale)} — /cases")
    return "\n".join(lines)
