"""Synthetic backup destination/upgrade regression; never open a real profile."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from courtmon import backup, build_config, paths, updater


class FixtureDB:
    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.executescript(
            "CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT);"
            "CREATE TABLE courts(id INTEGER PRIMARY KEY, name TEXT);"
            "CREATE TABLE cases(id INTEGER PRIMARY KEY, court_id INTEGER, number TEXT);"
            "INSERT INTO courts VALUES(1,'Synthetic');"
            "INSERT INTO cases VALUES(1,1,'fixture');"
        )
        self.conn.commit()

    def get_setting(self, key, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
        self.conn.commit()


class BackupDestinationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.profile = self.root / "profile"
        self.profile.mkdir()
        self.source = self.profile / "fixture.db"
        self.db = FixtureDB(self.source)
        self.addCleanup(self.db.conn.close)
        self.default = self.profile / "Резервные копии"
        self.custom = self.root / "external"
        self.custom.mkdir()
        for obj, key, value in ((build_config, "COMMERCIAL_BUILD", True),
                                (paths, "db_path", lambda: self.source),
                                (backup, "db_path", lambda: self.source),
                                (backup, "app_dir", lambda: self.profile),
                                (updater, "_journal", lambda _msg: None)):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)

    def verify_snapshot(self, snapshot):
        with closing(sqlite3.connect(snapshot)) as con:
            self.assertEqual(con.execute("SELECT number FROM cases").fetchall(), [("fixture",)])
            self.assertEqual(con.execute("PRAGMA quick_check").fetchall(), [("ok",)])

    def sentinel_default(self):
        self.default.mkdir()
        markers = {}
        for n in range(20):
            p = self.default / f"court_monitor_sentinel_{n}.db"
            p.write_bytes(f"sentinel {n}".encode())
            markers[p] = p.read_bytes()
        return markers

    def unchanged_default(self, markers):
        self.assertEqual({p: p.read_bytes() for p in self.default.iterdir()}, markers)

    def test_existing_configured_folder_switch(self):
        self.db.set_setting("backup_dir", str(self.custom))
        self.assertIsNone(updater.backup_before_switch(None, {"vid": "test"}))
        self.assertFalse(self.default.exists())
        snapshots = list(self.custom.glob("*.db"))
        self.assertEqual(len(snapshots), 1)
        self.verify_snapshot(snapshots[0])

    def test_missing_setting_default(self):
        self.assertIsNone(updater.backup_before_switch(None, {}))
        self.verify_snapshot(next(self.default.glob("*.db")))

    def test_blank_setting_default_daily(self):
        self.db.set_setting("backup_dir", "")
        p = backup.daily(self.db)
        self.assertEqual(p.parent, self.default)
        self.verify_snapshot(p)
        self.assertIsNone(backup.daily(self.db))

    def test_missing_configured_switch_no_pruning(self):
        self.custom.rmdir()
        self.db.set_setting("backup_dir", str(self.custom))
        markers = self.sentinel_default()
        with self.assertRaises(backup.BackupDestinationUnavailable):
            updater.backup_before_switch(None, {})
        self.unchanged_default(markers)
        self.assertFalse(self.custom.exists())
        self.assertEqual(self.db.get_setting("backup_dir"), str(self.custom))

    def test_unavailable_daily_no_success_marker(self):
        self.custom.rmdir()
        self.db.set_setting("backup_dir", str(self.custom))
        with self.assertRaises(backup.BackupDestinationUnavailable):
            backup.daily(self.db)
        self.assertIsNone(self.db.get_setting("last_backup_day"))
        self.assertFalse(self.default.exists())

    def test_file_configured_not_directory(self):
        self.custom.rmdir()
        self.custom.write_bytes(b"fixture")
        self.db.set_setting("backup_dir", str(self.custom))
        with self.assertRaises(backup.BackupDestinationUnavailable):
            backup.backup_dir(self.db)
        self.assertEqual(self.custom.read_bytes(), b"fixture")
        self.assertFalse(self.default.exists())

    def test_sql_read_failure_no_pruning(self):
        markers = self.sentinel_default()
        with patch.object(backup, "_connect_existing", side_effect=sqlite3.OperationalError("fixture")):
            with self.assertRaises(backup.BackupDestinationUnavailable):
                updater.backup_before_switch(None, {})
        self.unchanged_default(markers)

    def test_missing_settings_table_not_default(self):
        self.db.conn.execute("DROP TABLE settings")
        self.db.conn.commit()
        with self.assertRaises(backup.BackupDestinationUnavailable):
            updater.backup_before_switch(None, {})
        self.assertFalse(self.default.exists())

    def test_missing_database_not_default(self):
        missing = self.profile / "missing.db"
        with patch.object(paths, "db_path", return_value=missing):
            with self.assertRaises(backup.BackupDestinationUnavailable):
                updater.backup_before_switch(None, {})
        self.assertFalse(missing.exists())
        self.assertFalse(self.default.exists())

    def test_malformed_and_relative_values(self):
        for value in (None, "relative-folder", "bad\\x00name"):
            with self.subTest(value=value):
                self.db.set_setting("backup_dir", value)
                with self.assertRaises(backup.BackupDestinationUnavailable):
                    updater.backup_before_switch(None, {})
        self.assertFalse(self.default.exists())

    def test_destination_disappears_before_snapshot(self):
        self.db.set_setting("backup_dir", str(self.custom))
        p = backup.backup_dir(self.db)
        self.custom.rmdir()
        with self.assertRaises(backup.BackupDestinationUnavailable):
            backup.make_backup(p, self.source, require_existing=True)
        self.assertFalse(self.custom.exists())
        self.assertFalse(self.default.exists())

    def test_snapshot_write_denied_no_fallback(self):
        self.db.set_setting("backup_dir", str(self.custom))
        markers = self.sentinel_default()
        real_open = Path.open
        def deny(path, *args, **kwargs):
            if path.parent == self.custom and path.suffix == ".partial":
                raise PermissionError("fixture")
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", deny):
            msg = updater.backup_before_switch(None, {})
        self.assertTrue(msg)
        self.unchanged_default(markers)

    def test_personal_legacy_fallback_intact(self):
        self.custom.rmdir()
        self.custom.write_bytes(b"fixture")
        self.db.set_setting("backup_dir", str(self.custom))
        with patch.object(build_config, "COMMERCIAL_BUILD", False):
            p = backup.backup_dir(self.db)
            self.assertEqual(p, self.default)
            self.assertTrue(p.is_dir())


if __name__ == "__main__":
    unittest.main()
