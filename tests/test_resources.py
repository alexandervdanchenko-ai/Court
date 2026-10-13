"""Нагрузка на компьютер: замер, «данные не менялись — работа не нужна», экономный режим."""
import sqlite3
import time

from courtmon import resources as R


def test_need_and_remark(tmp_path):
    db = tmp_path / "court_monitor.db"
    con = sqlite3.connect(db); con.execute("PRAGMA journal_mode = WAL"); con.execute("CREATE TABLE t(x)"); con.commit()
    R._marks.clear()
    assert R.need("k", 600, db)                     # первый раз — нужно
    assert not R.need("k", 600, db)                 # база не менялась — не нужно
    before = R.db_stamp(db)
    time.sleep(0.01)
    con.execute("INSERT INTO t VALUES (1)"); con.commit()            # служебная запись (отметка синхронизации)
    R.remark_if_unchanged(("k",), before, db)
    assert not R.need("k", 600, db)                 # служебная запись не считается изменением
    time.sleep(0.01)
    con.execute("INSERT INTO t VALUES (2)"); con.commit()            # настоящее изменение данных
    assert R.need("k", 600, db)
    assert R.need("k2", 0, db) and R.need("k2", 0, db)              # max_age истёк — нужно


def test_timed_and_summary(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    with R.timed("Проба", slow=0):
        time.sleep(0.01)
    s = R.op_summary()
    assert s["Проба"][0] >= 1 and s["Проба"][1] > 0
    assert "Проба" in R.log_path().read_text(encoding="utf-8")


def test_snapshot_describe():
    snap = R.snapshot(interval=0.1)
    assert snap["Программа"][0] >= 1 and snap["Программа"][1] > 0
    txt = R.describe(snap)
    assert "Программа: память" in txt and "Окно браузера программы: не запущено" in txt


def test_economy_default(tmp_path):
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    assert R.economy(db)
    db.set_setting("economy_mode", "0")
    assert not R.economy(db)


def test_browser_closed_only_if_ours(tmp_path, monkeypatch):
    from courtmon.db import Database
    from courtmon.service import Service
    from courtmon import gas
    db = Database(tmp_path / "t.db")
    svc = Service(db)
    closed = []

    class Ch:
        def shutdown(self):
            closed.append(1)
    monkeypatch.setattr(gas, "chrome", lambda *_a: Ch())
    import threading
    monkeypatch.setattr(threading, "Thread", lambda target, **k: type("T", (), {"start": lambda self: target()})())
    svc._browser_ours, svc._portal_problem = False, False
    svc._close_browser_if_ours()
    assert closed == []                              # окно открыл пользователь — не закрывается
    svc._browser_ours, svc._portal_problem = True, True
    svc._close_browser_if_ours()
    assert closed == []                              # нужен вход — окно остаётся
    svc._browser_ours, svc._portal_problem = True, False
    svc._close_browser_if_ours()
    assert closed == [1]
