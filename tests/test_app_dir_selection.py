"""Synthetic paths only. No real Qt, server, SQLite, account or profile."""
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from courtmon import paths, build_config

ENTRY = Path(__file__).resolve().parents[1] / "main.py"


class AppDirSelectionTests(unittest.TestCase):
    def test_mac_edition_and_db_guard(self):
        for commercial, name in ((True, "commercial"), (False, "personal")):
            with (self.subTest(name=name), patch.object(sys, "platform", "darwin"),
                  patch.object(sys, "argv", ["main.py"]),
                  patch.object(build_config, "COMMERCIAL_BUILD", commercial),
                  patch.dict(os.environ, {"COURTMON_HOME": "/bad", "COURTMON_COMMERCIAL_HOME": "/bad"}),
                  patch.object(paths, "_mac_identity", return_value=("arm64", "/Users/fixture")),
                  patch.object(paths, "_legacy_app_dir", side_effect=AssertionError),
                  patch.object(Path, "mkdir", side_effect=AssertionError),
                  patch.object(paths, "_pointer_path", side_effect=AssertionError)):
                expected = Path("/Users/fixture/Library/Application Support/CourtMonitor-" + name)
                self.assertEqual(paths.select_app_dir(), expected)
                with self.assertRaises(paths.ProfilePathError):
                    paths.db_path()

    def test_mac_no_fallback_or_live_profile_in_special_modes(self):
        for args in (["--smoke-exit"], ["--demo"], ["--smoke-exit", "--demo"]):
            with (self.subTest(args=args), patch.object(sys, "platform", "darwin"),
                  patch.object(sys, "argv", ["main.py", *args]),
                  patch.object(paths, "_mac_identity", side_effect=AssertionError),
                  patch.object(paths, "_legacy_app_dir", side_effect=AssertionError),
                  self.assertRaises(paths.ProfilePathError)):
                paths.app_dir()

    def test_invalid_mac_account_never_uses_legacy(self):
        for identity in (("arm64", "/Users/Shared"), ("x86_64", "/Users/fixture")):
            with (self.subTest(identity=identity), patch.object(sys, "platform", "darwin"),
                  patch.object(sys, "argv", ["main.py"]),
                  patch.object(paths, "_mac_identity", return_value=identity),
                  patch.object(paths, "_legacy_app_dir", side_effect=AssertionError),
                  self.assertRaises(paths.ProfilePathError)):
                paths.app_dir()

    def test_legacy_override_pointer_and_default(self):
        for platform in ("linux", "win32"):
            for commercial in (True, False):
                for source in ("override", "pointer", "default"):
                    env = "COURTMON_COMMERCIAL_HOME" if commercial else "COURTMON_HOME"
                    folder = "Мониторинг дел (CourtMonitor Commercial)" if commercial else "Мониторинг дел"
                    selected = Path("selected") if source == "pointer" else None
                    target = Path("override") if source == "override" else selected or Path("docs") / folder
                    move = ModuleType("courtmon.datamove")
                    move.custom_home = Mock(return_value=selected)
                    move.pointer_file = Mock(return_value=Path("pointer"))
                    with (self.subTest(platform=platform, commercial=commercial, source=source),
                          patch.object(sys, "platform", platform),
                          patch.object(build_config, "COMMERCIAL_BUILD", commercial),
                          patch.dict(os.environ, {env: "override"} if source == "override" else {}, clear=True),
                          patch.dict(sys.modules, {"courtmon.datamove": move}),
                          patch.object(paths, "_pointer_path", return_value=selected) as pointer,
                          patch.object(paths, "documents_dir", return_value=Path("docs")),
                          patch.object(paths, "validate_commercial_home", side_effect=lambda p: p) as validate,
                          patch.object(Path, "mkdir", autospec=True) as mkdir):
                        self.assertEqual(paths.db_path(), target / "court_monitor.db")
                        mkdir.assert_called_once_with(target, parents=True, exist_ok=True)
                        if commercial:
                            validate.assert_called_once_with(target)
                        else:
                            validate.assert_not_called()
                        if commercial and source != "override":
                            pointer.assert_called_once_with(Path("pointer"), strict=True)
                        else:
                            pointer.assert_not_called()

    def test_legacy_rejection_precedes_mkdir(self):
        with (patch.object(sys, "platform", "linux"),
              patch.object(build_config, "COMMERCIAL_BUILD", True),
              patch.dict(os.environ, {"COURTMON_COMMERCIAL_HOME": "/never-created"}),
              patch.object(paths, "validate_commercial_home", side_effect=paths.ProfilePathError),
              patch.object(Path, "mkdir", side_effect=AssertionError),
              self.assertRaises(paths.ProfilePathError)):
            paths.app_dir()

    @unittest.skipUnless(sys.platform == "linux", "temporary Linux workspace")
    def test_personal_override_creates_only_temporary_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "isolated"
            with (patch.object(build_config, "COMMERCIAL_BUILD", False),
                  patch.dict(os.environ, {"COURTMON_HOME": str(root)}, clear=True)):
                self.assertEqual(paths.select_app_dir(), root)
                self.assertFalse(root.exists())
                self.assertEqual(paths.db_path(), root / "court_monitor.db")
                self.assertEqual(list(root.iterdir()), [])

    def test_entry_stops_before_locks_and_demo_stays_profile_free(self):
        import courtmon
        for args in ([], ["--smoke-exit"], ["--demo"], ["--demo", "--smoke-exit"]):
            layout, demo = Mock(), Mock(DEFAULT_PORT=8181)
            with (self.subTest(args=args), patch.object(sys, "platform", "darwin"),
                  patch.object(sys, "argv", ["main.py", *args]),
                  patch.dict(os.environ, {"COURTMON_COMMERCIAL_HOME": "/bad", "COURTMON_HOME": "/bad"}),
                  patch.object(courtmon, "layout", layout, create=True),
                  patch.object(courtmon, "webdemo", demo, create=True),
                  patch.object(paths, "app_dir", side_effect=AssertionError),
                  patch.dict(sys.modules, {"PySide6": None}),
                  self.assertRaises(SystemExit) as status):
                runpy.run_path(str(ENTRY), run_name="__main__")
            layout.hold_version.assert_not_called()
            self.assertEqual(status.exception.code, 2)
            demo.serve.assert_not_called()

    def test_darwin_rejects_before_any_application_import_or_file_open(self):
        import builtins
        import io
        from contextlib import redirect_stderr, redirect_stdout

        code = compile(ENTRY.read_bytes(), str(ENTRY), "exec")
        plan = "--macos-profile-plan"
        flags = ("--verify-commercial-setup", "--after-install", "--before-uninstall",
                 "--mcp", "--mcp-consultant", "--mcp-flash", "--mcp-future", "--demo",
                 "--smoke-exit", "--unknown")
        cases = [(), (plan, plan), ("--demo", "8181"), ("--after-install", "--mcp")]
        for flag in flags:
            cases.extend([(flag,), (flag, plan), (plan, flag)])
        for args in cases:
            imported = Mock(return_value=sys)
            opened = Mock(side_effect=AssertionError("unexpected file open"))
            namespace = dict(vars(builtins), __import__=imported, open=opened)
            with self.subTest(args=args):
                with (patch.object(sys, "platform", "darwin"),
                      patch.object(sys, "argv", ["main.py", *args]),
                      redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as output,
                      self.assertRaises(SystemExit) as status):
                    exec(code, {"__name__": "__main__", "__builtins__": namespace})
                self.assertEqual(status.exception.code, 2)
                self.assertEqual(output.getvalue(), "")
                self.assertEqual([call.args[0] for call in imported.call_args_list], ["sys"])
                opened.assert_not_called()

    def test_non_mac_demo_keeps_version_lock_and_port(self):
        import courtmon
        for platform in ("win32", "linux"):
            layout, demo = Mock(), Mock()
            with (self.subTest(platform=platform), patch.object(sys, "platform", platform),
                  patch.object(sys, "argv", ["main.py", "--demo", "8181"]),
                  patch.object(courtmon, "layout", layout, create=True),
                  patch.object(courtmon, "webdemo", demo, create=True),
                  self.assertRaises(SystemExit) as status):
                runpy.run_path(str(ENTRY), run_name="__main__")
            self.assertEqual(status.exception.code, 0)
            layout.hold_version.assert_called_once_with()
            demo.serve.assert_called_once_with(port=8181)
