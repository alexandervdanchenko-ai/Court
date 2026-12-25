"""Offline ordinary Mac selection and unsupported action tests (no Qt/launch)."""
import ast
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cm_ext_browser", ROOT / "courtmon/browser.py")
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)
SETTINGS = ast.parse((ROOT / "courtmon/ui_settings.py").read_text(encoding="utf-8"))
IPHONE = ast.parse((ROOT / "courtmon/ui_iphone.py").read_text(encoding="utf-8"))


def method(tree, name):
    return next(x for x in ast.walk(tree) if isinstance(x, ast.FunctionDef) and x.name == name)


def compile_nodes(nodes, env):
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])),
                 "<exact source AST>", "exec"), env)
    return env


class FakeDB:
    def __init__(self, path): self.path = path
    def get_setting(self, k, default=""):
        return {"browser": "custom", "browser_path": self.path}.get(k, default)


class BrowserCustomTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX mode fixtures")
    def test_darwin_accepts_absolute_executable_not_app_bundle(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(browser.sys, "platform", "darwin"):
            bundle = Path(tmp) / "Example.app"
            bundle.mkdir()
            path = bundle / "executable"
            path.write_bytes(b"synthetic fixture only")
            path.chmod(0o700)
            self.assertEqual(browser.resolve(FakeDB(str(path))), (str(path), str(path)))
            self.assertEqual(browser.resolve(FakeDB(str(bundle)))[0], None)
            path.chmod(0o600)
            self.assertIsNone(browser.resolve(FakeDB(str(path)))[0])

    def test_missing_empty_relative_rejected(self):
        with mock.patch.object(browser.sys, "platform", "darwin"), \
             mock.patch.object(browser.os, "access", return_value=True) as access:
            for path in ("", "relative-executable", "/nonexistent/cm-test"):
                self.assertIsNone(browser.resolve(FakeDB(path))[0])
            access.assert_not_called()

    def test_windows_legacy_custom_exists_check_preserved(self):
        with mock.patch.object(browser.sys, "platform", "win32"), \
             mock.patch.object(browser.Path, "exists", return_value=True), \
             mock.patch.object(browser.os, "access", side_effect=AssertionError):
            self.assertEqual(browser.resolve(FakeDB("C:/Legacy.exe")), ("C:/Legacy.exe", "C:/Legacy.exe"))


class UIActionTests(unittest.TestCase):
    def setUp(self):
        self.plat = types.SimpleNamespace(platform="darwin")
        self.msg = mock.Mock()
        self.env = {"sys": self.plat, "QMessageBox": self.msg}

    def test_darwin_picker_not_exe_filter(self):
        env = compile_nodes([method(SETTINGS, "browse_browser")], self.env)
        dialog = mock.Mock()
        dialog.DontUseNativeDialog = 123
        dialog.getOpenFileName.return_value = ("/synthetic/Contents/MacOS/browser", "")
        fakeqt = types.ModuleType("PySide6.QtWidgets")
        fakeqt.QFileDialog = dialog
        fakepkg = types.ModuleType("PySide6")
        fakepkg.__path__ = []
        ui = types.SimpleNamespace(browser_path=mock.Mock(), browser=mock.Mock())
        with mock.patch.dict(sys.modules, {"PySide6": fakepkg, "PySide6.QtWidgets": fakeqt}):
            env["browse_browser"](ui)
            self.assertEqual(dialog.getOpenFileName.call_args.kwargs, {"options": 123})
            self.assertEqual(dialog.getOpenFileName.call_args.args[-1], "Все файлы (*)")
            ui.browser_path.setText.assert_called_once_with("/synthetic/Contents/MacOS/browser")
            self.plat.platform = "win32"
            env["browse_browser"](ui)
            self.assertEqual(dialog.getOpenFileName.call_args.kwargs, {})
            self.assertEqual(dialog.getOpenFileName.call_args.args[-1], "Программы (*.exe)")

    def test_nonwindows_settings_guard_before_token_or_import(self):
        class Forbidden:
            def __getattr__(self, key):
                raise AssertionError("accessed forbidden UI/db: " + key)
        env = compile_nodes([method(SETTINGS, "install_iphone")], self.env)
        env["install_iphone"](Forbidden())
        self.msg.information.assert_called_once()

    def test_nonwindows_public_dialog_guard_before_import(self):
        env = compile_nodes([method(IPHONE, "install_on_iphone")], self.env)
        env["install_on_iphone"](object(), object())
        self.msg.information.assert_called_once()

    def test_direct_dialog_start_no_loader_on_nonwindows(self):
        ui = types.SimpleNamespace(go=mock.Mock(), state=mock.Mock(), loader=mock.Mock())
        env = compile_nodes([method(IPHONE, "start")], self.env)
        env["start"](ui)
        ui.state.setText.assert_called_once()
        ui.go.setEnabled.assert_called_once_with(False)
        ui.loader.run.assert_not_called()

    def test_button_guard_only_windows_tooltip(self):
        guards = [n for n in ast.walk(SETTINGS) if isinstance(n, ast.If)
                  and any(isinstance(x, ast.Name) and x.id == "b_ipa"
                          for stmt in n.orelse for x in ast.walk(stmt))]
        self.assertEqual(len(guards), 1)
        obj = mock.Mock()
        env = dict(self.env, b_ipa=obj)
        compile_nodes(guards, env)
        obj.setEnabled.assert_called_once_with(False)
        obj.reset_mock()
        self.plat.platform = "win32"
        compile_nodes(guards, env)
        obj.setEnabled.assert_not_called()
        self.assertIn("xtool", obj.setToolTip.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
