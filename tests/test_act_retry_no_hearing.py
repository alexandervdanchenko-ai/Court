"""Повторные попытки скачать недоступный судебный акт и напоминание о том, что заседание долго не назначается."""
from datetime import datetime, timedelta
from types import SimpleNamespace as E

import pytest

from courtmon import bot_views, monitor
from courtmon.db import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.db")


def add(db, state="В производстве"):
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "02-1/2026", "monitored": 1,
                        "url": "https://www.mos-gorsud.ru/rs/x/services/cases/civil/details/1"})
    db.update_case_fields(cid, state=state)
    return cid


URL = "https://www.mos-gorsud.ru/rs/x/cases/docs/content/abc"


def test_act_failures_logged_once_then_rare_retries(db):
    cid = add(db)
    t0 = datetime(2026, 10, 1, 7, 30)
    notes = []
    for i in range(6):
        now = t0 + timedelta(hours=5 * i)
        if monitor._act_attempt_due(db, cid, URL, now):
            notes.append(monitor._act_fail_note(db, cid, URL, "Определение", "ошибка 404", now))
    assert len(notes) == 3                       # после трёх неудач попытки прекращаются
    assert notes[0] and notes[1] is None and notes[2] and "раз в 7 дней" in notes[2]
    assert not monitor._act_attempt_due(db, cid, URL, t0 + timedelta(days=3))
    assert monitor._act_attempt_due(db, cid, URL, t0 + timedelta(days=8))
    assert monitor._act_fail_note(db, cid, URL, "Определение", "ошибка 404", t0 + timedelta(days=8)) is None
    monitor._act_fail_clear(db, cid, URL)
    assert monitor._act_attempt_due(db, cid, URL, t0 + timedelta(days=8, hours=1))


def test_errors_not_sent_to_telegram():
    assert "Ошибка" in bot_views.SERVICE_KINDS


def test_no_hearing_note(db):
    cid = add(db)
    now = datetime(2026, 10, 29, 8, 0)
    ev = [E(date="29.05.2026", name="Заявление принято к производству"),
          E(date="22.08.2026", name="Судебное заседание")]
    note = monitor.no_hearing_note(db, db.case(cid), ev, False, now)
    assert note and "68 дн." in note and "последнего заседания 22.08.2026" in note
    db.add_change(cid, note, monitor.KIND_NO_HEARING)
    assert monitor.no_hearing_note(db, db.case(cid), ev, False, now + timedelta(days=5)) is None   # не чаще раза в 30 дней
    assert monitor.no_hearing_note(db, db.case(cid), ev, True, now) is None                         # заседание назначено
    recent = [E(date="20.10.2026", name="Судебное заседание")]
    assert monitor.no_hearing_note(db, db.case(cid), recent, False, now) is None                   # прошло меньше 30 дней
    only_accept = [E(date="01.09.2026", name="Заявление принято к производству"),
                   E(date="10.10.2026", name="Документ: Ходатайство (заявление)")]
    assert "принятия дела к производству 01.09.2026" in monitor.no_hearing_note(db, db.case(add(db)), only_accept, False, now)


def test_no_hearing_only_in_proceedings(db):
    now = datetime(2026, 10, 29)
    ev = [E(date="01.06.2026", name="Судебное заседание")]
    for st in ("Приостановлено", "Рассмотрено", "Архив"):
        assert monitor.no_hearing_note(db, db.case(add(db, st)), ev, False, now) is None
    db.set_setting("no_hearing_days", "0")
    assert monitor.no_hearing_note(db, db.case(add(db)), ev, False, now) is None


def _material(db, number="", uid="77RS0014-02-2025-006817-64"):
    cid = db.save_case({"category": "Административное дело (КАС РФ)", "number": number, "uid": uid, "monitored": 1,
                        "instance": "Первая инстанция",
                        "url": "https://www.mos-gorsud.ru/rs/lefortovskij/services/cases/claim-admin/details/5db8"})
    db.update_case_fields(cid, state="В производстве")
    return cid


def test_material_card_detection(db):
    assert monitor.material_card(db.case(_material(db)))
    assert monitor.material_card(db.case(_material(db, "Ма-0489/2025")))
    assert monitor.material_card(db.case(_material(db, "М (2) от 19.01.2026")))
    assert not monitor.material_card(db.case(_material(db, "02а-1053/2026")))


def test_accepted_material_no_false_no_hearing(db):
    now = datetime(2026, 10, 29)
    cid = _material(db)
    ev = [E(date="05.06.2025", name="Зарегистрировано"),
          E(date="10.06.2025", name="Принято к рассмотрению", result="Определение о принятии заявления к производству")]
    note = monitor.no_hearing_note(db, db.case(cid), ev, False, now)
    assert note and "Материал принят к производству 10.06.2025" in note and "дн." not in note
    # основная карточка с тем же УИД уже в реестре — напоминаний нет
    main = db.save_case({"category": "Административное дело (КАС РФ)", "number": "02а-0100/2025",
                         "uid": "77RS0014-02-2025-006817-64", "instance": "Первая инстанция", "monitored": 1})
    assert main
    assert monitor.no_hearing_note(db, db.case(_material(db)), ev, False, now) is None


def test_follow_materials_adds_main_card(db, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from courtmon import bot as B
    from courtmon.sudrf import Event
    monkeypatch.setattr(B, "db_path", lambda: db.path)
    cid = _material(db)
    db.add_event(cid, Event("Принято к рассмотрению", "10.06.2025", "", "", "Определение о принятии заявления к производству"))
    court = db.conn.execute("SELECT * FROM courts LIMIT 1").fetchone()
    db.conn.commit()
    card = SimpleNamespace(number="02а-0200/2025", uid="77RS0014-02-2025-006817-64", title="Административные дела",
                           instance="Первая инстанция")
    monkeypatch.setattr(B.monitor, "follow_material",
                        lambda s, d, c, known=None: [(court, "https://www.mos-gorsud.ru/rs/x/services/cases/kas/details/9", card)])
    res = B.follow_materials({"changes": []})
    from courtmon.db import Database
    d2 = Database(tmp_path / "test.db")
    assert d2.case(cid)["state"] == "Завершено"
    assert any(x["number"] == "02а-0200/2025" for x in d2.cases())
    assert res["changes"]
