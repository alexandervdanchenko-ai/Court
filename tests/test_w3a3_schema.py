"""W3-A3: версия схемы SQLite - отметка, расширяющие миграции, отказ старого кода на более новой несовместимой базе,
проверки до переключения версии (PRE_SWITCH_CHECKS): совместимость схемы и резервная копия базы."""
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from courtmon import db as D
from courtmon import layout as L
from courtmon import updater as U

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def bump(path, version, min_reader):
    c = sqlite3.connect(str(path))
    c.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
              (D.MIN_READER_KEY, str(min_reader)))
    c.execute(f"PRAGMA user_version = {version}")
    c.commit()
    c.close()


def test_new_and_old_database_get_stamped(home):
    from courtmon.paths import db_path
    p = db_path()
    D.Database(p).conn.close()
    assert D.schema_of_file(p) == (D.SCHEMA_VERSION, D.SCHEMA_MIN_READER)
    c = sqlite3.connect(str(p))                     # база прежней версии (0.68.x): отметки нет
    c.execute("PRAGMA user_version = 0")
    c.execute("DELETE FROM settings WHERE key = ?", (D.MIN_READER_KEY,))
    c.commit()
    c.close()
    assert D.schema_of_file(p) == (0, 0)
    D.Database(p).conn.close()
    assert D.schema_of_file(p) == (D.SCHEMA_VERSION, D.SCHEMA_MIN_READER)


def test_newer_compatible_database_is_used_and_not_lowered(home):
    from courtmon.paths import db_path
    p = db_path()
    D.Database(p).conn.close()
    bump(p, D.SCHEMA_VERSION + 1, D.SCHEMA_VERSION)          # расширяющая миграция новой версии
    d = D.Database(p)
    d.add_court("Тестовый суд", "г. Москва", "sudrf", "")
    d.conn.close()
    assert D.schema_of_file(p) == (D.SCHEMA_VERSION + 1, D.SCHEMA_VERSION)


def test_incompatible_database_refused_at_open_without_changes(home):
    from courtmon.paths import db_path
    p = db_path()
    D.Database(p).conn.close()
    bump(p, D.SCHEMA_VERSION + 2, D.SCHEMA_VERSION + 1)
    before = p.read_bytes()
    with pytest.raises(D.SchemaTooNewError):
        D.Database(p)
    assert p.read_bytes() == before                           # старый код в базу не писал
    assert D.schema_of_file(p) == (D.SCHEMA_VERSION + 2, D.SCHEMA_VERSION + 1)


def test_long_lived_connection_stops_after_incompatible_migration(home, monkeypatch):
    from courtmon.paths import db_path
    monkeypatch.setattr(D, "SCHEMA_RECHECK", 0.0)
    calls = []
    monkeypatch.setattr(D, "ON_INCOMPATIBLE", [lambda found, mr: calls.append((found, mr))])
    monkeypatch.setattr(D, "_incompatible_seen", [])
    p = db_path()
    d = D.Database(p)                                         # сервер MCP открыл базу до обновления
    d.cases()
    bump(p, D.SCHEMA_VERSION + 2, D.SCHEMA_VERSION + 1)       # новая версия изменила схему несовместимо
    with pytest.raises(D.SchemaTooNewError):
        d.add_court("Суд после миграции", "г. Москва", "sudrf", "")
    with pytest.raises(D.SchemaTooNewError):
        d.cases()
    assert calls == [(D.SCHEMA_VERSION + 2, D.SCHEMA_VERSION + 1)]
    names = [r[0] for r in sqlite3.connect(str(p)).execute("SELECT name FROM courts")]
    assert "Суд после миграции" not in names


