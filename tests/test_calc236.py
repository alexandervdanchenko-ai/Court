"""Калькулятор ст. 236 ТК РФ, производственный календарь, учёт сумм по делам, приветствие в Telegram."""
import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from courtmon import calc236 as C


def test_production_calendar_norms():
    # годовые нормы рабочих дней (пятидневная неделя) по официальным производственным календарям
    norms = {2019: 247, 2020: 248, 2021: 247, 2022: 247, 2023: 247, 2024: 248, 2025: 247}
    for y, n in norms.items():
        assert C.workdays(date(y, 1, 1), date(y, 12, 31)) == n, y
    s = C.period_stats("01.01.2026", "31.01.2026")
    assert s["calendar"] == 31 and s["work"] == 15 and not s["no_calendar"]
    assert C.day_type("2026-01-07") == "off" and C.day_type("2026-01-12") == "work"
    assert C.period_stats("2030-01-01", "2030-12-31")["no_calendar"] == [2030]   # нет данных — предупреждение


def test_interest236_manual_examples():
    # 100 000 ₽, срок 15.01.2024, по 14.02.2024: 30 дн. × 16 % × 1/150 = 3 200 ₽
    assert C.interest236(100000, "2024-01-15", "2024-02-14")[0] == 3200.0
    # смена ставки 29.07.2024 (16 % → 18 %): 13 дн. × 16 % + 18 дн. × 18 %
    v, rows = C.interest236(100000, "2024-07-15", "2024-08-15")
    assert [r[2] for r in rows] == [13, 18] and v == round(100000 * (0.16 * 13 + 0.18 * 18) / 150, 2)
    # до 03.10.2016 — 1/300
    v, rows = C.interest236(50000, "2016-09-30", "2016-10-05")
    assert [(r[2], r[4]) for r in rows] == [(2, 300), (3, 150)]
    assert C.rate_on("2026-10-07") == 14.0 and C.rate_on("2015-06-01") == 8.25 and C.rate_on("2022-03-01") == 20.0
    assert C.interest236(1000, "2024-01-15", "2024-01-15") == (0.0, [])


def test_cbr_page_parsing_and_merge(tmp_path, monkeypatch):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    html = "".join(f"<tr><td>{d}</td><td>{v}</td></tr>" for d, v in
                   (("26.10.2026", "13,50"), ("27.10.2026", "13,50"), ("23.10.2026", "14,00")))
    assert C.parse_cbr(html) == [("2026-10-23", 14.0), ("2026-10-26", 13.5)]

    class R:
        status_code = 200
        text = html

        def raise_for_status(self):
            pass

    class S:
        def get(self, *a, **k):
            return R()
    assert C.update_rates(db, S(), today=date(2026, 10, 27)) == 1
    assert C.rate_on("2026-10-26", C.rates(db)) == 13.5 and C.rate_on("2026-10-25", C.rates(db)) == 14.0


