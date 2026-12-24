"""Исполнительные листы по делам: выданные (по сведениям сайта суда), запрошенные (заявления через ГАС «Правосудие»,
личный кабинет mos-gorsud.ru или внесённые вручную) и состояние по делу — для контроля выдачи и направления
исполнительных листов и обращений при задержке.

Исполнительные листы на взыскание государственной пошлины в доход бюджета (получатель — налоговый орган,
казначейство, бюджет; в наименовании — «госпошлина») выделяются отдельно: их направляет суд, и они не означают
выдачи исполнительного листа взыскателю.

Правовая основа (для пояснений в программе): исполнительный лист выдаётся судом взыскателю после вступления
судебного постановления в законную силу, за исключением случаев немедленного исполнения, либо по просьбе взыскателя
направляется судом для исполнения, в том числе в форме электронного документа (ч. 1 ст. 428 ГПК РФ); немедленному
исполнению подлежит, в частности, решение о восстановлении на работе и о выплате работнику заработной платы в течение
трёх месяцев (ст. 211 ГПК РФ). Срок «задержки» ниже (WAIT_DAYS) — ориентир для напоминания, а не нормативный срок.
"""
import hashlib
import json
import re
import secrets
from datetime import datetime

WAIT_DAYS = 10
DUTY_RE = re.compile(r"госпошлин|государственн\w*\s+пошлин|ифнс|фнс\b|налогов|уфк|казначейств|в\s+доход\s+(федеральн|местн|бюджет)|бюджет",
                     re.I)
FORCE_RE = re.compile(r"вступил\w*\s+в\s+(законную\s+)?силу|вступлени\w+\s+в\s+(законную\s+)?силу", re.I)
WRIT_EVENT_RE = re.compile(r"исполнительн\w*\s+(лист|документ)", re.I)
IMMEDIATE_RE = re.compile(r"восстанов\w*\s+на\s+работ", re.I)
WAYS = ["ГАС «Правосудие»", "Личный кабинет mos-gorsud.ru", "Лично в суде", "Почтой", "Иное"]
KINDS = {"main": "взыскателю", "duty": "госпошлина (в бюджет)", "other": "иное",
         "closed": "не требуется / получен вне программы"}
# Прогноз сайта («Вступит в силу 24.11.2026») — не факт вступления в силу.
FORECAST_RE = re.compile(r"вступит\b|будет\s+вступ|ожида", re.I)
# Отказ в иске: «Отказано в удовлетворении», «ОТКАЗАНО в удовлетворении иска», «в удовлетворении ... отказано».
REFUSED_RE = re.compile(r"^\s*(отказано|отказ\b|отклонено)|отказано\s+(полностью|в\s+удовлетворении)|"
                        r"в\s+удовлетворении\s+.*отказ|без\s+удовлетворения|без\s+рассмотрения|возвращ|прекращ|"
                        r"передано\s+по\s+подсудности|не\s+подсудно", re.I)
CLAIMANT_ROLE_RE = re.compile(r"(административный\s+истец|истец|заявитель|взыскатель)\s*:\s*([^;]+)", re.I)

STATE_TITLES = {
    "none": "",
    "not_in_force": "акт не вступил в силу",
    "need_request": "не запрошен",
    "requested": "запрошен",
    "delayed": "задержка выдачи",
    "issued": "выдан",
    "sent": "направлен",
    "closed": "не требуется",
}


def _date(s):
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", s or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _snap(c):
    try:
        return json.loads((c["site_snapshot"] if "site_snapshot" in c.keys() else None) or "{}")
    except ValueError:
        return {}


def kind_of(text):
    return "duty" if DUTY_RE.search(text or "") else "main"


def site_writs(c):
    """Исполнительные листы из сведений сайта суда: [{key, issued, number, status, recipient, kind, raw}]."""
    out = []
    info = _snap(c).get("info", {})
    for k in sorted(info, key=lambda x: int(re.sub(r"\D", "", x) or 0)):
        if not k.startswith("Исполнительный лист"):
            continue
        raw = info[k] or ""
        parts = [p.strip() for p in raw.split(";") if p.strip()]
        issued = next((m.group(0) for p in parts for m in [re.search(r"\d{2}\.\d{2}\.\d{4}", p)] if m), "")
        number = next((p for p in parts if re.search(r"\b(ФС|ВС|АС|ФА)\b|№|серия|\d{6,}", p, re.I)), "")
        status = next((p for p in parts if re.search(r"выдан|направлен|отозван|возвращ|исполнен|получен", p, re.I)
                       and p != number), "")
        recipient = next((p for p in parts if p not in (number, status) and not p.startswith("выдан ")
                          and re.search(r"[А-Яа-я]{3}", p)), "")
        out.append({"key": "site:" + hashlib.sha1(re.sub(r"\s+", " ", raw.lower()).encode()).hexdigest()[:16],
                    "issued": issued, "number": number, "status": status, "recipient": recipient,
                    "kind": kind_of(raw), "raw": raw})
    return out


