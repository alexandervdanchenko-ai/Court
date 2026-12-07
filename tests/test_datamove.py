"""Перенос рабочей папки программы (из OneDrive на диск D и т. п.)."""
import sqlite3
from pathlib import Path

from courtmon import datamove as M


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("COURTMON_HOME", raising=False)
    # процессы программы на этой машине (сервер MCP, окно из другой рабочей копии) не должны влиять на тест:
    # проверку процессов тестируют отдельно (tests/test_w5c_ui.py); W6-A, переходящая задача №17
    monkeypatch.setattr(M, "other_processes", lambda me=None: [])
    src = tmp_path / "OneDrive" / "Документы" / "Мониторинг дел"
    (src / "Дела" / "Иванов").mkdir(parents=True)
    (src / "Резервные копии").mkdir()
    (src / "Дела" / "Иванов" / "акт.pdf").write_bytes(b"%PDF" * 100)
    (src / "Резервные копии" / "копия.db").write_bytes(b"x" * 1000)
    con = sqlite3.connect(src / "court_monitor.db")
    con.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);"
                      "CREATE TABLE acts(id INTEGER PRIMARY KEY, saved_path TEXT);"
                      "CREATE TABLE cases(id INTEGER PRIMARY KEY, folder TEXT);")
    con.execute("INSERT INTO settings VALUES ('cases_dir', ?), ('backup_dir', ?), ('other', 'x')",
                (str(src / "Дела"), str(src / "Резервные копии")))
    con.execute("INSERT INTO acts(saved_path) VALUES (?)", (str(src / "Дела" / "Иванов" / "акт.pdf"),))
    con.execute("INSERT INTO cases(folder) VALUES (?), (?)",
                (str(src / "Дела" / "Иванов").replace("\\", "/"), str(tmp_path / "OneDrive" / "001 ДЕЛА" / "Петров")))
    con.commit(); con.close()
    return src, tmp_path / "D" / "Мониторинг дел"


def test_move_home(tmp_path, monkeypatch):
    src, dst = _setup(tmp_path, monkeypatch)
    from courtmon import paths
    assert paths.app_dir() != dst
    assert M.check_target(src, dst) == ""
    assert M.check_target(src, src / "внутри")
    M.schedule(src, dst)
    msg = M.apply_pending()
    assert "перенесена" in msg and not src.exists() and not M.plan_file().exists()
    assert (dst / "Дела" / "Иванов" / "акт.pdf").read_bytes() == b"%PDF" * 100
    assert paths.app_dir() == dst                                    # программа работает из новой папки
    con = sqlite3.connect(dst / "court_monitor.db")
    s = dict(con.execute("SELECT key, value FROM settings"))
    assert s["cases_dir"] == str(dst / "Дела") and s["backup_dir"] == str(dst / "Резервные копии")
    assert con.execute("SELECT saved_path FROM acts").fetchone()[0] == str(dst / "Дела" / "Иванов" / "акт.pdf")
    folders = [r[0] for r in con.execute("SELECT folder FROM cases ORDER BY id")]
    assert folders[0] == str(dst / "Дела" / "Иванов").replace("\\", "/")
    assert folders[1] == str(tmp_path / "OneDrive" / "001 ДЕЛА" / "Петров")   # папки вне рабочей — без изменений
    assert M.apply_pending() == ""                                   # повторно не выполняется


def test_move_rejects_nonempty(tmp_path, monkeypatch):
    src, dst = _setup(tmp_path, monkeypatch)
    dst.mkdir(parents=True); (dst / "чужой.txt").write_text("x")
    assert "не пуста" in M.check_target(src, dst)
