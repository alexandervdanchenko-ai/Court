"""Исполнительные листы, привязка обращений ГАС к делам, ежедневное обновление порталов."""
import json
from datetime import datetime

from courtmon import gas
from courtmon import mcp_server as M
from courtmon import writs as WR
from courtmon.db import Database


def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    db = Database(tmp_path / "court_monitor.db")
    court = db.conn.execute("SELECT id FROM courts WHERE name LIKE 'Люберецкий%' LIMIT 1").fetchone()["id"]
    a = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-100/2026 ~ М-55/2026", "client": "Сидоров",
                      "status": "Истец", "court_id": court, "monitored": 1, "url": "https://x.sudrf.ru/case/1",
                      "uid": "50RS0026-01-2026-000001-11"})
    db.update_case_fields(a, result="Иск удовлетворён частично")
    return db, a, court


def _tool(name):
    return next(t for t in M.TOOLS if t[0] == name)[3]


def _snap(db, cid, info):
    db.update_case_fields(cid, site_snapshot=json.dumps({"info": info}, ensure_ascii=False))


def test_writ_states(tmp_path, monkeypatch):
    db, a, _court = _db(tmp_path, monkeypatch)
    now = datetime(2026, 10, 2)
    assert WR.state(db, db.case(a), now)["state"] == "not_in_force"
    db.conn.execute("INSERT INTO events(case_id, event_date, name, fingerprint) VALUES (?, '01.09.2026', "
                    "'Вступило в законную силу', 'f1')", (a,)); db.conn.commit()
    st = WR.state(db, db.case(a), now)
    assert st["state"] == "need_request" and st["force"] == "01.09.2026"
    # лист на госпошлину не считается выдачей взыскателю
    _snap(db, a, {"Исполнительный лист 1": "выдан 10.09.2026; ФС № 041234567; Межрайонная ИФНС России № 17 по Московской области"})
    WR.refresh_case(db, db.case(a))
    st = WR.state(db, db.case(a), now)
    assert st["state"] == "need_request" and len(st["duty"]) == 1 and "госпошлину" in st["detail"]
    # заявление о выдаче через ГАС → запрос; через 10 дней — задержка
    db.conn.execute("INSERT INTO gas_appeals(number, reg_date, court, case_number, kind, status, case_id) VALUES "
                    "('50RS0026-1', '15.09.2026 10:00', 'Люберецкий', '2-100/2026', 'Заявление о выдаче исполнительного листа', "
                    "'Зарегистрировано', ?)", (a,)); db.conn.commit()
    assert WR.refresh_case(db, db.case(a)) == 1 and WR.refresh_case(db, db.case(a)) == 0
    st = WR.state(db, db.case(a), now)
    assert st["state"] == "delayed" and st["days"] == 17 and st["template"] == "Не выдан исполнительный лист"
    assert WR.short(st).startswith("⚠ задержка")
    # выдан лист взыскателю
    _snap(db, a, {"Исполнительный лист 1": "выдан 10.09.2026; ФС № 041234567; Межрайонная ИФНС России № 17 по Московской области",
                  "Исполнительный лист 2": "выдан 25.09.2026; ФС № 041234999; Сидоров Олег Павлович"})
    WR.refresh_case(db, db.case(a))
    st = WR.state(db, db.case(a), now)
    assert st["state"] == "issued" and "041234999" in st["detail"]
    r = _tool("writs")(db, {"case_id": a})
    assert r["state"] == "выдан" and len(r["records"]) == 3


def test_writ_manual_and_immediate(tmp_path, monkeypatch):
    db, a, _ = _db(tmp_path, monkeypatch)
    db.update_case_fields(a, result="Иск удовлетворён: восстановить на работе")
    st = WR.state(db, db.case(a))
    assert st["state"] == "need_request" and st["immediate"]
    _tool("set_writ")(db, {"case_id": a, "requested": "01.10.2026", "request_way": "Лично в суде"})
    assert WR.state(db, db.case(a), datetime(2026, 10, 2))["state"] == "requested"
    assert [c["id"] for c, _s in WR.overview(db, datetime(2026, 10, 2))] == [a]


