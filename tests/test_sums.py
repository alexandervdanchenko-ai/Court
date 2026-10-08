"""get_sums / set_sums: вкладка «Суммы» карточки дела для ИИ-помощника (задание от 07.10.2026)."""
import os
import sqlite3
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import calc236 as C
from courtmon import mcp_server as M
from courtmon import sums

EXAMPLE = dict(calc_date="07.10.2026", source="Claude: расчёт по иску от 23.06.2026, ПП РФ № 540", note="до НДФЛ", rows=[
    {"kind": "Вынужденный прогул", "title": "Средний заработок за время вынужденного прогула", "amount": "638 602,35",
     "period_from": "27.05.2026", "period_to": "07.10.2026",
     "basis": "ст. 394 ТК РФ, п. 9 Положения, утв. ПП РФ от 24.04.2025 № 540", "formula": "6 722,13 × 95 раб. дн.",
     "daily_increment": "6 722,13", "increment_unit": "рабочий день"},
    {"kind": "Задолженность по зарплате", "title": "Недоплата заработной платы за апрель 2026 г.", "amount": "19 853,28",
     "period_from": "06.04.2026", "period_to": "30.04.2026", "formula": "137 931 ÷ 22 × 19 − 99 268,95"},
    {"kind": "Задолженность по зарплате", "title": "Недоплата заработной платы за май 2026 г.", "amount": "19 358,31",
     "period_from": "01.05.2026", "period_to": "26.05.2026", "formula": "137 931 ÷ 19 × 16 − 96 794,11"},
    {"kind": "Компенсация за отпуск", "title": "Недоплата компенсации за неиспользованный отпуск", "amount": "3 437,40",
     "formula": "4 801,13 × 4,67 дн. − 18 983,88", "basis": "ст. 127 ТК РФ, п. 10 Положения № 540"},
    {"kind": "Проценты ст. 236 ТК РФ", "title": "Проценты по ст. 236 ТК РФ по 07.10.2026", "amount": "5 763,31",
     "basis": "ст. 236 ТК РФ", "note": "ставки 14,50% до 21.06; 14,25% с 22.06; 14,00% с 27.07.2026",
     "daily_increment": "39,81", "increment_unit": "календарный день"},
    {"kind": "Моральный вред", "title": "Компенсация морального вреда", "amount": "100 000,00", "basis": "ст. 237 ТК РФ"},
])


def _db(tmp_path, monkeypatch=None):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, client, monitored) "
                    "VALUES ('Гражданское', ?, '02-2212/2026', 'Саликов А.О.', 1)", (court,))
    db.conn.commit()
    M._SESSION.clear()
    return db, db.conn.execute("SELECT max(id) FROM cases").fetchone()[0]


def test_example_case_totals_exact(tmp_path, monkeypatch):
    db, cid = _db(tmp_path)
    monkeypatch.setattr(sums, "date", type("D", (), {"today": staticmethod(lambda: date(2026, 10, 7))}))
    r = M.t_set_sums(db, dict(EXAMPLE, case_id=cid))
    assert r["totals"]["Итого имущественные требования"] == "687 014,65"
    assert r["totals"]["Всего"] == "787 014,65"
    assert r["totals"]["По видам"]["Задолженность по зарплате"] == "39 211,59"
    assert r["calc_date"] == "07.10.2026" and r["source"].startswith("Claude")
    assert len(r["rows"]) == 6 and all(x["source"] == "ИИ" for x in r["rows"])
    first = r["rows"][0]
    assert first["amount"] == "638 602,35" and first["daily_increment"] == "6 722,13" and first["increment_unit"] == "рабочий день"
    assert first["kind"].startswith("Вынужденный прогул") and first["formula"] == "6 722,13 × 95 раб. дн."
    # журнал изменений по делу
    assert any("вкладка «Суммы»" in x["description"] for x in db.changes_since("2000-01-01"))
    # краткая сводка в get_case
    assert M.t_get_case(db, {"case_id": cid})["sums_summary"]["calc_date"] == "07.10.2026"


def test_growth_after_calc_date(tmp_path):
    db, cid = _db(tmp_path)
    case = db.case(cid)
    sums.set_sums(db, case, EXAMPLE["rows"], calc_date=EXAMPLE["calc_date"], today=date(2026, 10, 7))
    # 08.10 (чт) и 09.10 (пт): +2 рабочих дня × 6 722,13; проценты +2 календарных дня × 39,81
    g = sums.get_sums(db, case, today=date(2026, 10, 9))
    assert g["rows"][0]["amount_today"] == "652 046,61" and g["rows"][4]["amount_today"] == "5 842,93"
    assert g["totals"]["Итого имущественные требования"] == C.rub_kop(68701465 + 2 * 672213 + 2 * 3981)
    assert g["totals_on_calc_date"]["Всего"] == "787 014,65"


