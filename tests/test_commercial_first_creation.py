"""Real interpreter restarts. Only synthetic folders and SQLite, no Qt or profile."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PREFIX = """
import os, sqlite3
from pathlib import Path
from courtmon import build_config, paths, commercial_profile_selection as s
build_config.COMMERCIAL_BUILD=True
root=Path(os.environ['HOME'])
paths.documents_dir=lambda:root/'docs'
def start():
    return s.resolve_home(gui_start=True) if hasattr(s,'prepare_gui_database') else paths.app_dir()
"""
START = """
home=start()
assert paths.app_dir()==home and not (home/s.DB_NAME).exists()
"""
DENY = """
try: start()
except s.ProfileSelectionError: pass
else: raise AssertionError('ambiguous profile accepted')
"""


class FreshStart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.install = self.root / "local" / "CourtMonitor-commercial"
        self.install.mkdir(parents=True)
        (self.root / "docs").mkdir()
        self.marker = self.install.with_name("CourtMonitor-commercial-profile") / "selection.json"
        self.run_code(START)
        self.home = Path(json.loads(self.marker.read_bytes())["home"])
        self.db = self.home / "court_monitor.db"

    def run_code(self, code):
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root),
                   LOCALAPPDATA=str(self.root / "local"), COURTMON_COMMERCIAL_HOME="",
                   COURTMON_HOME="", PYTHONPATH="", PYTHONOPTIMIZE="")
        result = subprocess.run([sys.executable, "-B", "-c", PREFIX + code],
                                env=env, cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def known(self, data):
        self.marker.write_bytes(json.dumps({"schema":1, "home":str(self.home)}).encode())
        self.db.write_bytes(data)

    def blocked_unchanged(self, call):
        def snapshot():
            return {str(p.relative_to(self.root)): (p.read_bytes(), p.stat().st_mtime_ns)
                    if p.is_file() else None for p in self.root.rglob("*")}
        before = snapshot()
        try:
            self.run_code(DENY.replace("start()", call))
        finally:
            self.assertEqual(snapshot(), before)

    def test_zero_gui(self):
        self.known(b"")
        self.blocked_unchanged("start()")

    def test_zero_background(self):
        self.known(b"")
        self.blocked_unchanged("paths.db_path()")

    def test_zero_at_constructor(self):
        self.known(b"")
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE settings(key,value)")
        db.close()
        self.run_code("""
from courtmon.db import Database
home=start()
p=paths.db_path()
assert not s.prepare_gui_database(p)
p.write_bytes(b'')  # simulated external truncation after preflight
try: Database(p,require_existing=True)
except s.ProfileSelectionError: pass
else: raise AssertionError('empty database reached startup')
""")
        self.assertEqual(self.db.read_bytes(), b"")
        self.assertFalse(list(self.home.glob("court_monitor.db-*")))

    def test_zero_legacy(self):
        self.db.touch()
        self.marker.parent.rename(self.root / "old")
        (self.install / "home.txt").write_text(str(self.home), encoding="utf-8")
        self.blocked_unchanged("start()")

    def test_invalid_header(self):
        self.known(b"x" * 4096)
        self.blocked_unchanged("paths.app_dir()")

    def test_truncation(self):
        self.known(b"")
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE settings(key,value)")
        db.close()
        raw = self.db.read_bytes()
        for size in (12, 100, 512, len(raw)//2, len(raw)-1):
            with self.subTest(size=size):
                self.db.write_bytes(raw[:size])
                self.blocked_unchanged("start()")

    def test_zero_and_sidecars(self):
        self.known(b"")
        for suffix in ("-wal","-shm","-journal"):
            self.db.with_name(self.db.name + suffix).write_bytes(b"keep")
        self.blocked_unchanged("paths.db_path()")

    def test_known_owner_page_sizes(self):
        for size in (512,4096,65536):
            with self.subTest(size=size):
                self.known(b"")
                db = sqlite3.connect(self.db)
                db.execute("PRAGMA page_size=" + str(size))
                db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
                db.execute("INSERT INTO settings VALUES('commercial_profile_owner_v1',?)", ("a"*64,))
                db.commit()
                db.close()
                before = self.db.read_bytes()
                self.run_code("assert start()==paths.app_dir() and not s.prepare_gui_database(paths.db_path())")
                self.assertEqual(self.db.read_bytes(), before)

    def test_wal_live(self):
        self.known(b"")
        db = sqlite3.connect(self.db)
        try:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            db.execute("CREATE TABLE settings(key,value)")
            db.commit()
            before = self.db.read_bytes()
            self.run_code("assert start()==paths.app_dir()")
            self.assertEqual(self.db.read_bytes(), before)
        finally:
            db.close()

    def test_restart(self):
        self.run_code(START)
        self.assertFalse(self.db.exists())

    def test_logs_claim_finish_missing_and_stale_marker(self):
        pending = self.marker.read_bytes()
        (self.home / "Журнал действий.log").write_text("synthetic")
        (self.home / "аварийное завершение.tmp").touch()
        (self.home / "Отчёты об ошибках").mkdir()
        (self.home / "certs").mkdir()
        (self.home / "certs" / "cacert.pem").touch()
        self.run_code(START + """
