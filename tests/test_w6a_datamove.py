"""W6-A, переходящие задачи №16 и №17: перенос рабочей папки копирует базу через sqlite3 backup API.

На Windows файл базы больше 1 ГБ нельзя скопировать как файл, пока на базе стоит блокировка SQLite (байты за
отметкой 1 ГБ). Теперь база и её служебные файлы не копируются shutil.copytree, а переносятся backup API отдельным
соединением; другие процессы на время копирования писать не могут (BEGIN IMMEDIATE). Проверка процессов
программы в тестах подменена: на машине могут работать серверы MCP из других рабочих копий (№17)."""
import shutil
import sqlite3

import pytest

from courtmon import datamove as M


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("COURTMON_HOME", raising=False)
    monkeypatch.setattr(M, "other_processes", lambda me=None: [])
    src = tmp_path / "OneDrive" / "Мониторинг дел"
    (src / "Дела" / "Иванов").mkdir(parents=True)
    (src / "Дела" / "Иванов" / "акт.pdf").write_bytes(b"%PDF" * 100)
    (src / "Дела" / "Иванов" / "court_monitor.db").write_bytes(b"not a db")   # одноимённый файл не в корне
    con = sqlite3.connect(src / M.DB_NAME)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);"
                      "CREATE TABLE acts(id INTEGER PRIMARY KEY, saved_path TEXT);"
                      "CREATE TABLE cases(id INTEGER PRIMARY KEY, folder TEXT);"
                      "CREATE TABLE big(x BLOB);")
    con.execute("INSERT INTO settings VALUES ('cases_dir', ?)", (str(src / "Дела"),))
    con.executemany("INSERT INTO big VALUES (?)", [(b"z" * 3000,) for _ in range(400)])
    con.commit()
    con.close()
    return src, tmp_path / "D" / "Мониторинг дел"


def test_move_copies_db_by_backup(home, monkeypatch):
    src, dst = home
    copied = []
    real_copy2 = shutil.copy2

    def copy2(a, b, *args, **kw):
        copied.append(str(a))
        if str(a).lower().endswith(tuple(n.lower() for n in M.DB_FILES)) and "Дела" not in str(a):
            raise OSError("файл базы заблокирован (как на Windows за отметкой 1 ГБ)")
        return real_copy2(a, b, *args, **kw)
    monkeypatch.setattr(shutil, "copy2", copy2)
    M.schedule(src, dst)
    msg = M.apply_pending()
    assert "перенесена" in msg, msg
    assert not any(p.endswith(M.DB_NAME) and "Дела" not in p for p in copied)   # база не копировалась как файл
    con = sqlite3.connect(dst / M.DB_NAME)
    assert con.execute("SELECT COUNT(*) FROM big").fetchone()[0] == 400
    assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert con.execute("SELECT value FROM settings WHERE key = 'cases_dir'").fetchone()[0] == str(dst / "Дела")
    con.close()
    assert (dst / "Дела" / "Иванов" / "court_monitor.db").read_bytes() == b"not a db"   # не в корне - как файл
    assert not src.exists()


def test_move_keeps_uncheckpointed_wal(home):
    """Записи в журнале WAL, ещё не перенесённые в основной файл (соединение открыто), попадают в копию."""
    src, dst = home
    keep = sqlite3.connect(src / M.DB_NAME)
    keep.execute("PRAGMA wal_autocheckpoint=0")
    keep.execute("INSERT INTO settings VALUES ('wal_only', '1')")
    keep.commit()
    M.schedule(src, dst)
    msg = M.apply_pending()
    keep.close()
    assert "перенесена" in msg, msg
    con = sqlite3.connect(dst / M.DB_NAME)
    assert con.execute("SELECT value FROM settings WHERE key = 'wal_only'").fetchone()[0] == "1"
    con.close()


def test_writes_blocked_during_copy(home, monkeypatch):
    src, dst = home
    seen = []
    real = M._copy_db

    def copy_db(a, b, timeout=M.BACKUP_TIMEOUT_S):
        w = sqlite3.connect(a, timeout=0.2)
        try:
            w.execute("INSERT INTO settings VALUES ('late', '1')")
            w.commit()
            seen.append("записано")
        except sqlite3.OperationalError:
            seen.append("заблокировано")
        finally:
            w.close()
        return real(a, b, timeout)
    monkeypatch.setattr(M, "_copy_db", copy_db)
    M.schedule(src, dst)
    assert "перенесена" in M.apply_pending()
    assert seen == ["заблокировано"]


def test_copy_failure_keeps_old_folder(home, monkeypatch):
    src, dst = home

    def broken(a, b, timeout=M.BACKUP_TIMEOUT_S):
        raise OSError("не удалось скопировать базу: диск переполнен")
    monkeypatch.setattr(M, "_copy_db", broken)
    M.schedule(src, dst)
    msg = M.apply_pending()
    assert "не выполнен" in msg and "диск переполнен" in msg
    assert (src / M.DB_NAME).exists() and not M.pointer_file().exists()


def test_copy_db_timeout_and_check(tmp_path):
    db = tmp_path / "a.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t(x)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5000)])
    con.commit()
    con.close()
    with pytest.raises(OSError, match="не завершилось"):
        M._copy_db(db, tmp_path / "b.db", timeout=-1)
    M._copy_db(db, tmp_path / "c.db")
    assert sqlite3.connect(tmp_path / "c.db").execute("SELECT COUNT(*) FROM t").fetchone()[0] == 5000


def test_move_without_db(home):
    src, dst = home
    for n in M.DB_FILES:
        (src / n).unlink(missing_ok=True)
    M.schedule(src, dst)
    assert "перенесена" in M.apply_pending()
    assert (dst / "Дела" / "Иванов" / "акт.pdf").exists() and not (dst / M.DB_NAME).exists()


def test_process_appeared_during_move_cancels(home, monkeypatch):
    """Рецензия W6-A, С2: перед записью указателя процессы программы проверяются повторно; появился сервер MCP -
    перенос отменяется, указатель не меняется, прежняя папка остаётся."""
    src, dst = home
    seq = iter([[], [(4242, "mcp")]])
    monkeypatch.setattr(M, "other_processes", lambda me=None: next(seq, [(4242, "mcp")]))
    M.schedule(src, dst)
    msg = M.apply_pending()
    assert "не выполнен" in msg and "серверы для Claude Desktop" in msg, msg
    assert not M.pointer_file().exists() and (src / M.DB_NAME).exists()


def test_old_db_locked_until_pointer_written(home, monkeypatch):
    """Запись в прежнюю базу невозможна и после копирования - до записи указателя включительно."""
    src, dst = home
    seen = []
    real = M.pointer_file

    def pointer():
        w = sqlite3.connect(src / M.DB_NAME, timeout=0.2)
        try:
            w.execute("INSERT INTO settings VALUES ('late2', '1')")
            w.commit()
            seen.append("записано")
        except sqlite3.OperationalError:
            seen.append("заблокировано")
        finally:
            w.close()
        return real()
    M.schedule(src, dst)
    monkeypatch.setattr(M, "pointer_file", pointer)
    assert "перенесена" in M.apply_pending()
    assert seen and set(seen) == {"заблокировано"}