def writ_events(db, case_id):
    """События движения дела об исполнительных листах (sudrf: «Выдан исполнительный лист» и т. п.)."""
    return [dict(e) for e in db.conn.execute(
        "SELECT event_date, name, result FROM events WHERE case_id = ? AND COALESCE(removed, 0) = 0", (case_id,))
        if WRIT_EVENT_RE.search(f"{e['name']} {e['result'] or ''}")]


def force_date(db, c, now=None):
    """Дата вступления судебного акта в законную силу (по сведениям карточки или движению дела).

    Прогноз сайта («Вступит в силу 24.11.2026») и любая дата позже сегодняшней фактом вступления в силу не считаются:
    до этой даты акт может быть обжалован, и исполнительный лист не выдаётся (ч. 1 ст. 428 ГПК РФ)."""
    now = now or datetime.now()
    from_info = _force_from_info(c, now)
    if from_info is not None:
        return from_info
    return _force_from_events(db.conn.execute(
        "SELECT event_date, name, result FROM events WHERE case_id = ? AND COALESCE(removed, 0) = 0",
        (c["id"],)), now)


def _force_from_info(c, now):
    info = _snap(c).get("info", {})
    for k, v in info.items():
        if FORCE_RE.search(k) or re.search(r"вступлени", k, re.I):
            if FORECAST_RE.search(v or ""):
                continue
            d = _date(v)
            if d and d <= now:
                return d
    return None


def _force_from_events(events, now):
    best = None
    for e in events:
        if FORCE_RE.search(f"{e['name']} {e['result'] or ''}"):
            d = _date(e["event_date"])
            if d and d <= now and (best is None or d > best):
                best = d
    return best


def requests(db, case_id):
    """Учтённые запросы и записи об исполнительных листах (таблица writs)."""
    return db.conn.execute("SELECT * FROM writs WHERE case_id = ? ORDER BY COALESCE(requested, issued, ''), id",
                           (case_id,)).fetchall()