def test_appeal_linking(tmp_path, monkeypatch):
    db, a, court = _db(tmp_path, monkeypatch)
    b = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-999/2026", "client": "Петров", "court_id": court,
                      "monitored": 1, "url": "https://x.sudrf.ru/case/2"})
    hist = json.dumps([{"time": "01.10.2026", "status": "Зарегистрировано", "comment": "Присвоен номер дела 2-999/2026"}],
                      ensure_ascii=False)
    db.conn.executemany("INSERT INTO gas_appeals(number, reg_date, court, region, case_number, kind, status, history) VALUES (?,?,?,?,?,?,?,?)",
                        [("A1", "01.09.2026", "Люберецкий городской суд", "Московская область", "М-55/2026", "Заявление", "Зарегистрировано", "[]"),
                         ("A2", "01.09.2026", "Люберецкий городской суд", "Московская область", "", "Исковое заявление", "Зарегистрировано", hist),
                         ("A3", "01.09.2026", "Люберецкий городской суд", "Московская область", "50RS0026-01-2026-000001-11", "Ходатайство", "", "[]")])
    db.conn.commit()
    assert gas.relink(db) == 3
    links = {r["number"]: r["case_id"] for r in db.conn.execute("SELECT number, case_id FROM gas_appeals")}
    assert links == {"A1": a, "A2": b, "A3": a}
    aid = db.conn.execute("SELECT id FROM gas_appeals WHERE number = 'A1'").fetchone()[0]
    gas.link_manual(db, aid, b)
    assert gas.relink(db, full=True) == 0
    assert db.conn.execute("SELECT case_id FROM gas_appeals WHERE id = ?", (aid,)).fetchone()[0] == b
    r = _tool("link_appeal")(db, {"appeal_number": "A1", "unlink": True})
    assert r["case_id"] == a and not r["manual"]
    out = _tool("list_gas_appeals")(db, {})
    assert {x["number"]: x.get("registry_case_number") for x in out["appeals"]}["A2"] == "2-999/2026"


def test_portals_daily_once(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from datetime import timedelta
    from courtmon.paths import db_path
    from courtmon.service import Service
    svc = Service(Database(db_path()))
    svc.timer.stop()
    svc._started_at -= timedelta(minutes=2)
    calls = []
    svc.tick()
    assert calls == []                                     # ГАС не настроена — браузер не открывается
    svc._started_at += timedelta(minutes=2)
    svc._portals_first_done = False
    svc.db.set_setting("esia_password", "x")
    monkeypatch.setattr(svc, "portals_daily", lambda interactive=False: calls.append(interactive) or True)
    monkeypatch.setattr(svc, "backup_now", lambda *a, **k: None)
    monkeypatch.setattr(svc, "refresh_deadlines", lambda: None)
    monkeypatch.setattr(svc, "check_update_background", lambda: None)
    svc.tick()
    assert calls == []                                     # первая минута после запуска — без входа
    svc._started_at -= timedelta(minutes=2)
    svc.tick()
    assert calls == [True]                                 # при запуске — с возможностью ввести код
    svc.db.set_setting("portals_day", datetime.now().strftime("%Y-%m-%d"))
    svc.tick()
    assert calls == [True]                                 # повторно в этот день — нет


def test_writ_forecast_refusal_and_claimant(tmp_path, monkeypatch):
    """Прогноз «Вступит в силу» не факт; отказ в иске и доверитель-ответчик не требуют листа; отметка «не требуется»."""
    db, a, _court = _db(tmp_path, monkeypatch)
    now = datetime(2026, 10, 31)
    _snap(db, a, {"Дата вступления решения в силу": "Вступит в силу 24.11.2026"})
    assert WR.force_date(db, db.case(a), now) is None
    assert WR.state(db, db.case(a), now)["state"] == "not_in_force"
    _snap(db, a, {"Дата вступления решения в силу": "24.11.2026"})
    assert WR.force_date(db, db.case(a), now) is None
    _snap(db, a, {"Дата вступления решения в силу": "27.10.2026"})
    assert WR.state(db, db.case(a), now)["state"] == "need_request"
    for res in ("Отказано в удовлетворении", "ОТКАЗАНО в удовлетворении иска (заявлении, жалобы)", "Передано по подсудности",
                "Жалоба / представление ОСТАВЛЕНО БЕЗ УДОВЛЕТВОРЕНИЯ"):
        db.update_case_fields(a, result=res)
        assert WR.state(db, db.case(a), now)["state"] == "none", res
    db.update_case_fields(a, result="Удовлетворено", status="", client="Кирьязов К.Ю.",
                          parties="Истец: Кирьязова Е.А.; Ответчик: Кирьязов К.Ю.")
    assert WR.state(db, db.case(a), now)["state"] == "none"
    db.update_case_fields(a, client="Кирьязова Е.А.")
    assert WR.state(db, db.case(a), now)["state"] == "need_request"
    WR.add(db, a, "closed", note="получен вне программы")
    st = WR.state(db, db.case(a), now)
    assert st["state"] == "closed" and "вне программы" in st["detail"]
    assert all(c["id"] != a for c, _ in WR.overview(db, now))
