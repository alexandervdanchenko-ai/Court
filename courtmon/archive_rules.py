"""Рассмотренные дела: кандидаты в архив и облегчённая проверка.

Дело становится кандидатом в архив, когда по нему не осталось работы: оно рассмотрено (завершено), акт вступил в
законную силу не менее ARCHIVE_AFTER_DAYS дней назад, заседаний не назначено, открытых процессуальных сроков нет,
вопрос с исполнительным листом закрыт (лист выдан, направлен, не требуется) и в цепочке нет дела вышестоящей инстанции
в производстве. В архив дело переводит пользователь (программа только предлагает).

Облегчённая проверка: такие дела и рассмотренные дела, акт по которым вступил в силу больше LIGHT_AFTER_DAYS дней
назад, проверяются на сайте суда раз в сутки (при первой плановой проверке дня), а не при каждой плановой проверке, —
это снижает нагрузку на сайты судов и число сбоев. Если по делу назначено заседание или есть открытый срок, оно
проверяется как обычно.
"""
from datetime import date, datetime

ARCHIVE_AFTER_DAYS = 30
LIGHT_AFTER_DAYS = 30
DONE_STATES = ("Рассмотрено", "Завершено")
WRIT_OPEN = ("need_request", "requested", "delayed")


def _open_deadline_cases(db):
    return {r[0] for r in db.conn.execute("SELECT DISTINCT case_id FROM deadlines WHERE done = 0")}


def _force(db, c, today):
    from . import writs as WR
    f = WR.force_date(db, c, datetime.combine(today, datetime.max.time()))
    return f.date() if f else None


def _decided(c):
    from .deadlines import parse_date
    return parse_date(c["decision_date"])


def _age(db, c, today):
    """Дней с вступления в силу (а если дата неизвестна — с даты рассмотрения)."""
    d = _force(db, c, today) or _decided(c)
    return (today - d).days if d else None


def _higher_active(db, c, chain_of, groups):
    from .chains import inst_num
    mine = inst_num(c)
    return any(inst_num(x) > mine and (x["state"] or "") not in DONE_STATES + ("Архив",)
               for x in groups.get(chain_of.get(c["id"]), []))


def candidates(db, today=None):
    """Дела — кандидаты в архив: [(дело, пояснение)], самые давние сначала."""
    from . import chains as CH
    from . import writs as WR
    today = today or date.today()
    allc = db.cases()
    chain_of, _ = CH.build(db, allc)
    groups = {}
    for x in allc:
        groups.setdefault(chain_of[x["id"]], []).append(x)
    open_dl = _open_deadline_cases(db)
    now = datetime.combine(today, datetime.max.time())
    out = []
    for c in allc:
        if (c["state"] or "") not in DONE_STATES or c["next_hearing"] or c["id"] in open_dl:
            continue
        age = _age(db, c, today)
        if age is None or age < ARCHIVE_AFTER_DAYS:
            continue
        if WR.state(db, c, now)["state"] in WRIT_OPEN:
            continue
        if _higher_active(db, c, chain_of, groups):
            continue
        out.append((c, f"рассмотрено, {age} дн. после вступления в силу (рассмотрения); заседаний и открытых сроков нет"))
    out.sort(key=lambda x: -(_age(db, x[0], today) or 0))
    return out


def light(db, c, today=None, open_dl=None):
    """Дело можно проверять раз в сутки (см. описание модуля)."""
    today = today or date.today()
    if (c["state"] or "") not in DONE_STATES or c["next_hearing"]:
        return False
    open_dl = _open_deadline_cases(db) if open_dl is None else open_dl
    if c["id"] in open_dl:
        return False
    age = _age(db, c, today)
    return age is not None and age >= LIGHT_AFTER_DAYS


def scheduled_ids(db, first_of_day, today=None):
    """Дела для плановой проверки: при первой проверке дня — все на мониторинге, при остальных — без облегчённых."""
    ids = [c for c in db.cases() if c["monitored"]]
    if first_of_day or (db.get_setting("light_checks", "1") or "1") != "1":
        return [c["id"] for c in ids]
    open_dl = _open_deadline_cases(db)
    return [c["id"] for c in ids if not light(db, c, today, open_dl)]
