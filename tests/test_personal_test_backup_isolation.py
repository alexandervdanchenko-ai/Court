"""Offline regression: legacy backup/restore may not reach stable or TEST data in TEST."""
import sqlite3
import unittest
from pathlib import PureWindowsPath
from unittest.mock import MagicMock, Mock, patch
from courtmon import backup
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestBackupIsolation(unittest.TestCase):
    def test_test_denies_all_backup_restore_and_rotation_before_io(self):
        path, db = Mock(), Mock()
        calls = {
            "backup_dir": lambda: backup.backup_dir(db),
            "list_backups": lambda: backup.list_backups(path),
            "make_backup_explicit": lambda: backup.make_backup(path, path),
            "make_backup_default": lambda: backup.make_backup(path),
            "prune": lambda: backup.prune(path),
            "check_backup": lambda: backup.check_backup(path),
            "daily": lambda: backup.daily(db),
            "request_restore": lambda: backup.request_restore(path),
            "apply_pending_restore": backup.apply_pending_restore,
            "rotate_log": lambda: backup.rotate_log(path),
        }
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True), \
             patch.object(backup, "app_dir", side_effect=AssertionError), \
             patch.object(backup, "db_path", side_effect=AssertionError), \
             patch.object(backup, "Path", side_effect=AssertionError), \
             patch.object(backup.sqlite3, "connect", side_effect=AssertionError), \
             patch.object(backup.shutil, "copy2", side_effect=AssertionError):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
        self.assertEqual(path.mock_calls + db.mock_calls, [])

    def test_stable_rejects_reserved_root_before_copy_delete_or_restore_request(self):
        reserved = PureWindowsPath(r"C:\Synthetic\CourtMonitor-personal-test\data\court.db")
        folder, source = MagicMock(), MagicMock()
        folder.__str__.return_value = r"D:\Synthetic\regular"
        source.__str__.return_value = str(reserved)
        db = Mock()
        db.get_setting.return_value = str(reserved.parent)
        calls = {
            "backup_dir": lambda: backup.backup_dir(db),
            "list_backups": lambda: backup.list_backups(reserved.parent),
            "make_backup_source": lambda: backup.make_backup(folder, reserved),
            "make_backup_target": lambda: backup.make_backup(reserved.parent, "synthetic.db"),
            "prune": lambda: backup.prune(reserved.parent),
            "check_backup": lambda: backup.check_backup(reserved),
            "request_restore": lambda: backup.request_restore(reserved),
            "rotate_log": lambda: backup.rotate_log(source),
        }
        with patch.object(backup, "app_dir", side_effect=AssertionError), \
             patch.object(backup.sqlite3, "connect", side_effect=AssertionError):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
        folder.mkdir.assert_not_called()
        source.exists.assert_not_called()

    def test_cross_edition_pending_restore_marker_is_not_consumed(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        base = MagicMock()
        marker = base.__truediv__.return_value
        marker.__str__.return_value = r"D:\Synthetic\restore_pending.txt"
        marker.exists.return_value = True
        marker.read_text.return_value = r"D:\courtmonitor-personal-test\data\case.db"
        with patch.object(backup, "app_dir", return_value=base), \
             patch.object(backup, "db_path", side_effect=AssertionError), \
             patch.object(backup.sqlite3, "connect", side_effect=AssertionError), \
             patch.object(backup.shutil, "copy2", side_effect=AssertionError):
            self.assertIn("Восстановление не выполнено", backup.apply_pending_restore())
        marker.unlink.assert_not_called()

    def test_stable_sqlite_check_and_daily_default_remain_unchanged(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
        with patch.object(backup.sqlite3, "connect", return_value=con) as connect:
            self.assertEqual(backup.check_backup("synthetic.db"), "")
            connect.assert_called_once_with("file:synthetic.db?mode=ro", uri=True)
        db = Mock()
        db.get_setting.return_value = backup.datetime.now().strftime("%Y-%m-%d")
        with patch.object(backup, "make_backup", side_effect=AssertionError):
            self.assertIsNone(backup.daily(db))
        db.set_setting.assert_not_called()
        self.assertEqual(backup.KEEP, 14)
        self.assertEqual(backup.PREFIX, "court_monitor_")

if __name__ == "__main__":
    unittest.main()