def _db(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()["id"]
    db.conn.execute("INSERT INTO cases(category, court_id, number, client, monitored, state) "
                    "VALUES ('Гражданское', ?, '2-1/2026', 'Иванов', 1, 'В производстве')", (court,))
    db.conn.commit()
    return db, db.conn.execute("SELECT max(id) FROM cases").fetchone()[0]


def test_money_items_and_totals(tmp_path):
    db, cid = _db(tmp_path)
    today = date(2026, 2, 1)
    # средний заработок за вынужденный прогул: 5 000 ₽ в рабочий день с 12.01.2026 по сегодня (01.02.2026): 15 раб. дн.
    a = C.save(db, cid, {"status": "planned", "kind": "average", "mode": "workdays", "rate": "5000", "date_from": "2026-01-12"})
    r = C.compute(next(x for x in C.items(db, cid) if x["id"] == a), today, db)
    assert r["units"] == 15 and r["principal"] == 75000
    # растёт каждый день
    r2 = C.compute(next(x for x in C.items(db, cid) if x["id"] == a), date(2026, 2, 3), db)
    assert r2["principal"] == 85000
    # зарплата по месяцам с компенсацией по ст. 236 (срок — 15 число следующего месяца)
    b = C.save(db, cid, {"status": "planned", "kind": "salary", "mode": "monthly", "rate": "60000", "date_from": "2025-11-01",
                         "date_to": "2025-12-31", "due_day": 15, "interest236": True})
    r = C.compute(next(x for x in C.items(db, cid) if x["id"] == b), today, db)
    exp = C.interest236(60000, "2025-12-15", today)[0] + C.interest236(60000, "2026-01-15", today)[0]
    assert r["principal"] == 120000 and r["interest"] == round(exp, 2)
    # взыскано решением: сумма вручную, моральный вред
    C.save(db, cid, {"status": "awarded", "kind": "salary", "mode": "fixed", "amount": "10000", "manual_amount": "12000"})
    C.save(db, cid, {"status": "awarded", "kind": "moral", "mode": "fixed", "amount": "20 000"})
    t = C.case_totals(db, cid, today)
    assert t["awarded"]["salary"] == 12000 and t["awarded"]["moral"] == 20000
    assert t["planned"]["average"] == 75000 and t["planned"]["salary"] == 120000 and t["planned"]["comp236"] == round(exp, 2)
    allt = C.totals(db, today)
    assert allt["cases"][cid]["awarded"] == 32000
    assert C.money(1234567.4) == "1 234 567 ₽"


def test_case_tab_main_screen_and_greeting(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    db, cid = _db(tmp_path)
    C.save(db, cid, {"status": "awarded", "kind": "moral", "amount": 50000})
    C.save(db, cid, {"status": "planned", "kind": "average", "mode": "days", "rate": 1000, "date_from": "2026-01-01",
                     "date_to": "2026-01-10"})
    from courtmon.ui_money import MoneyItemDialog, MoneyPanel
    p = MoneyPanel(db, cid)
    assert p.table.rowCount() == 2 and "50 000 ₽" in p.total.text() and "10 000 ₽" in p.total.text()
    d = MoneyItemDialog(db)
    d.e["amount"].setText("1000"); d.e["interest_from"].setText("15.01.2024"); d.e["paid_on"].setText("14.02.2024")
    d.i236.setChecked(True)
    assert "32,00 ₽" in d.view.toPlainText()     # 1000 × 16 % / 150 × 30
    assert d.values()["interest_from"] == "2024-01-15"
    from courtmon.service import Service
    from courtmon.ui_main import CasesTab, COLUMNS
    svc = Service(db)
    tab = CasesTab(db, svc)
    col = [c[0] for c in COLUMNS].index("awarded")
    assert tab.table.item(0, col).text() == "50 000 ₽"
    assert "Взыскано: 50 000 ₽" in tab.money_bar.text() and "К взысканию: 10 000 ₽" in tab.money_bar.text()
    from courtmon import bot_greeting as G
    txt = G.greeting_text(db, date(2026, 10, 7))
    assert "Доброе утро" in txt and "среда" in txt
    first = txt.split("\n")[0]
    assert "Взыскано 50 000 ₽" in first and "к взысканию 10 000 ₽" in first      # суммы — в первой строке (уведомление)
    assert len(G.MOTTOS) == 60 and len(set(G.MOTTOS)) == 60
    assert len({G.motto(date(2026, 1, 1) + __import__("datetime").timedelta(days=i)) for i in range(60)}) == 60
    sent = []

    class Api:
        def send(self, chat, text, **k):
            sent.append(text)
    monkeypatch.setattr(db, "tg_recipients", lambda: [1, -100])
    G.broadcast(Api(), db)
    assert len(sent) == 2
    db.set_setting("tg_greeting", "0"); G.broadcast(Api(), db)
    assert len(sent) == 2                                    # утреннее приветствие выключено
    assert G.broadcast(Api(), db, force=True) == 2 and len(sent) == 4     # по команде из программы — отправляется
    from courtmon import hotkeys as HK
    assert "Ctrl+Shift+M" in [k for k, *_ in HK.CASES] and hasattr(tab, "send_greeting")
    svc.timer.stop(); tab.close()


def test_mcp_money_tools(tmp_path):
    from courtmon import mcp_server as M
    db, cid = _db(tmp_path)
    r = M.t_set_money(db, {"case_id": cid, "fields": {"status": "planned", "kind": "salary", "amount": 100000,
                                                       "interest236": True, "interest_from": "15.01.2024",
                                                       "paid_on": "14.02.2024"}})
    assert r["amount"] == 100000 and r["interest236"] == 3200.0
    assert M.t_case_money(db, {"case_id": cid})["totals"]["planned"]["comp236"] == 3200.0
    assert M.t_calc236(db, {"amount": "100000", "due": "2024-01-15", "until": "2024-02-14"})["interest"] == 3200.0
    assert M.t_calc236(db, {"date_from": "2024-01-01", "date_to": "2024-12-31"})["work"] == 248