def test_add_update_delete_replace_keeps_user_rows(tmp_path):
    db, cid = _db(tmp_path)
    case = db.case(cid)
    user_row = C.save(db, cid, {"status": "planned", "kind": "costs", "title": "Расходы на представителя", "amount": "50000"})
    st, _t = sums.set_sums(db, case, EXAMPLE["rows"][:2], calc_date="07.10.2026")
    ai_ids = [x["row_id"] for x in st["rows"] if x["source"] == "ИИ"]
    assert len(ai_ids) == 2
    # изменение и удаление по row_id
    st, _t = sums.set_sums(db, case, [{"row_id": ai_ids[1], "amount": "20 000,00"}, {"row_id": ai_ids[0], "delete": True}])
    assert [x["amount"] for x in st["rows"] if x["source"] == "ИИ"] == ["20 000,00"]
    # replace — заменяет только строки ИИ
    st, _t = sums.set_sums(db, case, EXAMPLE["rows"][5:], replace=True)
    kinds = sorted((x["source"], x["kind"]) for x in st["rows"])
    assert kinds == [("ИИ", "Моральный вред"), ("пользователь", "Судебные расходы")]
    assert any(x["row_id"] == user_row for x in st["rows"])
    # строка не в итоге
    rid = next(x["row_id"] for x in st["rows"] if x["source"] == "ИИ")
    st, _t = sums.set_sums(db, case, [{"row_id": rid, "included_in_total": False}])
    assert st["totals"]["Всего"] == "50 000,00" and st["totals"]["Итого имущественные требования"] == "50 000,00"


def test_validation_does_not_change_anything(tmp_path):
    db, cid = _db(tmp_path)
    case = db.case(cid)
    import pytest
    with pytest.raises(ValueError):
        sums.set_sums(db, case, [EXAMPLE["rows"][0], {"kind": "Неизвестный вид", "amount": "1"}])
    with pytest.raises(ValueError):
        sums.set_sums(db, case, [{"kind": "Иное", "amount": "1", "sums": 5}])
    with pytest.raises(ValueError):
        sums.set_sums(db, case, [{"row_id": 99999, "amount": "1"}])
    assert sums.get_sums(db, case)["rows"] == []


def test_undo_changes_restores_previous_state(tmp_path):
    db, cid = _db(tmp_path)
    C.save(db, cid, {"status": "awarded", "kind": "moral", "amount": "10000"})
    M.t_set_sums(db, dict(EXAMPLE, case_id=cid, replace=True))
    assert len(M.t_get_sums(db, {"case_id": cid})["rows"]) == 7
    assert M.t_undo_changes(db, {})["reverted"] == 1
    g = M.t_get_sums(db, {"case_id": cid})
    assert len(g["rows"]) == 1 and g["rows"][0]["amount"] == "10 000,00" and "calc_date" not in g


def test_migration_keeps_data_and_makes_backup(tmp_path):
    """База 0.44 (вкладка «Суммы» без новых полей): данные сохраняются, перед изменением — резервная копия."""
    from courtmon.db import Database
    db = Database(tmp_path / "old.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, monitored) VALUES ('Гражданское', ?, '2-1/2026', 1)", (court,))
    db.conn.execute("DROP TABLE case_money")
    db.conn.execute("""CREATE TABLE case_money (id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'planned',
        kind TEXT NOT NULL DEFAULT 'salary', title TEXT, mode TEXT NOT NULL DEFAULT 'fixed', amount REAL, rate REAL, units REAL,
        date_from TEXT, date_to TEXT, due_day INTEGER, interest236 INTEGER NOT NULL DEFAULT 0, interest_from TEXT, paid_on TEXT,
        manual_amount REAL, manual_interest REAL, decision_date TEXT, note TEXT, created_at TEXT, updated_at TEXT)""")
    db.conn.execute("INSERT INTO case_money(case_id, status, kind, title, amount) VALUES (1, 'awarded', 'moral', 'МВ', 12345.67)")
    db.conn.commit(); db.conn.close()
    db2 = Database(tmp_path / "old.db")
    r = db2.conn.execute("SELECT * FROM case_money").fetchone()
    assert r["amount_kop"] == 1234567 and r["source"] == "пользователь" and r["included"] == 1
    baks = list(tmp_path.glob("old.db.до-обновления-сумм-*.bak"))
    assert len(baks) == 1
    old = sqlite3.connect(baks[0])
    assert old.execute("SELECT amount FROM case_money").fetchone()[0] == 12345.67


def test_tab_shows_ai_rows(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db, cid = _db(tmp_path)
    from courtmon.ui_money import MoneyPanel
    p = MoneyPanel(db, cid)
    assert p.table.rowCount() == 0
    sums.set_sums(db, db.case(cid), EXAMPLE["rows"], calc_date="07.10.2026", source=EXAMPLE["source"])
    p.show()                                         # при открытии вкладки — перечитывается
    assert p.table.rowCount() == 6 and p.table.item(0, 7).text() == "ИИ"
    total_today = sums.get_sums(db, db.case(cid))["totals"]["Всего"]      # на сегодня (растёт с даты расчёта)
    assert "Расчёт на 07.10.2026" in p.meta.text() and f"всего: <b>{total_today} ₽</b>" in p.total.text()
    assert sums.get_sums(db, db.case(cid), "07.10.2026")["totals"]["Всего"] == "787 014,65"
