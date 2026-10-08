"""Вкладка «Суммы» карточки дела для ИИ-помощника: get_sums / set_sums (инструменты подключения court-monitor).

Работает на той же модели, что и окно программы (таблица case_money, расчёт — calc236.compute); сведения о расчёте
(дата, источник, комментарий) — таблица case_money_calc. Суммы хранятся в копейках (целые числа), итоги считаются
программой в копейках — без ошибок округления:
- «Итого имущественные требования» — строки, участвующие в итоге, кроме вида «Моральный вред»;
- «Всего» — с моральным вредом;
- по каждому виду отдельно.
Строки, внесённые через set_sums, помечаются source = «ИИ»; replace=true заменяет только их, строки пользователя
сохраняются. Каждое изменение записывается в журнал изменений по делу и отменяется через undo_changes.
"""
from datetime import date, datetime

from . import calc236 as C

ROW_KEYS = ("row_id", "kind", "title", "amount", "period_from", "period_to", "basis", "formula", "daily_increment",
            "increment_unit", "included_in_total", "note", "delete", "status", "paid_on")


def _iso(v, what):
    if v in (None, ""):
        return ""
    d = C._d(str(v))
    if not d:
        raise ValueError(f"{what}: дата в виде ДД.ММ.ГГГГ")
    return d.isoformat()


def _ru(v):
    d = C._d(v) if v else None
    return d.strftime("%d.%m.%Y") if d else None


def meta(db, case_id):
    r = db.conn.execute("SELECT * FROM case_money_calc WHERE case_id = ?", (case_id,)).fetchone()
    return dict(r) if r else {}


def row_value_kop(it, today, db):
    """Сумма строки (с компенсацией по ст. 236, если она начисляется по строке) в копейках на дату today."""
    r = C.compute(it, today, db)
    return C.kop(f"{r['principal']:.2f}") + C.kop(f"{r['interest']:.2f}"), r


def _row_out(it, today, db):
    total, r = row_value_kop(it, today, db)
    k = it.keys()
    inc = it["increment_kop"] if "increment_kop" in k else None
    base_kop = it["amount_kop"] if "amount_kop" in k and it["amount_kop"] is not None else C.kop(f"{r['principal']:.2f}")
    return {k2: v for k2, v in {
        "row_id": it["id"], "kind": C.KINDS.get(it["kind"], it["kind"]), "kind_key": it["kind"],
        "status": C.STATUSES.get(it["status"], it["status"]), "title": it["title"],
        "amount": C.rub_kop(base_kop), "amount_today": C.rub_kop(total),
        "period_from": _ru(it["date_from"]), "period_to": _ru(it["date_to"]),
        "basis": it["basis"] if "basis" in k else None, "formula": it["formula"] if "formula" in k else None,
        "daily_increment": C.rub_kop(inc) if inc else None,
        "increment_unit": C.INCREMENT_UNITS.get(it["increment_unit"]) if "increment_unit" in k and it["increment_unit"] else None,
        "included_in_total": bool(it["included"]) if "included" in k else True,
        "note": it["note"], "source": (it["source"] if "source" in k else None) or "пользователь",
        "paid_on": _ru(it["paid_on"]), "calculation": r["lines"] or None,
    }.items() if v not in (None, "")}


def totals_kop(rows_vals):
    """rows_vals: [(вид, участвует в итоге, копейки)] -> {'by_kind', 'property', 'total'} в копейках."""
    by, prop, total = {}, 0, 0
    for kind, included, v in rows_vals:
        if not included:
            continue
        by[kind] = by.get(kind, 0) + v
        total += v
        if kind != "moral":
            prop += v
    return {"by_kind": by, "property": prop, "total": total}


def _fmt_totals(t):
    return {"Итого имущественные требования": C.rub_kop(t["property"]), "Всего": C.rub_kop(t["total"]),
            "По видам": {C.KINDS.get(k, k): C.rub_kop(v) for k, v in t["by_kind"].items()}}


