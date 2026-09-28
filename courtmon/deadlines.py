"""Процессуальные сроки обжалования.

Автоматически рассчитываются сроки, начало которых видно из сведений сайта суда:
- ГПК РФ: апелляционная жалоба — месяц со дня принятия решения в окончательной форме (ч. 2 ст. 321 ГПК РФ);
  кассационная жалоба — три месяца со дня вступления в законную силу (ч. 1 ст. 376.1 ГПК РФ); апелляционное
  определение вступает в силу со дня его принятия (ч. 5 ст. 329 ГПК РФ);
- КАС РФ: апелляционная жалоба — месяц со дня принятия решения в окончательной форме (ч. 1 ст. 298 КАС РФ);
  кассационная жалоба — шесть месяцев со дня вступления в законную силу (ч. 2 ст. 318 КАС РФ);
- УПК РФ: апелляционная жалоба — 15 суток со дня постановления приговора или вынесения иного решения
  (ч. 1 ст. 389.4 УПК РФ); кассационная жалоба — шесть месяцев со дня вступления в законную силу (ч. 4 ст. 401.3 УПК РФ);
- КоАП РФ: жалоба на постановление (решение) — 10 дней (ч. 1 ст. 30.3 КоАП РФ); срок исчисляется со дня вручения
  или получения копии, которой программа не знает, поэтому расчёт ведётся от даты вынесения — с пометкой.

По выбору пользователя нерабочие дни не учитываются (окончание срока на выходной день не переносится;
сроки ГПК РФ, исчисляемые днями, по ч. 3 ст. 107 ГПК РФ считаются в рабочих днях — здесь они считаются календарными,
т. е. с запасом). Срок, исчисляемый месяцами, истекает в соответствующее число последнего месяца, а если такого
числа нет — в последний день месяца (ст. 108 ГПК РФ, ст. 93 КАС РФ). Прочие сроки вносятся вручную.
"""
import calendar
import re
from datetime import date, datetime, timedelta

KIND_APPEAL = "appeal"
KIND_CASSATION = "cassation"

CIVIL = "Гражданское дело (ГПК РФ)"
ADMIN = "Административное дело (КАС РФ)"
CRIMINAL = "Уголовное дело (УПК РФ)"
MATERIAL = "Материал по УПК РФ"
OFFENSE = "Дело об административном правонарушении (КоАП РФ)"

# (категории, инстанция дела) -> (вид срока, название, длительность, единица, норма, от чего считается)
RULES = [
    ((CIVIL,), "Первая инстанция", KIND_APPEAL, "Апелляционная жалоба", 1, "month", "ч. 2 ст. 321 ГПК РФ", "final"),
    ((ADMIN,), "Первая инстанция", KIND_APPEAL, "Апелляционная жалоба", 1, "month", "ч. 1 ст. 298 КАС РФ", "final"),
    ((CRIMINAL, MATERIAL), "Первая инстанция", KIND_APPEAL, "Апелляционная жалоба", 15, "day", "ч. 1 ст. 389.4 УПК РФ", "decision"),
    ((OFFENSE,), "Первая инстанция", KIND_APPEAL, "Жалоба на постановление (решение)", 10, "day", "ч. 1 ст. 30.3 КоАП РФ", "decision"),
    ((CIVIL,), "Апелляция", KIND_CASSATION, "Кассационная жалоба", 3, "month", "ч. 1 ст. 376.1 ГПК РФ", "decision"),
    ((ADMIN,), "Апелляция", KIND_CASSATION, "Кассационная жалоба", 6, "month", "ч. 2 ст. 318 КАС РФ", "decision"),
    ((CRIMINAL, MATERIAL), "Апелляция", KIND_CASSATION, "Кассационная жалоба", 6, "month", "ч. 4 ст. 401.3 УПК РФ", "decision"),
]

