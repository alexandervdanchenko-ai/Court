"""First isolated PERSONAL TEST consumer block, synthetic source-only tests."""
import importlib
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from courtmon import appctl, datamove, layout, paths, personal_test_config as CONFIG, personal_test_scope as S
from tools import personal_test_preflight as G

SID = "S-1-5-21-100-200-300-1001"

class PersonalTestScopeTests(unittest.TestCase):
    def test_default_stable_behavior_cannot_be_changed_by_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "local"; stable = root / "stable"
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local), "COURTMON_HOME": str(stable),
                                         "PERSONAL_TEST_BUILD": "1", "COURTMON_PERSONAL_TEST": "1"}):
                self.assertFalse(S.enabled())
                S.assert_bootstrap_allowed()
                self.assertEqual(local / "CourtMonitor", layout.default_root())
                self.assertEqual(local / "CourtMonitor", datamove.config_dir())
                self.assertEqual(stable, paths.app_dir())
                self.assertEqual(stable / "court_monitor.db", paths.db_path())
                self.assertEqual("CourtMonitor-1-b1.exe", layout.exe_name("1-b1"))
                self.assertEqual("CourtMonitor.exe", layout.LAUNCHER_NAME)
                self.assertTrue(appctl.PIPE_NAME.startswith("CourtMonitor-"))
                self.assertFalse(appctl.PIPE_NAME.startswith(S.TEST_NAMESPACE))
                self.assertFalse((local / S.TEST_DIRECTORY).exists())

    def test_scope_identity_matches_preflight_contract(self):
        p = S.proposed_identity(r"C:\Users\Synthetic\AppData\Local", SID)
        expected = G.proposed_identity(r"C:\Users\Synthetic\AppData\Local", SID)
        for key in p.__dataclass_fields__:
            self.assertEqual(getattr(expected,key), getattr(p,key))
        self.assertNotEqual(S.proposed_identity(r"C:\Users\Synthetic\AppData\Local", "S-1-5-21-1-2-3-4").ipc_name,p.ipc_name)

    def test_enabled_paths_ignore_stable_home_and_database_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stable = root / "stable"; stable.mkdir()
            marker = stable / "home.txt"; marker.write_text("fixture untouched")
            local = root / "local"
            data = local / S.TEST_DIRECTORY / "data"; app = local / S.TEST_DIRECTORY / "app"
            cases = data / "Дела"
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True), \
                 patch.object(S,"test_data_root",return_value=data), \
                 patch.object(S,"test_install_root",return_value=app), \
                 patch.object(S,"test_cases_root",return_value=cases), \
                 patch.dict(os.environ,{"LOCALAPPDATA": str(local), "COURTMON_HOME": str(stable)}):
                self.assertEqual(app, layout.default_root())
                self.assertEqual(app / S.TEST_LAUNCHER, layout.launcher_path())
                self.assertEqual(data, datamove.config_dir())
                self.assertEqual(data, datamove.custom_home())
                self.assertEqual(data, paths.documents_dir())
                self.assertEqual(data, paths.app_dir())
                self.assertEqual(data / "court_monitor.db", paths.db_path())
                self.assertEqual(cases, paths.cases_root())
                self.assertTrue(cases.is_dir())
                self.assertEqual("fixture untouched", marker.read_text())
                self.assertFalse((stable / "court_monitor.db").exists())
                self.assertFalse((local / "CourtMonitor").exists())
                self.assertEqual("CourtMonitorPersonalTest-1-b1.exe", layout.exe_name("1-b1"))
                self.assertEqual("1-b1", layout.parse_pointer(layout.pointer_text("1-b1")))
                self.assertIsNone(layout.parse_pointer(r"versions\1-b1\CourtMonitor-1-b1.exe"))
                self.assertIsNone(layout.version_root(local / "CourtMonitor" / "versions" / "1-b1" / "CourtMonitor-1-b1.exe"))
                self.assertEqual(app, layout.version_root(app / "versions" / "1-b1" / layout.exe_name("1-b1")))
                self.assertIsNone(layout.version_root(app / "versions" / "1-b1" / "CourtMonitor-1-b1.exe"))
                with self.assertRaises(S.PersonalTestScopeError):
                    layout.external_path()

    def test_datamove_does_not_read_or_consume_pending_plan(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(CONFIG,"PERSONAL_TEST_BUILD",True):
            root=Path(tmp); data=root / "data"; data.mkdir()
            old=root / "stable"; old.mkdir(); target=root / "new"
            with patch.object(S,"test_data_root",return_value=data):
                plan=datamove.plan_file()
                plan.write_text('{"from":"synthetic","to":"synthetic"}')
                initial=plan.read_bytes()
                self.assertEqual("", datamove.apply_pending())
                self.assertEqual(initial, plan.read_bytes())
                self.assertIn("отключён",datamove.check_target(old,target))
                for operation in (lambda: datamove.schedule(old,target),
                                  lambda: datamove.rewrite_paths(old/"court_monitor.db",old,target),
                                  datamove.other_processes):
                    with self.assertRaises(S.PersonalTestScopeError):
                        operation()
                self.assertFalse((old/"court_monitor.db").exists())
                self.assertFalse(target.exists())

    def test_test_ipc_namespace_and_transport_denied_before_use(self):
        original=appctl.PIPE_NAME
        try:
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True), \
                 patch.object(S,"test_ipc_name",return_value=S.TEST_NAMESPACE+"-fixture"):
                importlib.reload(appctl)
                self.assertEqual(S.TEST_NAMESPACE+"-fixture",appctl.PIPE_NAME)
                for operation in (lambda: appctl.send("status"),appctl.processes,appctl.browser_status,
                                  appctl.status,appctl.start,lambda:appctl.command("restart"),appctl.rollback):
                    with self.assertRaises(S.PersonalTestScopeError):
                        operation()
        finally:
            importlib.reload(appctl)
        self.assertEqual(original,appctl.PIPE_NAME)

    def test_bootstrap_refuses_before_layout_or_external_hook(self):
        with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True), patch.object(layout,"hold_version") as hold:
            with self.assertRaises(SystemExit) as exc:
                runpy.run_path(str(Path(__file__).resolve().parents[1] / "main.py"),run_name="__main__")
            hold.assert_not_called()
            self.assertIn("изоляция не завершена", str(exc.exception))

    def test_no_native_fallback_and_reparse_rejected(self):
        with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True), \
             patch.object(S,"_windows_localappdata",side_effect=S.PersonalTestScopeError("fixture")):
            S._identity.cache_clear()
            with self.assertRaises(S.PersonalTestScopeError):
                S.identity()
            S._identity.cache_clear()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); target=root/"target";target.mkdir(); alias=root/"alias"
            try:
                alias.symlink_to(target,target_is_directory=True)
            except (OSError,NotImplementedError):
                self.skipTest("symlink unsupported")
            with self.assertRaises(S.PersonalTestScopeError):
                S._reject_reparse(alias/"child")
        with patch.object(CONFIG,"PERSONAL_TEST_BUILD","1"):
            with self.assertRaises(S.PersonalTestScopeError):
                S.enabled()

if __name__=="__main__":
    unittest.main()