def get_sums(db, case, today=None):
    """Строки вкладки «Суммы», итоги и сведения о расчёте."""
    today = C._d(today) or date.today()
    cid = case["id"]
    m = meta(db, cid)
    rows = list(C.items(db, cid))
    out_rows, vals_today, vals_calc, by_status = [], [], [], {}
    calc_d = C._d(m.get("calc_date")) if m.get("calc_date") else None
    for it in rows:
        inc = bool(it["included"]) if "included" in it.keys() else True
        v, _r = row_value_kop(it, today, db)
        vals_today.append((it["kind"], inc, v))
        by_status.setdefault(it["status"] or "planned", []).append((it["kind"], inc, v))
        if calc_d:
            vals_calc.append((it["kind"], inc, row_value_kop(it, calc_d, db)[0]))
        out_rows.append(_row_out(it, today, db))
    res = {"case_id": cid, "number": case["number"], "rows": out_rows,
           "totals": _fmt_totals(totals_kop(vals_today)), "totals_date": today.strftime("%d.%m.%Y"),
           "calc_date": _ru(m.get("calc_date")), "source": m.get("source") or None, "note": m.get("note") or None}
    if calc_d and calc_d != today:
        res["totals_on_calc_date"] = _fmt_totals(totals_kop(vals_calc))
    if len(by_status) > 1 or "awarded" in by_status:
        res["totals_by_status"] = {C.STATUSES.get(s, s): _fmt_totals(totals_kop(v)) for s, v in by_status.items()}
    rec = [_receipt_out(r) for r in C.receipts(db, cid)]
    if rec:
        got = sum(C.kop(x["amount"]) for x in rec)
        aw = totals_kop(by_status.get("awarded", []))["total"]
        res["received"] = rec
        res["received_totals"] = {"Получено": C.rub_kop(got), "Взыскано по решениям": C.rub_kop(aw),
                                  "Остаток к получению": C.rub_kop(max(aw - got, 0))}
    res["kinds"] = list(C.KINDS.values())
    return {k: v for k, v in res.items() if v is not None}


def _receipt_out(r):
    return {k: v for k, v in {"receipt_id": r["id"], "date": _ru(r["paid_date"]), "amount": C.rub_kop(r["amount_kop"]),
                              "way": r["way"], "document": r["document"], "note": r["note"],
                              "source": r["source"]}.items() if v not in (None, "")}


def summary(db, case, today=None):
    """Краткая сводка для get_case: итоги и дата расчёта (или None, если сумм нет)."""
    if not db.conn.execute("SELECT 1 FROM case_money WHERE case_id = ? LIMIT 1", (case["id"],)).fetchone():
        return None
    g = get_sums(db, case, today)
    return {k: g[k] for k in ("totals", "totals_date", "calc_date", "source", "received_totals") if k in g} | \
        {"rows": len(g["rows"])}


def snapshot(db, case_id):
    rows = [dict(r) for r in db.conn.execute("SELECT * FROM case_money WHERE case_id = ?", (case_id,))]
    return rows, meta(db, case_id)


def snapshot_receipts(db, case_id):
    return [dict(r) for r in db.conn.execute("SELECT * FROM case_money_received WHERE case_id = ?", (case_id,))]


