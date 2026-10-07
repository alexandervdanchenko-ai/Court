"""График начислений калькулятора ст. 236 ТК РФ: помесячно, дважды в месяц, перенос дня выплаты."""
import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import calc236 as C


def test_shift_back_weekend_and_holidays():
    assert C.shift_back(date(2026, 1, 25)) == date(2026, 1, 23)      # воскресенье -> пятница
    assert C.shift_back(date(2026, 1, 10)) == date(2025, 12, 30)     # новогодние каникулы
    assert C.shift_back(date(2026, 1, 15)) == date(2026, 1, 15)      # рабочий день


def test_monthly_schedule_full_months():
    rows = C.schedule(60000, date(2025, 11, 1), date(2025, 12, 31), 15)
    assert len(rows) == 2
    assert [round(r[2], 2) for r in rows] == [60000.0, 60000.0]
    assert rows[0][3] == date(2025, 12, 15)
    assert rows[1][3] == C.shift_back(date(2026, 1, 15))


def test_half_month_schedule_split_and_total():
    rows = C.schedule(60000, date(2025, 11, 1), date(2025, 11, 30), 15, advance_day=30)
    assert len(rows) == 2
    first, second = rows
    assert first[0] == date(2025, 11, 1) and first[1] == date(2025, 11, 15)
    assert second[0] == date(2025, 11, 16) and second[1] == date(2025, 11, 30)
    assert round(first[2] + second[2], 2) == 60000.0                  # по нарастающей — вся сумма месяца
    assert first[3] == C.shift_back(date(2025, 11, 30))              # 30.11.2025 — воскресенье -> 28.11
    assert first[3] == date(2025, 11, 28)
    assert second[3] == date(2025, 12, 15)


def test_partial_month_prorated_by_workdays():
    rows = C.schedule(60000, date(2025, 11, 16), date(2025, 11, 30), 15)
    wd_part = C.workdays(date(2025, 11, 16), date(2025, 11, 30))
    wd_all = C.workdays(date(2025, 11, 1), date(2025, 11, 30))
    assert len(rows) == 1
    assert round(rows[0][2], 2) == round(60000 * wd_part / wd_all, 2)


def test_half_month_interest_greater_than_monthly():
    """При выплате дважды в месяц первая часть просрочена раньше — процентов больше."""
    until = date(2026, 2, 1)
    m = C.schedule(60000, date(2025, 11, 1), date(2025, 12, 31), 15)
    h = C.schedule(60000, date(2025, 11, 1), date(2025, 12, 31), 15, advance_day=30)
    _, tm = C.accrual_interest(m, until)
    det, th = C.accrual_interest(h, until)
    assert len(det) == 4 and th > tm > 0


def test_calc_box_half_mode(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon.db import Database
    from courtmon.ui_money import Calc236Box
    db = Database(str(tmp_path / "t.db"))
    box = Calc236Box(db)
    box.mode.setCurrentIndex(2)
    box.sum.setText("60000"); box.d1.setText("01.11.2025"); box.d2.setText("31.12.2025")
    box.pay.setText("15"); box.adv.setText("30"); box.to.setText("01.02.2026")
    box.calc()
    assert box.table.rowCount() == 5                                   # 4 выплаты + «Итого»
    assert "Итого" in box.table.item(4, 0).text()
    assert box.res.text()


def test_calculators_window_separate_and_prefill(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon.db import Database
    from courtmon.ui_money import CalculatorsWindow, MoneyPanel
    db = Database(str(tmp_path / "t.db"))
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.conn.execute("INSERT INTO cases(category, court_id, number, monitored) VALUES ('Гражданское', ?, '2-1/2026', 1)",
                          (court,)).lastrowid
    db.conn.commit()
    rid = C.save(db, cid, {"kind": "salary", "title": "Задолженность по зарплате", "mode": "monthly", "rate": 60000,
                           "date_from": "2025-11-01", "date_to": "2025-12-31", "due_day": 15, "advance_day": 30,
                           "status": "planned"})
    p = MoneyPanel(db, cid)
    assert not hasattr(p, "calc236")                                   # калькуляторы — не во вкладке
    w = CalculatorsWindow(db)
    row = next(r for r in C.items(db, cid))
    w.prefill(row)
    b = w.calc236
    assert b.mode.currentData() == "half" and b.sum.text() == "60000"
    assert b.d1.text() == "01.11.2025" and b.d2.text() == "31.12.2025"
    assert w.tabs.count() == 2
    b.to.setText("01.02.2026"); b.calc()
    assert b.table.rowCount() == 5