p=paths.db_path()
assert s.prepare_gui_database(p)
s.check_gui_open(p)
assert paths.db_path()==p
db=sqlite3.connect(p.as_uri()+'?mode=rw',uri=True)
db.execute('create table synthetic(id integer)')
db.commit()
s.finish_gui_database(p)
db.close()
""")
        self.assertEqual(json.loads(self.marker.read_bytes()), {"schema":1,"home":str(self.home)})
        self.run_code("assert not s.prepare_gui_database(start()/s.DB_NAME)")
        self.db.rename(self.root / "held.db")
        self.run_code(DENY)
        self.marker.write_bytes(pending)
        self.run_code(DENY)
        self.assertFalse(self.db.exists())

    def test_real_database_first_creation_and_reopen(self):
        self.run_code(START + """
from courtmon.db import Database, read_schema, SCHEMA_VERSION, SCHEMA_MIN_READER
p = paths.db_path()
assert p == home / s.DB_NAME
assert s.prepare_gui_database(p) is True
claimed = p.stat()
assert claimed.st_size == 0
db = Database(p, require_existing=True)
try:
    assert os.path.samestat(claimed, p.stat())
    assert read_schema(db.conn) == (SCHEMA_VERSION, SCHEMA_MIN_READER)
    assert db.conn.execute('SELECT COUNT(*) FROM courts').fetchone()[0] > 0
    assert db.get_setting('commercial_profile_owner_v1') is None
    s.finish_gui_database(p)
    db.conn.execute("INSERT INTO settings(key,value) VALUES('fixture_reopen','kept')")
    db.conn.commit()
finally:
    db.conn.close()
""")
        expected = {"schema": 1, "home": str(self.home)}
        self.assertEqual(json.loads(self.marker.read_bytes()), expected)
        self.run_code("""
from courtmon.db import Database, read_schema, SCHEMA_VERSION, SCHEMA_MIN_READER
home = start()
p = paths.db_path()
assert p == home / s.DB_NAME
assert s.prepare_gui_database(p) is False
db = Database(p, require_existing=True)
try:
    assert read_schema(db.conn) == (SCHEMA_VERSION, SCHEMA_MIN_READER)
    assert db.get_setting('fixture_reopen') == 'kept'
    assert db.get_setting('commercial_profile_owner_v1') is None
    s.finish_gui_database(p)
finally:
    db.conn.close()
""")
        self.assertEqual(json.loads(self.marker.read_bytes()), expected)

    def test_claim_interrupted(self):
        self.run_code(START + "assert s.prepare_gui_database(paths.db_path())")
        self.run_code(DENY)
        self.db.rename(self.root / "reserved")
        self.run_code(DENY)
        self.assertFalse(self.db.exists())

    def test_path_mismatch(self):
        self.run_code(START + """