FINAL_RE = re.compile(r"мотивированн\w* решени|решени\w* в окончательной форме", re.I)
FILED_RE = re.compile(r"^Обжалование:|^Обжаловано|поступил\w* (апелляционн|кассационн)\w* жалоб|Поступила жалоба", re.I)
KEEP_EXPIRED_DAYS = 10     # просроченные автоматические сроки старше этого не создаются (старые дела)


def parse_date(s):
    s = (s or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            pass
    return None


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def due_date(base: date, amount: int, unit: str) -> date:
    return add_months(base, amount) if unit == "month" else base + timedelta(days=amount)


def fmt(d):
    return d.strftime("%d.%m.%Y") if d else ""


def days_left(due, today=None):
    d = parse_date(due) if isinstance(due, str) else due
    return (d - (today or date.today())).days if d else None


def _final_date(db, c):
    """Дата изготовления решения в окончательной форме — по событию движения дела."""
    best = None
    for ev in db.events(c["id"]):
        if FINAL_RE.search(ev["name"] or ""):
            d = parse_date(ev["event_date"])
            if d and (best is None or d > best):
                best = d
    return best


def _filed_after(db, c, base, chain):
    """Жалоба уже подана: в цепочке есть дело следующей инстанции, поступившее после начала срока,
    либо в движении дела есть событие о поступлении жалобы (вкладка «Обжалование»)."""
    from .chains import inst_num
    for x in chain:
        if inst_num(x) > inst_num(c):
            d = parse_date(x["entry_date"])
            if d is None or d >= base:
                return True
    for ev in db.events(c["id"]):
        d = parse_date(ev["event_date"])
        if FILED_RE.search(ev["name"] or "") and d and d >= base:
            return True
    return False


def compute(db, c, chain=None, today=None):
    """Автоматические сроки дела: [{kind, title, base, due, basis, filed}]."""
    today = today or date.today()
    if (c["state"] or "") == "Архив":
        return []
    chain = chain if chain is not None else [c]
    out = []
    for cats, inst, kind, title, amount, unit, norm, start in RULES:
        if c["category"] not in cats or (c["instance"] or "Первая инстанция") != inst:
            continue
        if start == "final":
            base = _final_date(db, c)
            basis = f"{norm}; от изготовления решения в окончательной форме"
        else:
            base = parse_date(c["decision_date"]) if (c["result"] or "").strip() else None
            basis = f"{norm}; от даты " + ("рассмотрения дела" if kind == KIND_APPEAL else "вступления в законную силу")
            if c["category"] == OFFENSE:
                basis += " (по закону — со дня вручения или получения копии постановления)"
        if not base:
            continue
        due = due_date(base, amount, unit)
        if (today - due).days > KEEP_EXPIRED_DAYS:
            continue
        out.append({"kind": kind, "title": title, "base": base, "due": due, "basis": basis,
                    "filed": _filed_after(db, c, base, chain)})
    out += _cassation_from_appeal_tab(db, c, chain, today)
    return out


CASSATION_BY_CAT = {CIVIL: (3, "ч. 1 ст. 376.1 ГПК РФ"), ADMIN: (6, "ч. 2 ст. 318 КАС РФ"),
                    CRIMINAL: (6, "ч. 4 ст. 401.3 УПК РФ"), MATERIAL: (6, "ч. 4 ст. 401.3 УПК РФ")}


def _cassation_from_appeal_tab(db, c, chain, today):
    """Дело первой инстанции, по которому на вкладке «Обжалование в вышестоящий суд» указан результат апелляции,
    а самого апелляционного дела в реестре нет: срок кассационного обжалования — от даты апелляционного рассмотрения."""
    import json
    from .chains import inst_num
    if (c["instance"] or "Первая инстанция") != "Первая инстанция" or c["category"] not in CASSATION_BY_CAT:
        return []
    if any(inst_num(x) == 2 for x in chain):
        return []          # срок рассчитывается по апелляционному делу
    try:
        info = json.loads(c["site_snapshot"] or "{}").get("info", {})
    except (ValueError, TypeError):
        return []
    base = parse_date(info.get("Обжалование: Дата рассмотрения жалобы"))
    if not base or not info.get("Обжалование: Результат обжалования"):
        return []
    months, norm = CASSATION_BY_CAT[c["category"]]
    due = add_months(base, months)
    if (today - due).days > KEEP_EXPIRED_DAYS:
        return []
    filed = any(inst_num(x) >= 3 and (parse_date(x["entry_date"]) or base) >= base for x in chain)
    return [{"kind": KIND_CASSATION, "title": "Кассационная жалоба", "base": base, "due": due,
             "basis": f"{norm}; от даты апелляционного рассмотрения (вкладка «Обжалование»)", "filed": filed}]


def refresh_case(db, c, chain=None, today=None):
    """Создание и обновление автоматических сроков дела. Возвращает [(вид изменения, текст)] для журнала."""
    changes = []
    for d in compute(db, c, chain, today):
        row = db.conn.execute("SELECT * FROM deadlines WHERE case_id = ? AND kind = ?", (c["id"], d["kind"])).fetchone()
        due = d["due"].isoformat()
        if row is None:
            db.conn.execute(
                "INSERT INTO deadlines(case_id, kind, title, base_date, due_date, basis, auto, done, created_at) "
                "VALUES (?,?,?,?,?,?,1,?,?)",
                (c["id"], d["kind"], d["title"], fmt(d["base"]), due, d["basis"], 1 if d["filed"] else 0,
                 datetime.now().strftime("%Y-%m-%d %H:%M")))
            if not d["filed"]:
                changes.append(("Процессуальный срок", f"{d['title']}: срок истекает {fmt(d['due'])} ({d['basis']})"))
        elif row["auto"]:
            if row["due_date"] != due:
                db.conn.execute("UPDATE deadlines SET base_date = ?, due_date = ?, basis = ? WHERE id = ?",
                                (fmt(d["base"]), due, d["basis"], row["id"]))
                changes.append(("Процессуальный срок", f"{d['title']}: окончание срока изменилось — было "
                                                       f"{fmt(parse_date(row['due_date']))}, стало {fmt(d['due'])}"))
            if d["filed"] and not row["done"]:
                db.conn.execute("UPDATE deadlines SET done = 1, note = COALESCE(note, '') || ? WHERE id = ?",
                                ("жалоба подана (по сведениям сайта суда)", row["id"]))
    db.conn.commit()
    return changes


def refresh_all(db):
    from . import chains as CH
    allc = db.cases()
    chain_of, _ = CH.build(db, allc)
    groups = {}
    for x in allc:
        groups.setdefault(chain_of[x["id"]], []).append(x)
    for x in allc:
        refresh_case(db, x, groups[chain_of[x["id"]]])


def open_deadlines(db, within_days=None, today=None):
    """Невыполненные сроки (с просроченными), по дате окончания."""
    today = today or date.today()
    rows = db.conn.execute(
        """SELECT deadlines.*, cases.number, cases.client, cases.parties, cases.url, cases.uid, cases.opponent,
                  cases.state, courts.name AS court_name
           FROM deadlines JOIN cases ON cases.id = deadlines.case_id LEFT JOIN courts ON courts.id = cases.court_id
           WHERE deadlines.done = 0 ORDER BY deadlines.due_date""").fetchall()
    if within_days is None:
        return rows
    return [r for r in rows if days_left(r["due_date"], today) is not None and days_left(r["due_date"], today) <= within_days]


def nearest_by_case(db):
    """case_id -> ближайший невыполненный срок (строка таблицы)."""
    out = {}
    for r in open_deadlines(db):
        out.setdefault(r["case_id"], r)
    return out


def left_text(n):
    if n is None:
        return ""
    if n < 0:
        return f"просрочен на {-n} дн."
    if n == 0:
        return "истекает сегодня"
    if n == 1:
        return "истекает завтра"
    return f"осталось {n} дн."
