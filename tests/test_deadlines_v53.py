"""Сроки 0.53: крайний день по закону, частная жалоба при передаче по подсудности, автозакрытие истёкших сроков;
защита от дублей дел. Все данные искусственные."""
from datetime import date

import pytest

from courtmon import deadlines as DL
from courtmon import monitor
from courtmon.db import Database
from courtmon.sudrf import Event

CIVIL = "Гражданское дело (ГПК РФ)"
ADMIN = "Административное дело (КАС РФ)"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def ev(db, cid, name, d, result=""):
    db.add_event(cid, Event(name, d, "10:00", "", result))


def test_legal_due_moves_from_weekend_and_counts_workdays():
    # месяц от 25.09.2026 - 25.10.2026 (воскресенье) -> по закону понедельник 26.10.2026 (ч. 2 ст. 108 ГПК РФ)
    assert DL.legal_due(date(2026, 9, 25), 1, "month", CIVIL) == date(2026, 10, 26)
    # 15 дней ГПК/КАС - рабочие (ч. 3 ст. 107 ГПК РФ, ч. 2 ст. 92 КАС РФ); 04.11 - праздник
    assert DL.legal_due(date(2026, 10, 26), 15, "day", ADMIN) == date(2026, 11, 17)
    # УПК - календарные сутки, окончание на выходной переносится
    assert DL.legal_due(date(2026, 10, 16), 15, "day", "Материал по УПК РФ") == date(2026, 11, 2)


def test_transfer_by_jurisdiction_private_complaint(db):
    today = date(2026, 10, 31)
    cid = db.save_case({"category": ADMIN, "number": "02а-1/2026", "instance": "Первая инстанция", "monitored": 1})
    db.update_case_fields(cid, decision_date="26.10.2026", result="Передано по подсудности")
    ev(db, cid, "Изготовлено мотивированное решение в окончательной форме", "26.10.2026")
    DL.refresh_case(db, db.case(cid), today=today)
    rows = db.conn.execute("SELECT * FROM deadlines WHERE case_id = ?", (cid,)).fetchall()
    assert [r["kind"] for r in rows] == ["private"]                       # апелляционного срока нет
    assert rows[0]["due_date"] == "2026-11-10" and rows[0]["legal_due"] == "2026-11-17"


def test_unappealed_deadline_closed_after_entry_into_force(db):
    cid = db.save_case({"category": CIVIL, "number": "02-2/2026", "instance": "Первая инстанция", "monitored": 1})
    ev(db, cid, "Изготовлено мотивированное решение в окончательной форме", "25.09.2026")
    DL.refresh_case(db, db.case(cid), today=date(2026, 10, 20))
    row = db.conn.execute("SELECT * FROM deadlines WHERE case_id = ?", (cid,)).fetchone()
    assert row["due_date"] == "2026-10-25" and row["legal_due"] == "2026-10-26" and not row["done"]
    DL.refresh_case(db, db.case(cid), today=date(2026, 10, 27))           # срок истёк, о вступлении в силу не известно
    assert not db.conn.execute("SELECT done FROM deadlines WHERE id = ?", (row["id"],)).fetchone()[0]
    ev(db, cid, "Вступило в силу", "27.10.2026", "Решение")
    ch = DL.refresh_case(db, db.case(cid), today=date(2026, 10, 31))
    r = db.conn.execute("SELECT * FROM deadlines WHERE id = ?", (row["id"],)).fetchone()
    assert r["done"] == 1 and "не обжаловалось" in r["note"] and any("срок закрыт" in t for _k, t in ch)


def test_known_case_matches_court_name_variant(db):
    rows = db.conn.execute("SELECT * FROM courts WHERE name LIKE 'Второй кассационный суд%'").fetchall()
    assert rows
    base = rows[0]
    db.save_case({"category": CIVIL, "number": "8Г-28237/2026 [88-25853/2026]", "instance": "Кассация",
                  "court_id": base["id"], "url": "https://2kas.sudrf.ru/modules.php?name=sud_delo&case_id=1", "monitored": 1})
    db.conn.execute("INSERT INTO courts(name, region, platform, url, enabled, level) VALUES (?,?,?,?,1,?)",
                    (base["name"] + " (Город Москва)", base["region"], "sudrf", "https://2kas.sudrf.ru/x", base["level"]))
    other = db.conn.execute("SELECT * FROM courts WHERE name = ?", (base["name"] + " (Город Москва)",)).fetchone()
    known = monitor.known_keys(db)
    assert monitor.is_known(known, other, "https://2kas.sudrf.ru/modules.php?name=sud_delo&case_id=999",
                            "8Г-28237/2026 [88-25853/2026]")
    # дубль, добавленный программой автоматически, удаляется
    db.save_case({"category": CIVIL, "number": "8Г-28237/2026 [88-25853/2026]", "instance": "Кассация",
                  "court_id": other["id"], "url": "https://2kas.sudrf.ru/modules.php?name=sud_delo&case_id=999",
                  "notes": "Связано с делом 33-1/2026", "monitored": 1})
    assert monitor.remove_auto_duplicates(db) == 1
    assert len(db.cases()) == 1