try: s.prepare_gui_database(root/s.DB_NAME)
except s.ProfileSelectionError: pass
else: raise AssertionError('different path accepted')
""")
        self.assertFalse((self.root / self.db.name).exists())
        self.assertFalse(self.db.exists())

    def test_pending_not_authority_for_background(self):
        self.run_code(DENY.replace("try: start()", "try: paths.app_dir()"))

    def test_unexpected_data(self):
        for name in ("court_monitor.db", "court_monitor.db-wal", "court_monitor.db-shm",
                     "court_monitor.db-journal", "restore_pending.txt", "unclassified"):
            with self.subTest(name=name):
                p = self.home / name
                p.write_bytes(b"preserve")
                self.run_code(DENY)
                self.assertEqual(p.read_bytes(), b"preserve")
                p.rename(self.root / name)

    def test_marker_lost(self):
        self.marker.rename(self.root / "saved")
        self.run_code(DENY)
        self.marker.parent.rename(self.root / "removed")
        self.run_code(DENY)
        self.assertFalse(self.db.exists())

    def test_duplicate_or_changed_marker(self):
        raw = self.marker.read_bytes()
        for change in (b'{"schema":2,' + raw[1:], b'{}', b'invalid'):
            self.marker.write_bytes(change)
            self.run_code(DENY)
        other = self.root / "other"
        other.mkdir()
        obj = json.loads(raw)
        obj["home"] = str(other)
        self.marker.write_text(json.dumps(obj))
        self.run_code(DENY)
        self.assertFalse(any(other.iterdir()))

    def test_replaced_home(self):
        self.home.rename(self.root / "held-home")
        self.home.mkdir()
        self.run_code(DENY)
        self.assertFalse(any(self.home.iterdir()))

    def test_old_schema_missing_db_even_in_empty_home(self):
        self.home.rename(self.root / "held-home")
        self.home.mkdir()
        self.marker.write_text(json.dumps({"schema":1,"home":str(self.home)}))
        self.run_code(DENY)
        self.assertFalse(self.db.exists())

    def test_legacy_without_db(self):
        (self.install / "home.txt").write_text(str(self.home), encoding="utf-8")
        self.run_code(DENY)
        self.marker.parent.rename(self.root / "held-marker")
        self.run_code(DENY)

    def test_existing_owner(self):
        self.marker.parent.rename(self.root / "held-marker")
        custom = self.root / "custom"
        custom.mkdir()
        path = custom / self.db.name
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("INSERT INTO settings VALUES('commercial_profile_owner_v1',?)", ("a"*64,))
        db.commit()
        db.close()
        (self.install / "home.txt").write_text(str(custom), encoding="utf-8")
        before = path.read_bytes()
        self.run_code("assert start()==root/'custom' and not s.prepare_gui_database(paths.db_path())")
        self.assertEqual(path.read_bytes(), before)
        path.rename(self.root / "saved.db")
        self.run_code(DENY)
        self.assertFalse(path.exists())

    def test_failed_final_marker_no_recreation(self):
        self.run_code(START + """
p=paths.db_path()
assert s.prepare_gui_database(p)
db=sqlite3.connect(p.as_uri()+'?mode=rw',uri=True)
db.execute('CREATE TABLE synthetic(id INTEGER)')
db.commit()
db.close()
def fail(*args):
    raise OSError('synthetic publication failure')
s._atomic=fail
try: s.finish_gui_database(p)
except OSError: pass
else: raise AssertionError('failure ignored')
""")
        before = self.db.read_bytes()
        self.run_code(DENY)
        self.assertEqual(self.db.read_bytes(), before)

    def test_loss_during_startup(self):
        self.run_code(START + """
mark=s.marker_directory()/s.MARKER_NAME
mark.rename(root/'held-marker')
try: s.prepare_gui_database(home/s.DB_NAME)
except s.ProfileSelectionError: pass
else: raise AssertionError('lost marker ignored')
""")
        self.assertFalse(self.db.exists())

    def test_first_open_exclusive(self):
        self.run_code(START + """
p=paths.db_path()
original=Path.open
def race(self, mode='r', *args, **kwargs):
    if self==p and mode=='xb':
        with original(self,'xb') as competing:
            competing.write(b'held')
    return original(self,mode,*args,**kwargs)
Path.open=race
try: s.prepare_gui_database(p)
except FileExistsError: pass
else: raise AssertionError('unexpected database replaced')
""")
        self.run_code(DENY)
        self.assertEqual(self.db.read_bytes(), b"held")

    def test_no_sqlite_recreation(self):
        self.run_code("""
from courtmon.db import Database
p=root/'never.db'
try: Database(p,require_existing=True)
except sqlite3.OperationalError: pass
else: raise AssertionError('missing path opened')
assert not p.exists()
""")


if __name__ == "__main__":
    unittest.main()
