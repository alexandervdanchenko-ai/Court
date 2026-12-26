"""Offline guide contract; browser/Qt actions are stubbed except a local button click."""
import ast
import hashlib
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

from courtmon import offline_help as H

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "courtmon" / "help_ru.html"


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.asset = self.root / "help_ru.html"
        self.asset.write_bytes(ASSET.read_bytes())
        self.patch = patch.object(H, "__file__", str(self.root / "offline_help.py"))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_exact_asset(self):
        self.assertEqual(H.bundled_guide_path(), self.asset.resolve())
        self.assertEqual(hashlib.sha256(self.asset.read_bytes()).hexdigest(), H._SHA256)

    def test_missing_asset(self):
        self.asset.unlink()
        self.assertIsNone(H.bundled_guide_path())

    def test_modified_asset_same_length(self):
        original = self.asset.read_bytes()
        self.asset.write_bytes(b"X" + original[1:])
        self.assertIsNone(H.bundled_guide_path())

    def test_directory_is_rejected(self):
        self.asset.unlink()
        self.asset.mkdir()
        self.assertIsNone(H.bundled_guide_path())

    def test_symlink_is_rejected(self):
        other = self.root / "other.html"
        self.asset.rename(other)
        try:
            self.asset.symlink_to(other)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation unavailable")
        self.assertIsNone(H.bundled_guide_path())

    def qt_stub(self, accepted):
        parent = types.ModuleType("PySide6")
        core = types.ModuleType("PySide6.QtCore")
        gui = types.ModuleType("PySide6.QtGui")
        widgets = types.ModuleType("PySide6.QtWidgets")
        core.QUrl = types.SimpleNamespace(fromLocalFile=Mock(side_effect=lambda path: ("local", path)))
        gui.QDesktopServices = types.SimpleNamespace(openUrl=Mock(return_value=accepted))
        widgets.QMessageBox = types.SimpleNamespace(information=Mock())
        modules = {"PySide6": parent, "PySide6.QtCore": core, "PySide6.QtGui": gui,
                   "PySide6.QtWidgets": widgets}
        return patch.dict(sys.modules, modules), core, gui, widgets

    def test_explicit_local_open_only(self):
        ctx, core, gui, widgets = self.qt_stub(True)
        with ctx:
            self.assertTrue(H.open_user_guide())
        core.QUrl.fromLocalFile.assert_called_once_with(str(self.asset.resolve()))
        gui.QDesktopServices.openUrl.assert_called_once_with(("local", str(self.asset.resolve())))
        widgets.QMessageBox.information.assert_not_called()

    def test_missing_asset_explains_without_browser(self):
        self.asset.unlink()
        ctx, core, gui, widgets = self.qt_stub(True)
        with ctx:
            self.assertFalse(H.open_user_guide())
        core.QUrl.fromLocalFile.assert_not_called()
        gui.QDesktopServices.openUrl.assert_not_called()
        widgets.QMessageBox.information.assert_called_once()

    def test_browser_refusal_explains(self):
        ctx, core, gui, widgets = self.qt_stub(False)
        with ctx:
            self.assertFalse(H.open_user_guide())
        gui.QDesktopServices.openUrl.assert_called_once()
        widgets.QMessageBox.information.assert_called_once()

    def test_native_button_does_not_open_until_clicked(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("Native Qt unavailable")
        app = QApplication.instance() or QApplication([])
        with patch.object(H, "open_user_guide") as action:
            button = H.user_guide_button()
            self.assertEqual(button.text(), "Руководство пользователя")
            action.assert_not_called()
            button.click()
            action.assert_called_once_with(None)

    def test_exact_packager_includes_fixed_asset(self):
        src = ROOT / "tools" / "packaging" / "synthetic_commercial_build.py"
        tree = ast.parse(src.read_text(encoding="utf-8"))
        func = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "pyinstaller_args")
        ns = {}
        exec(compile(ast.Module(body=[func], type_ignores=[]), str(src), "exec"), ns)
        args = ns["pyinstaller_args"]("synthetic-v")
        dest = "courtmon/help_ru.html;courtmon"
        self.assertEqual(args.count(dest), 1)
        self.assertEqual(args[args.index(dest)-1], "--add-data")

    def test_commercial_settings_explicit_button(self):
        src = ROOT / "courtmon" / "ui_settings.py"
        tree = ast.parse(src.read_text(encoding="utf-8"))
        candidates = [n for n in ast.walk(tree) if isinstance(n, ast.If)
                      and ast.unparse(n.test) == "LIC.COMMERCIAL_BUILD"
                      and "user_guide_button" in ast.unparse(n)]
        self.assertEqual(len(candidates), 1)
        self.assertIn('self._pages[\'look\'].addWidget(help_button', ast.unparse(candidates[0]))
        self.assertNotIn("open_user_guide(", ast.unparse(candidates[0]))


if __name__ == "__main__":
    unittest.main()