def add(db, case_id, kind="main", requested="", way="", ref="", issued="", number="", recipient="", sent="",
        received="", note="", source="вручную", key=None):
    cur = db.conn.execute(
        "INSERT INTO writs(case_id, kind, source, site_key, requested, request_way, request_ref, issued, number, "
        "recipient, sent, received, note, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (case_id, kind, source, key or "manual:" + secrets.token_hex(8), requested, way, ref, issued, number,
         recipient, sent, received, note, datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.conn.commit()
    return cur.lastrowid


FIELDS = ("kind", "requested", "request_way", "request_ref", "issued", "number", "recipient", "sent", "received", "note")


def update(db, writ_id, **fields):
    f = {k: v for k, v in fields.items() if k in FIELDS}
    if f:
        db.conn.execute(f"UPDATE writs SET {', '.join(k + ' = ?' for k in f)}, updated_at = ? WHERE id = ?",
                        (*f.values(), datetime.now().strftime("%Y-%m-%d %H:%M"), writ_id))
        db.conn.commit()


def delete(db, writ_id):
    db.conn.execute("DELETE FROM writs WHERE id = ?", (writ_id,))
    db.conn.commit()


def refresh_case(db, c):
    """Перенос в таблицу writs: выданные листы с сайта суда и заявления о выдаче, поданные через ГАС «Правосудие»
    и личный кабинет mos-gorsud.ru. Записи, внесённые вручную, не изменяются. Возвращает число новых записей."""
    n = 0
    have = {r["site_key"]: r for r in requests(db, c["id"])}
    for w in site_writs(c):
        r = have.get(w["key"])
        if r is None:
            add(db, c["id"], w["kind"], issued=w["issued"], number=w["number"], recipient=w["recipient"],
                note=w["status"] or w["raw"], source="сайт суда", key=w["key"])
            n += 1
        elif (r["note"] or "") != (w["status"] or w["raw"]) and r["source"] == "сайт суда":
            update(db, r["id"], note=w["status"] or w["raw"])
    for a in db.conn.execute("SELECT * FROM gas_appeals WHERE case_id = ?", (c["id"],)):
        if re.search(r"исполнительн", a["kind"] or "", re.I) and ("gas:" + (a["number"] or "")) not in have:
            add(db, c["id"], "main", requested=(a["reg_date"] or "")[:10], way=WAYS[0], ref=a["number"] or "",
                note=a["status"] or "", source="ГАС «Правосудие»", key="gas:" + (a["number"] or ""))
            n += 1
    for m in db.conn.execute("SELECT * FROM mos_lk WHERE case_id = ? AND kind = 'doc'", (c["id"],)):
        text = " ".join(str(m[k] or "") for k in ("status", "comment", "number"))
        if re.search(r"исполнительн", text, re.I) and ("lk:" + (m["ext_id"] or "")) not in have:
            add(db, c["id"], "main", requested=(m["filed"] or "")[:10], way=WAYS[1], ref=m["number"] or "",
                note=m["status"] or "", source="mos-gorsud.ru", key="lk:" + (m["ext_id"] or ""))
            n += 1
    return n


def refresh_all(db):
    n = 0
    for c in db.cases():
        try:
            n += refresh_case(db, c)
        except Exception:  # noqa — сведения одного дела не должны останавливать остальные
            continue
    return n


def _surname(name):
    w = re.findall(r"[А-ЯЁа-яё-]{3,}", name or "")
    return w[0].lower().replace("ё", "е") if w else ""


def _claimant(c):
    """Доверитель — истец (заявитель, взыскатель): исполнительный лист нужен ему.

    Если процессуальный статус в карточке не указан, доверитель ищется среди истцов в сведениях о сторонах
    («Истец: Кирьязова Е.А.; Ответчик: Кирьязов К.Ю.» — доверитель Кирьязов не истец)."""
    st = (c["status"] or "").lower()
    if st:
        return any(x in st for x in ("истец", "заявител", "взыскател", "административный истец"))
    parties = (c["parties"] if "parties" in c.keys() else "") or ""
    sur = _surname(c["client"] if "client" in c.keys() else "")
    claimants = [m.group(2) for m in CLAIMANT_ROLE_RE.finditer(parties)]
    if not sur or not claimants:
        return True
    return any(re.search(rf"(?<![а-яё]){re.escape(sur)}(?![а-яё])", x.lower().replace("ё", "е")) for x in claimants)


def _won(c):
    res = (c["result"] if "result" in c.keys() else "") or ""
    return bool(re.search(r"удовлетвор|взыск", res, re.I)) and not REFUSED_RE.search(res)


def state(db, c, now=None):
    """Состояние по исполнительным листам дела: {'state', 'title', 'detail', 'force', 'main', 'duty', 'requests',
    'days', 'immediate', 'template'}."""
    now = now or datetime.now()
    rows = [dict(r) for r in requests(db, c["id"])]
    return _state_from_evidence(c, now, rows, writ_events(db, c["id"]), force_date(db, c, now))


def _state_from_evidence(c, now, rows, evs, force):
    main = [r for r in rows if r["kind"] == "main" and (r["issued"] or r["sent"] or r["received"])]
    duty = [r for r in rows if r["kind"] == "duty"]
    reqs = [r for r in rows if r["kind"] == "main" and r["requested"] and not (r["issued"] or r["sent"] or r["received"])]
    closed = [r for r in rows if r["kind"] == "closed"]
    res = (c["result"] if "result" in c.keys() else "") or ""
    immediate = bool(IMMEDIATE_RE.search(res))
    out = {"force": force.strftime("%d.%m.%Y") if force else "", "main": main, "duty": duty, "requests": reqs,
           "events": evs, "immediate": immediate, "days": None, "template": None}
    if closed:
        out.update(state="closed", detail=closed[-1]["note"] or "отмечено пользователем")
    elif main:
        last = main[-1]
        sent = last["sent"] or ("направлен" in (last["note"] or "").lower())
        out.update(state="sent" if sent else "issued",
                   detail=", ".join(x for x in (f"№ {last['number']}" if last["number"] else "",
                                                f"выдан {last['issued']}" if last["issued"] else "",
                                                last["recipient"] or "", last["note"] or "") if x))
    elif reqs:
        d = _date(reqs[-1]["requested"]) or now
        days = (now - d).days
        out.update(days=days, state="delayed" if days >= WAIT_DAYS else "requested",
                   detail=f"заявление от {reqs[-1]['requested']} ({reqs[-1]['request_way'] or 'способ не указан'}), "
                          f"прошло {days} дн.")
        if days >= WAIT_DAYS:
            out["template"] = "Не выдан исполнительный лист"
    elif (force or immediate) and _claimant(c) and _won(c):
        detail = ("решение подлежит немедленному исполнению (ст. 211 ГПК РФ)" if immediate and not force
                  else f"акт вступил в силу {out['force']}") + "; заявление о выдаче не учтено"
        if force and (now - force).days > 3 * 365:
            detail += ("; прошло больше трёх лет - срок предъявления листа (ч. 1 ст. 21 Федерального закона № 229-ФЗ) мог "
                       "истечь; если лист получен вне программы - отметьте «не требуется» (set_writ, kind=closed)")
        out.update(state="need_request", detail=detail)
    elif _claimant(c) and _won(c) and not force:
        out.update(state="not_in_force", detail="")
    else:
        out.update(state="none", detail="")
    if duty:
        out["detail"] = (out["detail"] + "; " if out["detail"] else "") + f"ИЛ на госпошлину: {len(duty)}"
    out["title"] = STATE_TITLES[out["state"]]
    return out


def state_many(db, cases, now=None):
    """Registry-only read snapshot; ordinary single-case reads stay available.

    Two ordered streaming reads, no cache or writes. The current schema's
    UNIQUE(case_id, fingerprint) is the existing per-case event lookup order;
    id breaks ties (including null fingerprints). Keep only relevant event
    facts and the requested cases. Broken/older source falls back to the
    independently isolated single-case behavior used by the registry.
    """
    now = now or datetime.now()
    cases = list(cases)
    if not cases:
        return {}

    def legacy():
        result = {}
        for case in cases:
            try:
                result[case["id"]] = state(db, case, now)
            except Exception:
                pass
        return result

    try:
        wanted = {case["id"] for case in cases}
        rows_by_case, events_by_case = {}, {}
        for row in db.conn.execute(
                "SELECT * FROM writs ORDER BY case_id, COALESCE(requested, issued, ''), id"):
            cid = row["case_id"]
            if cid in wanted:
                rows_by_case.setdefault(cid, []).append(dict(row))
        for row in db.conn.execute(
                "SELECT case_id, event_date, name, result FROM events "
                "WHERE COALESCE(removed, 0) = 0 ORDER BY case_id, fingerprint, id"):
            cid = row["case_id"]
            if cid not in wanted:
                continue
            hay = f"{row['name']} {row['result'] or ''}"
            if WRIT_EVENT_RE.search(hay) or FORCE_RE.search(hay):
                events_by_case.setdefault(cid, []).append(
                    {key: row[key] for key in ("event_date", "name", "result")})
    except Exception:
        return legacy()

    result = {}
    for case in cases:
        try:
            cid = case["id"]
            events = events_by_case.get(cid, ())
            evs = [e for e in events if WRIT_EVENT_RE.search(f"{e['name']} {e['result'] or ''}")]
            force = _force_from_info(case, now)
            if force is None:
                force = _force_from_events(events, now)
            result[cid] = _state_from_evidence(case, now, rows_by_case.get(cid, ()), evs, force)
        except Exception:
            pass
    return result


def short(st):
    """Краткая отметка для таблицы дел."""
    s = st["state"]
    if s == "delayed":
        return f"⚠ задержка {st['days']} дн."
    if s == "requested":
        return f"запрошен ({st['days']} дн.)"
    if s in ("issued", "sent", "need_request"):
        return st["title"]
    return ""


def overview(db, now=None):
    """Дела, требующие внимания: задержка выдачи, не запрошен, запрошен — для бота, помощника и сводки."""
    out = []
    for c in db.cases():
        if (c["state"] or "") == "Архив":
            continue
        st = state(db, c, now)
        if st["state"] in ("delayed", "need_request", "requested"):
            out.append((c, st))
    order = {"delayed": 0, "need_request": 1, "requested": 2}
    out.sort(key=lambda x: (order[x[1]["state"]], -(x[1]["days"] or 0)))
    return out