def test_mcp_process_exits_with_schema_code(home, tmp_path):
    """Сервер MCP прежней версии на несовместимой базе: запись в журнал и выход с кодом SCHEMA_EXIT_CODE."""
    script = tmp_path / "srv.py"
    script.write_text(textwrap.dedent(f"""
        import sqlite3, sys, time
        sys.path.insert(0, {str(ROOT)!r})
        from courtmon import db as D
        from courtmon.paths import db_path
        D.SCHEMA_RECHECK = 0.0
        d = D.Database(db_path())
        c = sqlite3.connect(str(db_path()))
        c.execute("UPDATE settings SET value = '9' WHERE key = '{D.MIN_READER_KEY}'")
        c.execute("PRAGMA user_version = 9"); c.commit()
        try:
            d.cases()
        except D.SchemaTooNewError:
            print("refused", flush=True)
        time.sleep(30)
        print("not exited", flush=True)
    """), encoding="utf-8")
    import os
    r = subprocess.run([sys.executable, str(script), "--mcp"], capture_output=True, timeout=60, text=True,
                       encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    assert r.returncode == D.SCHEMA_EXIT_CODE, (r.stdout, r.stderr)
    assert "refused" in r.stdout and "not exited" not in r.stdout
    assert "более новой версией" in r.stderr


def test_schema_check_before_switch(home):
    from courtmon.paths import db_path
    assert U.db_schema_check(None, {"db_schema": 1}) is None  # базы нет
    p = db_path()
    D.Database(p).conn.close()
    assert U.db_schema_check(None, {"db_schema": None}) is None     # сборка без поля - схема 1
    bump(p, 3, 2)
    why = U.db_schema_check(None, {"db_schema": 1, "vid": "1.0-b1"})
    assert why and "схему базы до 1" in why
    assert U.db_schema_check(None, {"db_schema": 2, "vid": "1.0-b2"}) is None


def test_backup_before_switch(home, monkeypatch):
    from courtmon import backup
    from courtmon.paths import db_path
    assert U.backup_before_switch(None, {"vid": "1.0-b2"}) is None          # базы нет - копировать нечего
    D.Database(db_path()).conn.close()
    assert U.backup_before_switch(None, {"vid": "1.0-b2"}) is None
    copies = list((home / "Резервные копии").glob("*перед_обновлением_1.0-b2.db"))
    assert len(copies) == 1 and backup.check_backup(copies[0]) == ""

    def boom(*a, **k):
        raise OSError("нет места на диске")
    monkeypatch.setattr(backup, "make_backup", boom)
    why = U.backup_before_switch(None, {"vid": "1.0-b3"})
    assert why and "нет места" in why


def make_package(tmp_path, vid, build, db_schema=None):
    src = tmp_path / "pkgsrc" / vid
    (src / "_internal").mkdir(parents=True)
    (src / L.exe_name(vid)).write_bytes(b"MZ" + vid.encode())
    (src / "_internal" / "lib.dll").write_bytes(b"dll" + vid.encode())
    (src / "launcher").mkdir()
    (src / "launcher" / "CourtMonitor.exe").write_bytes(b"MZlauncher")
    L.make_manifest(src, vid.split("-b")[0], build, L.exe_name(vid), db_schema=db_schema, db_min_reader=db_schema)
    import zipfile
    z = tmp_path / f"{vid}.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                zf.write(f, f"{vid}/{f.relative_to(src).as_posix()}")
    return z


def test_install_refused_when_new_version_cannot_open_database(home, tmp_path):
    from courtmon.paths import db_path
    root = tmp_path / "CourtMonitor"
    L.install_package(make_package(tmp_path, "1.0-b1", 1, db_schema=1), root, checks=U.PRE_SWITCH_CHECKS)
    D.Database(db_path()).conn.close()
    bump(db_path(), 5, 4)                                    # база уже изменена версией со схемой 5
    with pytest.raises(L.LayoutError):
        L.install_package(make_package(tmp_path, "1.0-b2", 2, db_schema=3), root, checks=U.PRE_SWITCH_CHECKS)
    assert L.read_pointer(root) == "1.0-b1"


def test_install_makes_backup_before_switch(home, tmp_path):
    from courtmon.paths import db_path
    D.Database(db_path()).conn.close()
    root = tmp_path / "CourtMonitor"
    L.install_package(make_package(tmp_path, "1.0-b7", 7, db_schema=1), root, checks=U.PRE_SWITCH_CHECKS)
    assert L.read_pointer(root) == "1.0-b7"
    assert list((home / "Резервные копии").glob("*перед_обновлением_1.0-b7.db"))


def test_package_manifest_carries_schema(tmp_path):
    from courtmon import layout
    sys.path.insert(0, str(ROOT / "tools" / "packaging"))
    import make_package as mp
    onedir = tmp_path / "onedir"
    vid = layout.vid_for("1.2.3", 5)
    (onedir / "_internal").mkdir(parents=True)
    (onedir / layout.exe_name(vid)).write_bytes(b"MZ")
    (onedir / "_internal" / "a.dll").write_bytes(b"a")
    _vid, vdir, _z = mp.build(onedir, "", "1.2.3", 5, tmp_path / "out")
    m = layout.load_manifest(vdir)
    assert m["db_schema"] == D.SCHEMA_VERSION and m["db_min_reader"] == D.SCHEMA_MIN_READER


def test_concurrent_first_open_stamps_schema(tmp_path):
    """Окно и три сервера MCP открывают новую базу одновременно (рецензия W3-A3, Б1): нет ошибок, схема отмечена."""
    import threading
    path = tmp_path / "c.db"
    for _ in range(3):
        path.unlink(missing_ok=True)
        errors, start = [], threading.Barrier(4)

        def open_db():
            try:
                start.wait()
                D.Database(path).conn.close()
            except Exception as ex:  # noqa
                errors.append(repr(ex))
        th = [threading.Thread(target=open_db) for _ in range(4)]
        [t.start() for t in th]
        [t.join() for t in th]
        assert errors == []
        assert D.schema_of_file(path) == (D.SCHEMA_VERSION, D.SCHEMA_MIN_READER)
