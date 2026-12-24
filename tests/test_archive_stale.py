"""Кандидаты в архив, облегчённая проверка рассмотренных дел, отметки по зависшим обращениям (данные вымышлены)."""
from datetime import date, datetime

import pytest

from courtmon import archive_rules as AR
from courtmon import stale
from courtmon.db import Database
from courtmon.sudrf import Event


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def _case(db, number, state="Рассмотрено", decision="01.08.2026", result="Отказано в удовлетворении"):
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": number, "instance": "Первая инстанция",
                        "client": "Сидоров", "status": "Истец", "monitored": 1})
    db.update_case_fields(cid, state=state, decision_date=decision, result=result)
    return cid


def test_archive_candidates_and_light_checks(db):
    today = date(2026, 10, 31)
    old = _case(db, "2-1/2026")
    db.add_event(old, Event("Вступило в силу", "10.09.2026", "", "", "Решение"))
    fresh = _case(db, "2-2/2026", decision="20.10.2026")
    active = _case(db, "2-3/2026", state="В производстве", decision="", result="")
    won = _case(db, "2-4/2026", result="Удовлетворено")              # лист не запрошен — не в архив
    db.add_event(won, Event("Вступило в силу", "10.09.2026", "", "", "Решение"))
    with_dl = _case(db, "2-5/2026")
    db.add_event(with_dl, Event("Вступило в силу", "10.09.2026", "", "", "Решение"))
    db.conn.execute("INSERT INTO deadlines(case_id, kind, title, due_date, auto, done) VALUES (?, 'x', 'Срок', '2026-11-20', 0, 0)",
                    (with_dl,)); db.conn.commit()
    got = [c["id"] for c, _w in AR.candidates(db, today)]
    assert got == [old]
    assert AR.light(db, db.case(old), today) and not AR.light(db, db.case(fresh), today)
    assert not AR.light(db, db.case(active), today) and not AR.light(db, db.case(with_dl), today)
    stamp = datetime(2026, 10, 31, 12, tzinfo=AR.MSK).astimezone().strftime("%Y-%m-%d %H:%M")
    db.update_case_fields(old, check_status="ok", last_ok=stamp, last_checked=stamp)
    ids_first = AR.scheduled_ids(db, True, today)
    ids_later = AR.scheduled_ids(db, False, today)
    assert old in ids_first and old not in ids_later and active in ids_later and with_dl in ids_later
    db.set_setting("light_checks", "0")
    assert old in AR.scheduled_ids(db, False, today)


def test_stale_marks(db):
    db.conn.execute("INSERT INTO gas_appeals(number, reg_date, court, kind, status) VALUES "
                    "('50RS0026-900-26-1', '04.08.2026 12:10', 'Люберецкий городской суд', "
                    "'Обращение гражданина: Жалоба на действия сотрудников аппарата суда', 'Зарегистрировано')")
    db.conn.commit()
    now = datetime(2026, 10, 31)
    rep = stale.report(db, now=now)
    assert rep["total"] == 1
    key = rep["items"][0]["key"]
    stale.set_mark(db, key, "answered", "ответ пришёл почтой", now=now)
    assert stale.report(db, now=now)["total"] == 0
    stale.set_mark(db, key, "repeated", now=now)
    assert stale.report(db, now=now)["total"] == 0
    assert stale.report(db, now=datetime(2026, 12, 5))["total"] == 1      # через 30 дней после повторного — снова
    stale.set_mark(db, key, None)
    assert stale.report(db, now=now)["total"] == 1
    with pytest.raises(ValueError):
        stale.set_mark(db, key, "что-то")
