"""OPT-W5A-03: пересоздание триггеров синхронизации одной транзакцией; запись проверки дела при занятой базе."""
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from courtmon import monitor, sync
from courtmon.db import Database


def _triggers(conn):
    return {n: sql for n, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                                               "AND name LIKE 'sync\\_%' ESCAPE '\\'")}


def _sig(conn):
    return conn.execute("SELECT v FROM sync_flags WHERE k = 'sig'").fetchone()[0]


def test_trigger_rebuild_is_atomic_on_failure(tmp_path):
    db = Database(tmp_path / "t.db")
    before, sig0 = _triggers(db.conn), _sig(db.conn)
    assert before
    db.conn.execute("UPDATE sync_flags SET v = 'старая' WHERE k = 'sig'")
    db.conn.commit()
    real, n = db.conn.execute, [0]

    def failing(sql, *a):
        if sql.startswith("CREATE TRIGGER"):
            n[0] += 1
            if n[0] == 3:
                raise sqlite3.OperationalError("сбой на середине")
        return real(sql, *a)
    db.conn.execute = failing
    with pytest.raises(sqlite3.OperationalError):
        sync.install(db.conn)
    db.conn.execute = real
    assert _triggers(db.conn) == before                # DROP откатан вместе с частью CREATE
    assert _sig(db.conn) == "старая"
    sync.install(db.conn)
    assert _triggers(db.conn) == before and _sig(db.conn) == sig0


def test_trigger_rebuild_waits_for_other_writer(tmp_path):
    """Другой процесс (иная версия) переписывает триггеры, пока этот их пересоздаёт: вклиниться нельзя,
    итог - полный состав триггеров этого процесса и его подпись."""
    path = tmp_path / "t.db"
    db = Database(path)
    full, sig0 = _triggers(db.conn), _sig(db.conn)
    other = sqlite3.connect(path, timeout=30)
    other.execute("BEGIN IMMEDIATE")
    other.execute("DROP TRIGGER sync_cases_upd")               # «старая версия»: другой состав
    other.execute("CREATE TRIGGER sync_cases_upd AFTER UPDATE ON cases BEGIN SELECT 1; END")
    other.execute("UPDATE sync_flags SET v = 'старая' WHERE k = 'sig'")
    done, res = threading.Event(), {}

    def run():
        b = sqlite3.connect(path, timeout=30)
        sync.install(b)
        res.update(trig=_triggers(b), sig=_sig(b))
        b.close()
        done.set()
    t = threading.Thread(target=run)
    t.start()
    assert not done.wait(0.5)                                  # ждёт блокировку записи
    other.commit()
    assert done.wait(10)
    t.join()
    assert res == {"trig": full, "sig": sig0}
    other.close()


