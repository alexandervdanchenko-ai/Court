"""План подготовки к судебному заседанию: перечень действий по делу (процессуальных и тактических).

Пункты добавляет ИИ-помощник по итогам анализа материалов дела, стенограмм и расшифровок аудиозаписей заседаний
(источник «ИИ») или пользователь вручную. Пункт привязан к заседанию (дата и время) или к делу в целом; его можно
отметить выполненным. Повторный анализ заменяет невыполненные пункты ИИ по тому же заседанию, а выполненные
и добавленные вручную пункты сохраняются."""
from datetime import datetime, timedelta

KINDS = ["Возражения / пояснения", "Доказательства", "Ходатайство", "Истребование доказательств",
         "Допрос свидетеля / стороны", "Тактика", "Документ", "Иное"]
AI = "ИИ"
MANUAL = "вручную"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def norm_dt(s):
    """«05.10.2026 10:40», «2026-10-05 10:40», «05.10.2026» → «2026-10-05 10:40» (без времени — «2026-10-05»)."""
    s = (s or "").strip()
    if not s:
        return ""
    for fmt, out in (("%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M"), ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M"),
                     ("%d.%m.%Y", "%Y-%m-%d"), ("%Y-%m-%d", "%Y-%m-%d")):
        try:
            return datetime.strptime(s, fmt).strftime(out)
        except ValueError:
            pass
    raise ValueError(f"дата не распознана: {s} (ожидается ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ)")


def fmt(s):
    if not s:
        return ""
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M").strftime("%d.%m.%Y %H:%M")
    except ValueError:
        try:
            return datetime.strptime(s, "%Y-%m-%d").strftime("%d.%m.%Y")
        except ValueError:
            return s


def kind_of(k):
    k = (k or "").strip()
    for x in KINDS:
        if k.lower() == x.lower() or (k and x.lower().startswith(k.lower()[:6])):
            return x
    return k or "Иное"


def items(db, case_id, include_done=True):
    q = "SELECT * FROM hearing_plan WHERE case_id = ?" + ("" if include_done else " AND done = 0")
    return db.conn.execute(q + " ORDER BY done, COALESCE(hearing, ''), id", (case_id,)).fetchall()


def open_counts(db):
    """{case_id: число невыполненных пунктов}."""
    return {r[0]: r[1] for r in db.conn.execute("SELECT case_id, COUNT(*) FROM hearing_plan WHERE done = 0 GROUP BY case_id")}


def add(db, case_id, text, kind="", hearing="", due="", source=MANUAL):
    cur = db.conn.execute(
        "INSERT INTO hearing_plan(case_id, hearing, kind, text, due, done, source, created_at) VALUES (?,?,?,?,?,0,?,?)",
        (case_id, norm_dt(hearing), kind_of(kind), text.strip(), norm_dt(due), source, _now()))
    db.conn.commit()
    return cur.lastrowid


def set_plan(db, case_id, hearing, entries, replace=True, source=AI):
    """Записать план к заседанию. entries — [{kind, text, due}]. replace — удалить прежние невыполненные пункты
    этого источника по тому же заседанию (выполненные и добавленные вручную сохраняются). Возвращает id пунктов."""
    h = norm_dt(hearing)
    if replace:
        db.conn.execute("DELETE FROM hearing_plan WHERE case_id = ? AND COALESCE(hearing, '') = ? AND done = 0 AND source = ?",
                        (case_id, h, source))
    ids = []
    for e in entries or ():
        if isinstance(e, str):
            e = {"text": e}
        if not (e.get("text") or "").strip():
            continue
        ids.append(add(db, case_id, e["text"], e.get("kind", ""), h, e.get("due", ""), source))
    db.conn.commit()
    return ids


def set_done(db, item_id, done=True):
    db.conn.execute("UPDATE hearing_plan SET done = ?, done_at = ? WHERE id = ?",
                    (1 if done else 0, _now() if done else None, item_id))
    db.conn.commit()


def update(db, item_id, text=None, kind=None, due=None, hearing=None):
    sets, vals = [], []
    for col, v in (("text", text), ("kind", kind_of(kind) if kind is not None else None),
                   ("due", norm_dt(due) if due is not None else None), ("hearing", norm_dt(hearing) if hearing is not None else None)):
        if v is not None:
            sets.append(f"{col} = ?"); vals.append(v)
    if sets:
        db.conn.execute(f"UPDATE hearing_plan SET {', '.join(sets)} WHERE id = ?", (*vals, item_id))
        db.conn.commit()


def delete(db, item_id):
    db.conn.execute("DELETE FROM hearing_plan WHERE id = ?", (item_id,))
    db.conn.commit()


def as_dict(r):
    return {"item_id": r["id"], "hearing": fmt(r["hearing"]), "kind": r["kind"], "text": r["text"], "due": fmt(r["due"]),
            "done": bool(r["done"]), "source": r["source"]}


def upcoming(db, days=7, now=None):
    """Невыполненные пункты по делам с заседаниями в ближайшие days дней: [(дело, [пункты])] по дате заседания."""
    now = now or datetime.now()
    end = (now + timedelta(days=days)).strftime("%Y-%m-%d 23:59")
    start = now.strftime("%Y-%m-%d")
    out = []
    for c in db.cases():
        h = c["next_hearing"] or ""
        if not (start <= h <= end):
            continue
        rows = [r for r in items(db, c["id"], include_done=False) if not r["hearing"] or r["hearing"][:10] >= start]
        if rows:
            out.append((c, rows))
    out.sort(key=lambda x: x[0]["next_hearing"])
    return out


def text_lines(rows, esc=lambda s: s):
    lines = []
    for r in rows:
        due = f" (до {fmt(r['due'])})" if r["due"] else ""
        lines.append(f"{'✅' if r['done'] else '☐'} <i>{esc(r['kind'] or '')}</i>: {esc(r['text'])}{esc(due)}")
    return lines
