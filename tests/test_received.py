"""Графа «Получено», «Заявлено к взысканию», поля способа расчёта, немодальные окна."""
import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import calc236 as C
from courtmon import sums


def _db(tmp_path):
    from courtmon.db import Database
    db = Database(str(tmp_path / "t.db"))
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    cid = db.conn.execute("INSERT INTO cases(category, court_id, number, monitored) VALUES ('Гражданское', ?, "
                          "'2-1/2026', 1)", (court,)).lastrowid
    db.conn.commit()
    return db, cid


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_status_label_declared():
    assert C.STATUSES["planned"] == "Заявлено к взысканию"


def test_receipts_totals_without_kinds(tmp_path):
    db, cid = _db(tmp_path)
    C.save(db, cid, {"status": "awarded", "kind": "average", "amount": 300000})
    C.save(db, cid, {"status": "awarded", "kind": "moral", "amount": 20000})
    C.save_receipt(db, cid, {"paid_date": "01.10.2026", "amount": "150 000,00", "way": "исполнительное производство (ФССП)"})
    C.save_receipt(db, cid, {"paid_date": "05.10.2026", "amount": "20 000"})
    assert C.received_total(db, cid) == 170000
    t = C.totals(db)
    assert t["received"] == 170000 and t["cases"][cid]["received"] == 170000
    g = sums.get_sums(db, db.case(cid))
    assert g["received_totals"] == {"Получено": "170 000,00", "Взыскано по решениям": "320 000,00",
                                    "Осталось получить": "150 000,00"}
    assert len(g["received"]) == 2 and g["received"][0]["date"] == "01.10.2026"


def test_set_sums_receipts_and_undo(tmp_path):
    from courtmon import assistant
    db, cid = _db(tmp_path)
    undo = []
    state, text = sums.set_sums(db, db.case(cid), [], receipts=[{"date": "02.10.2026", "amount": "50 000",
                                                                 "document": "п/п № 15"}], undo=undo)
    assert state["received_totals"]["Получено"] == "50 000,00" and "получений добавлено: 1" in text
    rid = state["received"][0]["receipt_id"]
    sums.set_sums(db, db.case(cid), [], receipts=[{"receipt_id": rid, "amount": "60 000"}])
    assert C.received_total(db, cid) == 60000
    kind, *rest = undo[0]
    assert kind == "money" and len(rest) == 4
    sums.restore(db, cid, rest[1], rest[2], rest[3])
    assert C.received_total(db, cid) == 0
    assert sums._fields({"status": "заявлено к взысканию"}, "2026-10-01", False)["status"] == "planned"


def test_delete_case_removes_receipts(tmp_path):
    db, cid = _db(tmp_path)
    C.save_receipt(db, cid, {"amount": "1000"})
    db.delete_case(cid)
    assert db.conn.execute("SELECT COUNT(*) FROM case_money_received").fetchone()[0] == 0


def test_money_dialog_fields_by_mode(tmp_path):
    _app()
    db, cid = _db(tmp_path)
    from courtmon.ui_money import MoneyItemDialog
    d = MoneyItemDialog(db)
    f = d.form
    d.mode.setCurrentIndex(d.mode.findData("workdays"))
    assert f.labelForField(d.e["rate"]).text() == "Средний дневной заработок, ₽:"
    assert f.isRowVisible(d.e["rate"]) and not f.isRowVisible(d.e["amount"]) and not f.isRowVisible(d.e["due_day"])
    d.e["rate"].setText("3500"); d.e["date_from"].setText("12.01.2026"); d.e["date_to"].setText("16.01.2026")
    assert "17 500,00 ₽" in d.result.text()                         # 3 500 × 5 рабочих дней
    assert "Средний дневной заработок" in d.view.toPlainText()
    d.mode.setCurrentIndex(d.mode.findData("monthly"))
    assert f.labelForField(d.e["rate"]).text() == "Средний месячный заработок, ₽:"
    assert f.isRowVisible(d.e["due_day"]) and f.isRowVisible(d.e["advance_day"])
    d.e["rate"].setText("60000"); d.e["date_from"].setText("01.11.2025"); d.e["date_to"].setText("15.12.2025")
    txt = d.view.toPlainText()
    assert "полный месяц" in txt and "раб. дн. месяца" in txt
    d.mode.setCurrentIndex(d.mode.findData("fixed"))
    assert f.isRowVisible(d.e["amount"]) and not f.isRowVisible(d.e["rate"])