# ---------------------------------------------------------------- проверка дела при занятой базе
@pytest.fixture()
def mdb(tmp_path, monkeypatch):
    from courtmon import paths
    monkeypatch.setattr(paths, "documents_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    return Database(tmp_path / "t.db")


def _card_and_case(db):
    sys.path.insert(0, str(Path(__file__).parent))
    import test_w5d_monitor as W
    cid = W._case(db)
    return cid, W._card_with_acts(1)


def test_apply_card_waits_and_retries_once_when_locked(mdb, monkeypatch):
    cid, card = _card_and_case(mdb)
    notes = []
    monkeypatch.setattr(monitor, "_lock_note", notes.append)
    monkeypatch.setattr(monitor, "LOCK_RETRY_PAUSE", 0.3)
    mdb.conn.execute("PRAGMA busy_timeout = 200")
    other = sqlite3.connect(mdb.path, timeout=30, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")                           # чужая длинная запись
    other.execute("UPDATE settings SET value = value WHERE key = 'x'")
    threading.Timer(0.35, other.commit).start()                # освобождается во время паузы перед повтором
    out = monitor.apply_card(mdb, mdb.case(cid), card, None)
    assert len(notes) == 1 and "повтор" in notes[0]
    assert out and mdb.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (cid,)).fetchone()[0] > 0
    assert not mdb.conn.in_transaction
    other.close()
    # повторная проверка той же карточки - изменений нет (повтор не задвоил записи)
    assert not [x for x in monitor.apply_card(mdb, mdb.case(cid), card, None) if not x.startswith("Ошибка")]


def test_apply_card_gives_up_after_second_lock(mdb, monkeypatch):
    cid, card = _card_and_case(mdb)
    notes = []
    monkeypatch.setattr(monitor, "_lock_note", notes.append)
    monkeypatch.setattr(monitor, "LOCK_RETRY_PAUSE", 0.05)
    mdb.conn.execute("PRAGMA busy_timeout = 100")
    other = sqlite3.connect(mdb.path, timeout=30)
    other.execute("BEGIN IMMEDIATE")
    other.execute("UPDATE settings SET value = value WHERE key = 'x'")
    try:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            monitor.apply_card(mdb, mdb.case(cid), card, None)
        assert len(notes) == 1
        assert not mdb.conn.in_transaction
    finally:
        other.rollback(); other.close()


def test_apply_card_takes_write_lock_first(mdb, monkeypatch):
    """Блокировка записи берётся до чтения сведений дела (BEGIN IMMEDIATE)."""
    cid, card = _card_and_case(mdb)
    seen = []
    real = monitor._apply_card

    def spy(db, *a):
        seen.append(db.conn.in_transaction)
        other = sqlite3.connect(mdb.path, timeout=0.05)
        try:
            other.execute("BEGIN IMMEDIATE")
            seen.append("чужая запись прошла")
        except sqlite3.OperationalError:
            seen.append("занято")
        finally:
            other.close()
        return real(db, *a)
    monkeypatch.setattr(monitor, "_apply_card", spy)
    monitor.apply_card(mdb, mdb.case(cid), card, None)
    assert seen == [True, "занято"]


def _journal(db, cid):
    return db.conn.execute("SELECT COUNT(*) FROM changes WHERE case_id = ?", (cid,)).fetchone()[0]


def test_lock_in_record_check_keeps_changes_for_broadcast(mdb, monkeypatch):
    """Рецензия С1: блокировка в record_check (после записи журнала) - изменения остаются в итоге проверки."""
    cid, card = _card_and_case(mdb)
    monkeypatch.setattr(monitor, "_lock_note", lambda t: None)
    monkeypatch.setattr(monitor, "LOCK_RETRY_PAUSE", 0.01)
    orig, calls = monitor.record_check, []

    def rc(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return orig(*a, **k)
    monkeypatch.setattr(monitor, "record_check", rc)
    out = monitor.apply_card(mdb, mdb.case(cid), card, None)
    n = _journal(mdb, cid)
    assert n > 0 and len([x for x in out if not x.startswith("Ошибка")]) >= n   # всё записанное - в рассылку
    assert len(out) == len(set(out))                                           # без дублей


def test_second_lock_passes_saved_changes_to_caller(mdb, monkeypatch):
    """Рецензия Р1: вторая блокировка подряд - записанное в журнал уходит вызывающему для рассылки."""
    cid, card = _card_and_case(mdb)
    monkeypatch.setattr(monitor, "_lock_note", lambda t: None)
    monkeypatch.setattr(monitor, "LOCK_RETRY_PAUSE", 0.01)

    def rc(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(monitor, "record_check", rc)
    with pytest.raises(sqlite3.OperationalError) as ei:
        monitor.apply_card(mdb, mdb.case(cid), card, None)
    saved = ei.value.saved_changes
    assert saved and len(saved) == _journal(mdb, cid) and len(saved) == len(set(saved))


def test_check_group_broadcasts_saved_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from courtmon import bot as botmod
    from courtmon.paths import db_path
    db = Database(db_path())
    court = db.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
    cid = db.save_case({"category": "Гражданское", "court_id": court, "number": "2-1/2026",
                        "url": "https://a.sudrf.ru/x?case_id=1", "monitored": 1})

    def boom(session, db, c):
        ex = sqlite3.OperationalError("database is locked")
        ex.saved_changes = ["Новое событие: заседание"]
        raise ex
    monkeypatch.setattr(monitor, "check_case", boom)
    res = botmod._check_group([cid])
    assert [x[2] for x in res["changes"]][0] == "Новое событие: заседание" and res["errors"]


def test_error_inside_sync_events_rolls_back(mdb, monkeypatch):
    """Рецензия Р2: сбой внутри записи событий до её фиксации - откат; следующая проверка находит события."""
    cid, card = _card_and_case(mdb)
    real, n = mdb.add_event, [0]

    def add_event(case_id, ev):
        n[0] += 1
        if n[0] == 2:
            raise RuntimeError("сбой записи события")
        return real(case_id, ev)
    monkeypatch.setattr(mdb, "add_event", add_event)
    with pytest.raises(RuntimeError):
        monitor.apply_card(mdb, mdb.case(cid), card, None)
    assert mdb.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (cid,)).fetchone()[0] == 0
    assert not mdb.conn.in_transaction
    monkeypatch.setattr(mdb, "add_event", real)
    out = monitor.apply_card(mdb, mdb.case(cid), card, None)
    assert out and mdb.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (cid,)).fetchone()[0] > 0