def restore(db, case_id, rows, m, receipts=None):
    """Вернуть вкладку «Суммы» дела к сохранённому состоянию (для undo_changes)."""
    db.conn.execute("DELETE FROM case_money WHERE case_id = ?", (case_id,))
    for r in rows:
        cols = list(r)
        db.conn.execute(f"INSERT INTO case_money({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [r[c] for c in cols])
    db.conn.execute("DELETE FROM case_money_calc WHERE case_id = ?", (case_id,))
    if m:
        cols = list(m)
        db.conn.execute(f"INSERT INTO case_money_calc({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [m[c] for c in cols])
    if receipts is not None:
        db.conn.execute("DELETE FROM case_money_received WHERE case_id = ?", (case_id,))
        for r in receipts:
            cols = list(r)
            db.conn.execute(f"INSERT INTO case_money_received({', '.join(cols)}) VALUES "
                            f"({', '.join('?' * len(cols))})", [r[c] for c in cols])
    db.conn.commit()


def _fields(row, calc_iso, new):
    f = {}
    if "kind" in row or new:
        f["kind"] = C.kind_key(row.get("kind") or "")
    if "title" in row:
        f["title"] = (row.get("title") or "").strip()
    if "amount" in row or new:
        if row.get("amount") in (None, ""):
            raise ValueError("amount: укажите сумму")
        f["amount_kop"] = C.kop(row["amount"])
        f["amount"] = f["amount_kop"] / 100
        f["mode"] = "fixed"
        f["base_date"] = calc_iso
    if "period_from" in row:
        f["date_from"] = _iso(row.get("period_from"), "period_from")
    if "period_to" in row:
        f["date_to"] = _iso(row.get("period_to"), "period_to")
    for k in ("basis", "formula", "note"):
        if k in row:
            f[k] = (row.get(k) or "").strip()
    if "daily_increment" in row:
        f["increment_kop"] = C.kop(row["daily_increment"]) if row.get("daily_increment") not in (None, "", 0) else None
    if "increment_unit" in row:
        f["increment_unit"] = C.unit_key(row.get("increment_unit"))
    if f.get("increment_kop") and not f.get("increment_unit") and new:
        f["increment_unit"] = "workday"
    if "included_in_total" in row:
        f["included"] = 0 if row["included_in_total"] in (False, 0, "0", "нет", "false") else 1
    if "status" in row and row["status"]:
        st = str(row["status"]).strip().lower()
        f["status"] = "awarded" if st in ("awarded", "взыскано") else \
            "planned" if st in ("planned", "к взысканию", "заявлено к взысканию", "заявлено") else None
        if f["status"] is None:
            raise ValueError("status: «заявлено к взысканию» (planned) или «взыскано» (awarded)")
    if "paid_on" in row:
        f["paid_on"] = _iso(row.get("paid_on"), "paid_on")
    return f


RECEIPT_KEYS = ("receipt_id", "date", "amount", "way", "document", "note", "delete")


def _receipt_plan(db, cid, receipts):
    own = {r["id"] for r in C.receipts(db, cid)}
    plan = []
    for r in receipts:
        bad = [k for k in r if k not in RECEIPT_KEYS]
        if bad:
            raise ValueError("неизвестные поля получения: " + ", ".join(bad) + "; допустимые: " + ", ".join(RECEIPT_KEYS))
        rid = r.get("receipt_id")
        f = {}
        if "date" in r:
            f["paid_date"] = _iso(r.get("date"), "date") or None
        if "amount" in r:
            if r.get("amount") in (None, ""):
                raise ValueError("amount: укажите полученную сумму")
            f["amount_kop"] = C.kop(r["amount"])
        for k in ("way", "document", "note"):
            if k in r:
                f[k] = (r.get(k) or "").strip()
        if rid not in (None, ""):
            rid = int(rid)
            if rid not in own:
                raise ValueError(f"получение {rid} не относится к этому делу (receipt_id — из get_sums)")
            plan.append(("delete", rid, None) if r.get("delete") else ("update", rid, f))
        elif r.get("delete"):
            raise ValueError("для удаления получения укажите receipt_id")
        else:
            if not f.get("amount_kop"):
                raise ValueError("amount: укажите полученную сумму")
            f["source"] = "ИИ"
            plan.append(("add", None, f))
    return plan


def set_sums(db, case, rows=None, replace=False, calc_date=None, source=None, note=None, undo=None, today=None,
             receipts=None):
    """Изменение вкладки «Суммы». Возвращает (итоговое состояние как get_sums, текст для журнала)."""
    cid = case["id"]
    rows = list(rows or [])
    for r in rows:
        bad = [k for k in r if k not in ROW_KEYS]
        if bad:
            raise ValueError("неизвестные поля строки: " + ", ".join(bad) + "; допустимые: " + ", ".join(ROW_KEYS))
    calc_iso = _iso(calc_date, "calc_date") if calc_date else (meta(db, cid).get("calc_date") or date.today().isoformat())
    # проверка всех строк до изменения базы (ошибка в одной строке не оставляет вкладку изменённой наполовину)
    plan = []
    own = {r["id"]: r for r in C.items(db, cid)}
    for r in rows:
        rid = r.get("row_id")
        if rid not in (None, ""):
            rid = int(rid)
            if rid not in own:
                raise ValueError(f"строка {rid} не относится к этому делу (row_id — из get_sums)")
            plan.append(("delete", rid, None) if r.get("delete") else ("update", rid, _fields(r, calc_iso, False)))
        elif r.get("delete"):
            raise ValueError("для удаления укажите row_id")
        else:
            f = _fields(r, calc_iso, True)
            f.setdefault("status", "planned")
            plan.append(("add", None, f))
    rplan = _receipt_plan(db, cid, list(receipts or []))
    before = snapshot(db, cid)
    before_rec = snapshot_receipts(db, cid)
    added = changed = deleted = removed_ai = 0
    if replace:
        removed_ai = db.conn.execute("DELETE FROM case_money WHERE case_id = ? AND source = 'ИИ'", (cid,)).rowcount
    for op, rid, f in plan:
        if op == "delete":
            C.delete(db, rid); deleted += 1
        elif op == "update":
            if replace and own[rid]["source"] == "ИИ":
                continue                          # строка ИИ уже заменена новым набором
            C.save(db, cid, f, rid); changed += 1
        else:
            f["source"] = "ИИ"
            C.save(db, cid, f); added += 1
    r_added = r_changed = r_deleted = 0
    for op, rid, f in rplan:
        if op == "delete":
            C.delete_receipt(db, rid); r_deleted += 1
        elif op == "update":
            C.save_receipt(db, cid, f, rid); r_changed += 1
        else:
            C.save_receipt(db, cid, f); r_added += 1
    if calc_date is not None or source is not None or note is not None:
        m = meta(db, cid)
        db.conn.execute(
            "INSERT INTO case_money_calc(case_id, calc_date, source, note, updated_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(case_id) DO UPDATE SET calc_date = excluded.calc_date, source = excluded.source, "
            "note = excluded.note, updated_at = excluded.updated_at",
            (cid, calc_iso if calc_date is not None else m.get("calc_date"),
             source if source is not None else m.get("source"), note if note is not None else m.get("note"),
             datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    db.conn.commit()
    if undo is not None:
        undo.append(("money", cid, before[0], before[1], before_rec))
    state = get_sums(db, case, today)
    parts = []
    if removed_ai:
        parts.append(f"заменено строк ИИ: {removed_ai}")
    for n, w in ((added, "добавлено"), (changed, "изменено"), (deleted, "удалено"),
                 (r_added, "получений добавлено"), (r_changed, "получений изменено"), (r_deleted, "получений удалено")):
        if n:
            parts.append(f"{w}: {n}")
    text = ("Суммы по делу (вкладка «Суммы») изменены через Claude: " + (", ".join(parts) or "сведения о расчёте")
            + f"; итого имущественные требования {state['totals']['Итого имущественные требования']} ₽, "
              f"всего {state['totals']['Всего']} ₽"
            + (f"; получено {state['received_totals']['Получено']} ₽" if state.get("received_totals") else "")
            + (f" (расчёт на {state['calc_date']})" if state.get("calc_date") else ""))
    db.add_change(cid, text, "Суммы")
    return state, text