def test_windows_non_modal_and_resizable(tmp_path):
    _app()
    from PySide6.QtCore import Qt
    db, cid = _db(tmp_path)
    from courtmon.ui_money import MoneyPanel
    from courtmon.ui_windows import open_windows
    p = MoneyPanel(db, cid)
    p.add()
    w = [x for x in open_windows() if x.windowTitle() == "Сумма по делу"][-1]
    assert not w.isModal() and w.windowModality() == Qt.NonModal
    assert w.windowFlags() & Qt.WindowMaximizeButtonHint and w.isSizeGripEnabled()
    w.showMaximized()
    w.close()


def test_panel_receipts_section(tmp_path):
    _app()
    db, cid = _db(tmp_path)
    C.save(db, cid, {"status": "awarded", "kind": "salary", "amount": 100000})
    C.save(db, cid, {"status": "planned", "kind": "moral", "amount": 50000})
    C.save_receipt(db, cid, {"paid_date": "01.10.2026", "amount": "40 000"})
    from courtmon.ui_money import MoneyPanel, ReceiptDialog
    p = MoneyPanel(db, cid)
    assert p.rec.rowCount() == 1
    txt = p.total.text()
    assert "Заявлено к взысканию: 50 000,00 ₽" in txt and "Осталось получить: 60 000,00 ₽" in txt
    assert "Получено" not in txt and "(" not in txt.split("<br>")[1]          # без разбивки по видам
    d = ReceiptDialog(None, None, "60 000,00")
    assert d.values()["amount_kop"] == 6000000 and d.values()["paid_date"] == date.today().isoformat()


def test_registry_remaining_column(tmp_path):
    _app()
    db, cid = _db(tmp_path)
    C.save(db, cid, {"status": "awarded", "kind": "salary", "amount": 100000})
    C.save_receipt(db, cid, {"paid_date": "01.10.2026", "amount": "30 000"})
    C.save_receipt(db, cid, {"paid_date": "05.10.2026", "amount": "20 000"})
    t = C.totals(db)
    assert t["cases"][cid]["remaining"] == 50000 and t["remaining"] == 50000
    from courtmon.service import Service
    from courtmon.ui_main import CasesTab, COLUMNS
    tab = CasesTab(db, Service(db))
    col = [c[0] for c in COLUMNS].index("remaining")
    assert tab.table.item(0, col).text() == "50 000 ₽"
    assert "Осталось получить: 50 000 ₽" in tab.money_bar.text()
    from courtmon.ui_money import MoneyPanel
    p = MoneyPanel(db, cid)
    assert p.rec.item(0, 2).text() == "70 000,00 ₽" and p.rec.item(1, 2).text() == "50 000,00 ₽"


def test_bot_conflict_backoff(tmp_path, monkeypatch):
    """Бот уже работает на другом компьютере: эта копия не пишет ошибку каждые 15 с, а ждёт 5 минут."""
    from courtmon import bot as B
    from courtmon.tg_api import TgError
    monkeypatch.setattr(B, "db_path", lambda: str(tmp_path / "t.db"))
    logs, waits, status = [], [], []
    monkeypatch.setattr(B, "log", logs.append)
    b = B.Bot.__new__(B.Bot)
    import threading
    b.stop_flag = threading.Event()
    b.thread = None
    b._init_admission()
    b.on_status = status.append
    b.status_text = lambda: "ok"

    class Api:
        n = 0

        def updates(self, offset, timeout=25):
            Api.n += 1
            if Api.n > 4:
                b.stop_flag.set()
            raise TgError("Конфликт: этот бот уже получает сообщения в другом месте")
    b.api = Api()
    orig = b.stop_flag.wait
    b.stop_flag.wait = lambda s: (waits.append(s), orig(0))[1]
    b._loop()
    assert waits[:3] == [15, 300, 300] and len(logs) == 1 and any("другом компьютере" in s for s in status)
