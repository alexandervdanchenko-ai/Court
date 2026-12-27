"""Commercial case-material root continuity; temporary synthetic settings only."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from courtmon import paths, product_scope
from courtmon.monitor_base import case_folder


class CasesRootContinuity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cm-root-fixture-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.home.mkdir()
        self.db = self.home / "court_monitor.db"
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
            con.commit()
        self.default = self.home / "Дела"
        for obj, name, value in ((paths, "db_path", self.db), (paths, "app_dir", self.home),
                                 (product_scope, "commercial", True)):
            p = patch.object(obj, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        paths._root_cache.clear()
        self.addCleanup(paths._root_cache.clear)

    def set_root(self, value):
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("INSERT OR REPLACE INTO settings VALUES ('cases_dir', ?)", (value,))
            con.commit()

    def saved(self):
        with closing(sqlite3.connect(self.db)) as con:
            return con.execute("SELECT value FROM settings WHERE key='cases_dir'").fetchone()

    def test_existing_configured_path(self):
        custom = self.home / "Материалы"
        custom.mkdir()
        self.set_root(str(custom))
        self.assertEqual(paths.cases_root(), custom)
        self.assertFalse(self.default.exists())
        self.assertEqual(self.saved(), (str(custom),))

    def test_missing_custom_does_not_create_any_root(self):
        custom = self.home / "Материалы"
        self.set_root(str(custom))
        with self.assertRaisesRegex(paths.CasesRootUnavailable, "Прежняя папка не заменена"):
            paths.cases_root()
        self.assertFalse(custom.exists())
        self.assertFalse(self.default.exists())
        self.assertEqual(self.saved(), (str(custom),))

    def test_invalid_custom_file_keeps_original(self):
        custom = self.home / "existing-file"
        custom.write_bytes(b"fixture")
        self.set_root(str(custom))
        with self.assertRaises(paths.CasesRootUnavailable):
            paths.cases_root()
        self.assertFalse(self.default.exists())
        self.assertEqual(custom.read_bytes(), b"fixture")
        self.assertEqual(self.saved(), (str(custom),))

    def test_missing_db_never_created(self):
        self.db.unlink()
        with self.assertRaises(paths.CasesRootUnavailable):
            paths.cases_root()
        self.assertFalse(self.db.exists())
        self.assertFalse(self.default.exists())

    def test_unreadable_settings_never_falls_back(self):
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("DROP TABLE settings")
            con.commit()
        before = self.db.read_bytes()
        with self.assertRaises(paths.CasesRootUnavailable):
            paths.cases_root()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(self.default.exists())

    def test_no_setting_or_blank_means_real_default(self):
        self.assertEqual(paths.cases_root(), self.default)
        self.assertTrue(self.default.is_dir())
        self.set_root("")
        self.assertEqual(paths.cases_root(), self.default)
        self.assertEqual(self.saved(), ("",))

    def test_commercial_location_not_cached(self):
        old = self.home / "old"
        new = self.home / "new"
        old.mkdir()
        new.mkdir()
        self.set_root(str(old))
        self.assertEqual(paths.cases_root(), old)
        self.set_root(str(new))
        self.assertEqual(paths.cases_root(), new)
        new.rmdir()
        with self.assertRaises(paths.CasesRootUnavailable):
            paths.cases_root()
        self.assertFalse(self.default.exists())

    def test_monitor_folder_entrypoint_does_not_create_fallback(self):
        custom = self.home / "missing"
        self.set_root(str(custom))
        c = dict(id=1, number="12-34", uid="", client="Фиктивный", folder="")
        with self.assertRaises(paths.CasesRootUnavailable):
            case_folder(c)
        self.assertFalse(custom.exists())
        self.assertFalse(self.default.exists())

    def test_monitor_folder_entrypoint_existing_root(self):
        custom = self.home / "materials"
        custom.mkdir()
        self.set_root(str(custom))
        c = dict(id=1, number="12-34", uid="", client="Фиктивный", folder="")
        result = case_folder(c)
        self.assertTrue(result.is_relative_to(custom))
        self.assertTrue(result.is_dir())
        self.assertFalse(self.default.exists())

    def test_personal_legacy_fallback_unchanged(self):
        custom = self.home / "existing-file"
        custom.write_bytes(b"fixture")
        self.set_root(str(custom))
        with patch.object(product_scope, "commercial", return_value=False):
            self.assertEqual(paths.cases_root(), self.default)
        self.assertEqual(self.saved(), (str(custom),))

    def test_relative_or_malformed_explicit_setting_rejected(self):
        for value in ("relative", None):
            with self.subTest(value=value):
                self.set_root(value)
                with self.assertRaises(paths.CasesRootUnavailable):
                    paths.cases_root()
        self.assertFalse(self.default.exists())

    def test_settings_choice_validation_never_creates_directory(self):
        missing = self.home / "missing"
        with self.assertRaises(paths.CasesRootUnavailable):
            paths.configured_cases_directory(str(missing))
        self.assertFalse(missing.exists())
        self.assertEqual(paths.configured_cases_directory(str(self.home)), self.home)


if __name__ == "__main__":
    unittest.main()
