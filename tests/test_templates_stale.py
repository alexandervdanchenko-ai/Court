"""Шаблоны документов ИИ-помощника, зависшие обращения, вид дела по номеру, привязка записей кабинета mos-gorsud.ru."""
import json
from datetime import datetime

from courtmon import ai_tasks as T
from courtmon import kartoteki as K
from courtmon import moslk, stale
from courtmon.db import Database


def test_templates_cover_situations(tmp_path):
    names = list(T.TASKS)
    grouped = [n for _g, ns in T.GROUPS for n in ns]
    assert sorted(grouped) == sorted(names)                      # каждый шаблон — ровно в одной группе
    for need in ("исполнительный лист", "копия решения", "заседание", "апелляционную", "возвращено из вышестоящей",
                 "ознакомление", "протокол", "мотивированное решение", "не принят", "электронном виде", "сайте суда",
                 "Повторное обращение", "компенсаци"):
        assert any(need.lower() in n.lower() for n in names), need
    assert all(len(t) > 150 for n, t in T.TASKS.items() if n != "Свободная задача")
    assert "59-ФЗ" in T.SYSTEM and "ст. 6.1" in T.SYSTEM
    db = Database(tmp_path / "t.db")
    T.save_custom(db, "Моё обращение", "текст")
    T.save_custom(db, "Не выдан исполнительный лист", "мой вариант")
    assert T.all_tasks(db)["Моё обращение"] == "текст" and T.all_tasks(db)["Не выдан исполнительный лист"] == "мой вариант"
    assert T.find("лист", db)[0] is None                         # неоднозначно
    assert T.find("не направлен для исполнения", db)[0] == "Исполнительный лист не направлен для исполнения"
    T.delete_custom(db, "Моё обращение")
    assert "Моё обращение" not in T.all_tasks(db)


def test_kind_hint_and_fix_category():
    assert K.kind_hint("https://www.mos-gorsud.ru/rs/dorogomilovskij/services/cases/kas/details/x", "02а-0722/2025") == "admin"
    assert K.kind_hint("https://www.mos-gorsud.ru/mgs/services/cases/appeal-admin/details/x", "") == "admin"
    assert K.kind_hint("", "33а-4755/2026") == "admin"
    assert K.kind_hint("", "3/12-14/2026") == "material"
    assert K.kind_hint("", "7У-6165/2026") == "criminal"
    assert K.kind_hint("https://www.mos-gorsud.ru/rs/x/services/cases/claim-civil/details/y", "02-3105/2026") is None
    assert K.kind_hint("", "13-1111/2026") is None
    c = {"category": "Гражданское дело (ГПК РФ)", "url": "", "number": "02а-0097/2026"}
    assert K.fix_category(c) == "Административное дело (КАС РФ)"
    assert K.fix_category(dict(c, category="Административное дело (КАС РФ)")) is None


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Останкинский%' LIMIT 1").fetchone()["id"]
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-104/2026", "court_id": court, "monitored": 0})
    return db, cid


def test_moslk_link_by_status_number(tmp_path):
    db, cid = _db(tmp_path)
    db.update_case_fields(cid, client="Иванов Иван Иванович")
    it = {"id": "x1", "number": "23640/2025", "filed": "29.10.2025 00:11:14", "court": "Останкинский районный суд",
          "party": "Иванов Иван Иванович", "case_number": "02-4869/2025",
          "status": "Приобщён к судебному делу № 02-0104/2026 (29.10.2025)"}
    moslk.sync(db, "doc", [it])
    # Два разных номера в полях одной записи — недостаточно для автоматической
    # привязки, даже если суд и полное ФИО совпадают.
    row = db.conn.execute("SELECT id,case_id,case_manual FROM mos_lk WHERE ext_id='x1'").fetchone()
    assert row["case_id"] is None and not row["case_manual"]
    moslk.link_manual(db, row["id"], cid)
    moslk.sync(db, "doc", [it])
    manual = db.conn.execute("SELECT case_id,case_manual FROM mos_lk WHERE ext_id='x1'").fetchone()
    assert tuple(manual) == (cid, 1)

    # Однозначный официальный статус допустим, когда другого номера нет,
    # а точные суд и полное имя совпадают. Одна фамилия не подтверждает лицо.
    short = dict(it, id="x2", case_number="", party="Иванов")
    exact = dict(it, id="x3", case_number="")
    matching = dict(it, id="x4", case_number="02-0104/2026")
    moslk.sync(db, "doc", [short, exact, matching])
    got = {r["ext_id"]: (r["case_id"],r["case_manual"]) for r in db.conn.execute(
        "SELECT ext_id,case_id,case_manual FROM mos_lk")}
    assert got == {"x1": (cid, 1), "x2": (None, 0), "x3": (cid, 0), "x4": (cid, 0)}
    db.conn.close()


def test_stale_report(tmp_path):
    db, cid = _db(tmp_path)
    hist = json.dumps([{"time": "01.07.2026 10:00", "status": "Отправлено в суд"},
                       {"time": "02.07.2026 10:00", "status": "Передано на рассмотрение судье"}])
    rows = [("A1", "01.07.2026 10:00", "Останкинский районный суд г. Москвы", "2-104/2026",
             "Заявление о выдаче исполнительного листа", "Передано на рассмотрение судье", hist, cid),
            ("A2", "01.09.2026 10:00", "Останкинский районный суд г. Москвы", "", "Обращение гражданина: Жалоба",
             "Зарегистрировано", "[]", None),
            ("A3", "28.09.2026 10:00", "Останкинский районный суд г. Москвы", "2-104/2026", "Иное заявление",
             "Отправлено в суд", "[]", cid),
            ("A4", "01.06.2026 10:00", "Останкинский районный суд г. Москвы", "", "Обращение гражданина: Жалоба",
             "Направлен ответ", "[]", None)]
    for r in rows:
        db.conn.execute("INSERT INTO gas_appeals(number, reg_date, court, case_number, kind, status, history, case_id) "
                        "VALUES (?,?,?,?,?,?,?,?)", r)
    db.conn.commit()
    rep = stale.report(db, now=datetime(2026, 10, 2))
    got = {x["number"]: x["template"] for x in rep["items"]}
    assert got == {"A1": "Не выдан исполнительный лист", "A2": stale.TPL_REPEAT, "A3": stale.TPL_REG}
    # по делу после подачи есть событие о выдаче исполнительного листа — обращение не считается зависшим
    db.conn.execute("INSERT INTO events(case_id, event_date, name, fingerprint) VALUES (?, '15.07.2026', "
                    "'Выдан исполнительный лист', 'e1')", (cid,))
    db.conn.commit()
    assert "A1" not in {x["number"] for x in stale.report(db, now=datetime(2026, 10, 2))["items"]}
    for name in got.values():
        assert name in T.TASKS
