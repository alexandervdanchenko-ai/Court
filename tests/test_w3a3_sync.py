"""W3-A3 (рецензия, С2): запись журнала синхронизации более новой версии программы (столбцы, которых в этой базе
ещё нет) не теряется: откладывается, о ней сообщается, после обновления компьютера применяется."""
from courtmon import sync as SY
from courtmon.db import Database


def test_newer_columns_deferred_until_update(tmp_path, monkeypatch):
    shared = tmp_path / "OneDrive" / "Общая"
    cases = tmp_path / "Дела"
    cases.mkdir()
    monkeypatch.setattr(SY, "_cases_root", lambda: cases)
    a, b = Database(tmp_path / "a.db"), Database(tmp_path / "b.db")
    a.set_setting("sync_node", "nodeA")
    b.set_setting("sync_node", "nodeB")
    for d in (a, b):
        SY.enable(d, shared, "общая фраза 123")
    court = a.conn.execute("SELECT id FROM courts LIMIT 1").fetchone()[0]
    cid = a.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-5/2026", "court_id": court,
                       "url": "https://x.sudrf.ru/case/5", "client": "Иванов", "monitored": 1})
    for _ in range(2):
        SY.run_once(a)
        SY.run_once(b)
    # компьютер A обновлён: новая версия добавила столбец (расширяющая миграция) и заполнила его
    a.conn.execute("ALTER TABLE cases ADD COLUMN court_room TEXT")
    a.conn.commit()
    SY.install(a.conn)
    a.conn.execute("UPDATE cases SET court_room = '305', notes = 'зал' WHERE id = ?", (cid,))
    a.conn.commit()
    SY.run_once(a)
    res = SY.run_once(b)                                  # B ещё на прежней версии
    assert b.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0] >= 1
    notice = SY.pending_notice(b.conn)
    assert "более новой версией" in notice, (notice, res)
    # B обновился: столбец появился - отложенная запись применяется целиком
    b.conn.execute("ALTER TABLE cases ADD COLUMN court_room TEXT")
    b.conn.commit()
    SY.install(b.conn)
    SY.run_once(b)
    row = b.conn.execute("SELECT court_room, notes FROM cases WHERE url = 'https://x.sudrf.ru/case/5'").fetchone()
    assert (row["court_room"], row["notes"]) == ("305", "зал")
    assert "более новой версией" not in SY.pending_notice(b.conn)
