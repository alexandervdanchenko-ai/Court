"""W5-D (OPT-W5D-01): индекс файлов - удаление записи FTS по rowid вместо просмотра всего индекса, файлы, текст
которых прочитать не удалось (нет bs4, файл занят), перечитываются позже, совместимость с индексом прежней версии."""
import sqlite3
from datetime import datetime, timedelta

import pytest

from courtmon import casefiles, fileindex
from courtmon.db import Database


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from courtmon import paths
    monkeypatch.setattr(paths, "cases_root", lambda: tmp_path / "Дела")
    db = Database(tmp_path / "t.db")
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "monitored": 1})
    case = tmp_path / "Дело"
    case.mkdir()
    db.update_case_fields(cid, folder=str(case))
    return db, case, tmp_path / "idx.db"


def _docs(path):
    con = sqlite3.connect(str(path))
    try:
        return sorted(r[0] for r in con.execute("SELECT path FROM docs"))
    finally:
        con.close()


def test_update_and_remove_by_docid(env):
    db, case, idx = env
    (case / "a.txt").write_text("первоначальный текст решения", encoding="utf-8")
    (case / "b.txt").write_text("другое", encoding="utf-8")
    assert fileindex.refresh(db, path=idx)["indexed"] == 2
    con = sqlite3.connect(str(idx))
    assert all(r[0] is not None for r in con.execute("SELECT docid FROM files"))
    con.close()
    (case / "a.txt").write_text("изменённый текст определения суда", encoding="utf-8")
    import os
    os.utime(case / "a.txt", (1, 1))
    assert fileindex.refresh(db, path=idx)["indexed"] == 1
    assert len(_docs(idx)) == 2                                    # старая запись удалена, дубля нет
    assert fileindex.search("определения", path=idx) and not fileindex.search("первоначальный", path=idx)
    (case / "b.txt").unlink()
    assert fileindex.refresh(db, path=idx)["removed"] == 1
    assert _docs(idx) == [str(case / "a.txt")]


def test_legacy_rows_without_docid(env):
    """Индекс прежней версии: столбцов docid и unread нет - добавляются; записи без docid удаляются по пути."""
    db, case, idx = env
    (case / "a.txt").write_text("старый текст", encoding="utf-8")
    con = sqlite3.connect(str(idx))
    con.executescript(fileindex.SCHEMA)
    con.execute("CREATE VIRTUAL TABLE docs USING fts5(path UNINDEXED, name, body, tokenize='unicode61 remove_diacritics 2')")
    con.execute("INSERT INTO docs(path, name, body) VALUES (?, 'a.txt', 'старый текст')", (str(case / "a.txt"),))
    con.execute("INSERT INTO files(path, folder, size, mtime, note, indexed_at) VALUES (?,?,?,?,?,?)",
                (str(case / "a.txt"), str(case), 1, 1.0, "", "2026-01-01 00:00"))
    con.execute("INSERT INTO docs(path, name, body) VALUES ('/нет/x.txt', 'x.txt', 'удалённый')")
    con.execute("INSERT INTO files(path, folder, size, mtime, note, indexed_at) VALUES ('/нет/x.txt','/нет',1,1.0,'','')")
    con.commit()
    con.close()
    st = fileindex.refresh(db, path=idx)
    assert st["indexed"] == 1 and st["removed"] == 1
    assert _docs(idx) == [str(case / "a.txt")]
    # прежняя версия пишет files без новых столбцов - они пусты, новая версия работает по пути
    con = sqlite3.connect(str(idx))
    con.execute("INSERT OR REPLACE INTO files(path, folder, size, mtime, note, indexed_at) VALUES (?,?,?,?,?,?)",
                (str(case / "a.txt"), str(case), 0, 0.0, "", "2026-01-01 00:00"))
    con.commit()
    con.close()
    assert fileindex.refresh(db, path=idx)["indexed"] == 1 and len(_docs(idx)) == 1


def test_wrong_docid_falls_back_to_path(env):
    db, case, idx = env
    (case / "a.txt").write_text("текст один", encoding="utf-8")
    (case / "b.txt").write_text("текст два", encoding="utf-8")
    fileindex.refresh(db, path=idx)
    con = sqlite3.connect(str(idx))
    other = con.execute("SELECT docid FROM files WHERE path = ?", (str(case / "b.txt"),)).fetchone()[0]
    con.execute("UPDATE files SET docid = ?, size = 0 WHERE path = ?", (other, str(case / "a.txt")))
    con.commit()
    con.close()
    fileindex.refresh(db, path=idx)
    assert _docs(idx) == [str(case / "a.txt"), str(case / "b.txt")]     # чужая запись не удалена


def test_unread_file_is_retried_later(env, monkeypatch):
    """Рекомендация рецензии W4-B: если текст не прочитан (нет bs4 и т. п.), файл не запоминается пустым навсегда."""
    db, case, idx = env
    (case / "акт.html").write_text("<html><body><p>Восстановить на работе</p></body></html>", encoding="utf-8")
    real = casefiles.extract
    monkeypatch.setattr(casefiles, "extract", lambda p: "[не удалось прочитать файл: No module named 'bs4']")
    st = fileindex.refresh(db, path=idx)
    assert st["indexed"] == 1 and st["unread"] == 1
    assert fileindex.search("акт", path=idx)                             # по имени файл находится
    assert not fileindex.search("восстановить работе", path=idx)
    assert fileindex.refresh(db, path=idx)["unchanged"] == 1             # не чаще UNREAD_RETRY_HOURS
    monkeypatch.setattr(casefiles, "extract", real)
    old = (datetime.now() - timedelta(hours=fileindex.UNREAD_RETRY_HOURS + 1)).strftime("%Y-%m-%d %H:%M")
    con = sqlite3.connect(str(idx))
    con.execute("UPDATE files SET indexed_at = ?", (old,))
    con.commit()
    con.close()
    st = fileindex.refresh(db, path=idx)
    assert st["indexed"] == 1 and st["unread"] == 0
    assert fileindex.search("восстановить работе", path=idx)
    assert len(_docs(idx)) == 1
    assert fileindex.refresh(db, path=idx)["unchanged"] == 1             # прочитан - больше не перечитывается


def test_search_empty_query_and_connection_closed(env, monkeypatch):
    db, case, idx = env
    opened = []
    real = fileindex._connect

    def track(path=None):
        con, fts = real(path)
        opened.append(con)
        return con, fts
    monkeypatch.setattr(fileindex, "_connect", track)
    assert fileindex.search("и в на", path=idx) == []
    fileindex.refresh(db, path=idx)
    for con in opened:
        with pytest.raises(sqlite3.ProgrammingError):
            con.execute("SELECT 1")


def test_concurrent_first_open_duplicate_column(env, monkeypatch):
    """Рецензия Р1: окно и сервер MCP впервые открыли индекс одновременно - второй ALTER получает duplicate column."""
    db, case, idx = env
    monkeypatch.setattr(fileindex, "EXTRA_COLUMNS", fileindex.EXTRA_COLUMNS + (("docid", "INTEGER"),))
    con, _fts = fileindex._connect(idx)
    con.close()
    assert fileindex.refresh(db, path=idx)["folders"] == 1
