"""Offline regression: legacy updater cannot touch stable resources from TEST."""
import unittest
from unittest.mock import patch
from courtmon import personal_test_config, updater


class PersonalTestUpdaterTests(unittest.TestCase):
    def test_default_is_stable(self):
        self.assertIs(personal_test_config.PERSONAL_TEST_BUILD, False)
        updater._deny_personal_test_update()
        self.assertEqual(updater.ASSET, "CourtMonitor.exe")
        self.assertEqual(updater.PACKAGE_ASSET, "CourtMonitor-win64.zip")

    def test_test_entrypoints_deny_before_any_access(self):
        calls = {
            "latest": lambda: updater.latest(),
            "_refuse_rejected": lambda: updater._refuse_rejected('1', 1),
            "updates_dir": lambda: updater.updates_dir(),
            "_target": lambda: updater._target({}),
            "check_writable": lambda: updater.check_writable(),
            "download": lambda: updater.download({}),
            "launch_new": lambda: updater.launch_new(),
            "install_and_restart": lambda: updater.install_and_restart(None),
            "_install_package": lambda: updater._install_package(None),
            "_setting": lambda: updater._setting('gh_token',),
            "db_schema_check": lambda: updater.db_schema_check(None, {}),
            "backup_before_switch": lambda: updater.backup_before_switch(None, {}),
            "layout_ready": lambda: updater.layout_ready(None),
            "migrate_or_handover": lambda: updater.migrate_or_handover(),
            "_self_rejected": lambda: updater._self_rejected(None),
            "_migrate_worker": lambda: updater._migrate_worker(None, 0),
            "_migration_package": lambda: updater._migration_package('synthetic'),
            "migrate": lambda: updater.migrate(None),
            "retarget_external": lambda: updater.retarget_external(None),
            "retarget_claude": lambda: updater.retarget_claude(None),
            "retarget_shortcuts": lambda: updater.retarget_shortcuts(None),
            "_handover_state": lambda: updater._handover_state(None),
            "handover_allowed": lambda: updater.handover_allowed(None),
            "_handover_done": lambda: updater._handover_done(None),
            "handover": lambda: updater.handover(None),
            "remember_old_install": lambda: updater.remember_old_install(None),
            "_old_candidates": lambda: updater._old_candidates(None),
            "retire_old_installs": lambda: updater.retire_old_installs(None),
        }
        def forbidden(*args, **kwargs):
            raise AssertionError("Unexpected filesystem/process/log access")
        with patch.object(personal_test_config, "PERSONAL_TEST_BUILD", True), \
             patch.object(updater, "Path", side_effect=forbidden), \
             patch.object(updater, "versioned", side_effect=forbidden), \
             patch.object(updater, "is_frozen", side_effect=forbidden), \
             patch.object(updater, "_journal", side_effect=forbidden), \
             patch("builtins.open", side_effect=forbidden):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(updater.UpdateError):
                    call()
            self.assertIsNone(updater.cleanup_old())

    def test_stable_retarget_does_not_match_test_edition(self):
        root = r"C:\Users\Synthetic\AppData\Local\CourtMonitor"
        self.assertTrue(updater._is_old_exe(r'"D:\Old\CourtMonitor.exe" --minimized', root))
        self.assertFalse(updater._is_old_exe(r'"C:\Users\Synthetic\AppData\Local\CourtMonitor\CourtMonitorLauncher.exe"', root))
        for command in (
            r'"D:\Test\CourtMonitorPersonalTest.exe" --minimized',
            r'"D:\Test\CourtMonitorPersonalTest-1.exe"',
            r'"D:\COURTMONITOR-PERSONAL-TEST\app\CourtMonitor.exe"',
            r'"D:/courtmonitor-personal-test/app/CourtMonitor.exe"',
        ):
            with self.subTest(command=command):
                self.assertFalse(updater._is_old_exe(command, root))

    def test_shortcut_filter_has_both_exclusions(self):
        # Native COM execution is deliberately not part of this source-only gate.
        self.assertIn("CourtMonitorPersonalTest*", updater._SHORTCUTS_PS)
        self.assertIn("\\courtmonitor-personal-test\\", updater._SHORTCUTS_PS)


if __name__ == "__main__":
    unittest.main()
