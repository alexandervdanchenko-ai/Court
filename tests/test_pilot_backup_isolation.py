"""Local pilot backups stay inside the pilot and cannot restore outside data."""
import ast
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from courtmon import backup, build_config, maintenance, pilot_integrations


class PilotBackupTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.home = self.root / "pilot"
        self.home.mkdir()
        self.database = self.home / "court_monitor.db"
        self.enterContext(patch.object(build_config, "LOCAL_PILOT_BUILD", True))
        self.enterContext(patch.object(backup, "app_dir", return_value=self.home))
        self.enterContext(patch.object(backup, "db_path", return_value=self.database))

    def test_restore_ui_rejects_before_importing_picker(self):
        # Exercise the actual method bodies without requiring a display or Qt.
        source = (Path(__file__).resolve().parents[1] / "courtmon/ui_settings.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "SettingsTab")
        message = Mock()
        ns = {"pilot_active": pilot_integrations.active, "pilot_notice": pilot_integrations.notice,
              "QMessageBox": message}
        for name in ("restore_backup", "browse_backup_dir"):
            method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)
            exec(compile(ast.Module(body=[method], type_ignores=[]), "<actual settings method>", "exec"), ns)
            ns[name](object())
        self.assertEqual(message.information.call_count, 2)
        for args in message.information.call_args_list:
            self.assertIn("Имитация", args.args[2])

    def test_restore_backend_denied_before_source_marker_or_maintenance_gate(self):
        with patch.object(backup, "_connect_existing", side_effect=AssertionError("source read")), \
             patch.object(backup, "app_dir", side_effect=AssertionError("marker read")), \
             patch.object(backup, "_write_marker", side_effect=AssertionError("marker write")), \
             patch.object(maintenance, "require", side_effect=AssertionError("maintenance gate")):
            self.assertIn("Имитация", backup.check_backup(object()))
            with self.assertRaisesRegex(RuntimeError, "Имитация"):
                backup.request_restore(object())
            self.assertIn("Имитация", backup.apply_pending_restore(expected_source=object()))
            with self.assertRaisesRegex(maintenance.MaintenanceBusy, "Имитация"):
                maintenance.stage_restore(object(), object(), object())

    def test_only_own_backup_root_and_source_can_be_used(self):
        outside = self.root / "external"
        outside.mkdir()
        external_file = outside / "court_monitor.db"
        db = Mock()
        db.get_setting.return_value = str(outside)
        local = backup.backup_dir(db)
        self.assertEqual(local, self.home / "Резервные копии")
        db.get_setting.assert_not_called()
        with patch.object(backup, "_connect_existing", side_effect=AssertionError("external read")):
            with self.assertRaises(OSError):
                backup.make_backup(outside, self.database)
            with self.assertRaises(OSError):
                backup.make_backup(local, external_file)
            with self.assertRaises(OSError):
                backup.list_backups(outside)
            with self.assertRaises(OSError):
                backup.prune(outside)
        self.assertFalse(external_file.exists())

    def test_local_creation_preserved(self):
        # Real SQLite copy; schema validation stubbed for a minimal synthetic DB.
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute("CREATE TABLE sample(value TEXT)")
            con.execute("INSERT INTO sample VALUES('synthetic only')")
        folder = backup.backup_dir()
        with patch.object(backup, "_validate"):
            created = backup.make_backup(folder, self.database)
        self.assertEqual(created.parent, folder)
        with closing(sqlite3.connect(created)) as check, check:
            self.assertEqual(check.execute("SELECT value FROM sample").fetchone()[0], "synthetic only")

    def test_backup_root_redirect_rejected(self):
        outside = self.root / "external"
        outside.mkdir()
        link = self.home / "Резервные копии"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("directory symlinks unavailable")
        with self.assertRaises(OSError):
            backup.backup_dir()
        self.assertEqual(list(outside.iterdir()), [])

    def test_stable_backup_selection_unchanged(self):
        outside = self.root / "stable-backups"
        db = Mock()
        db.get_setting.return_value = str(outside)
        with patch.object(build_config, "LOCAL_PILOT_BUILD", False):
            self.assertEqual(backup.backup_dir(db), outside)
            self.assertTrue(outside.is_dir())
