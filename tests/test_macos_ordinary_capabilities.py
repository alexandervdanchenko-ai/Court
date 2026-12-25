"""Offline discovery + settings capability checks; no Qt/browser/registry launch."""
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
spec = importlib.util.spec_from_file_location("cm_portable_browser", ROOT / "courtmon/browser.py")
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)
UI = ast.parse((ROOT / "courtmon/ui_settings.py").read_text(encoding="utf-8"))


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "Applications"
        self.root.mkdir()

    def fixture(self, kind, mode=0o700):
        bundle, binary = browser._DARWIN_BUNDLES[kind]
        p = self.root / bundle / "Contents" / "MacOS" / binary
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"fixture, not an actual executable")
        p.chmod(mode)
        return p

    @unittest.skipIf(os.name == "nt", "POSIX mode fixtures")
    def test_known_paths(self):
        for kind in ("chrome", "edge", "firefox"):
            with self.subTest(kind=kind):
                path = self.fixture(kind)
                self.assertEqual(browser._find_darwin(kind, self.root), str(path))

    def test_missing_and_unknown(self):
        for kind in ("chrome", "ego", "yandex", "system", "custom", "../chrome"):
            self.assertIsNone(browser._find_darwin(kind, self.root))

    @unittest.skipIf(os.name == "nt", "POSIX mode fixtures")
    def test_nonexecutable_and_directory(self):
        path = self.fixture("chrome", 0o600)
        self.assertIsNone(browser._find_darwin("chrome", self.root))
        path.unlink()
        path.mkdir()
        self.assertIsNone(browser._find_darwin("chrome", self.root))

    @unittest.skipIf(os.name == "nt", "POSIX symlink fixture")
    def test_aliases_refused(self):
        path = self.fixture("chrome")
        target = self.root.parent / "outside"
        target.write_bytes(b"fake")
        target.chmod(0o700)
        path.unlink()
        path.symlink_to(target)
        self.assertIsNone(browser._find_darwin("chrome", self.root))
        path.unlink()
        path.write_text("fake")
        path.chmod(0o700)
        link = self.root.parent / "alias"
        link.symlink_to(self.root, target_is_directory=True)
        self.assertIsNone(browser._find_darwin("chrome", link))

    def test_darwin_dispatch_no_registry_or_path(self):
        with mock.patch.object(browser.sys, "platform", "darwin"), \
             mock.patch.object(browser, "_find_darwin", return_value="/synthetic/browser") as find, \
             mock.patch.object(browser, "_from_registry", side_effect=AssertionError), \
             mock.patch.object(browser, "_candidates", side_effect=AssertionError), \
             mock.patch.object(browser.shutil, "which", side_effect=AssertionError):
            self.assertEqual(browser.find("chrome"), "/synthetic/browser")
            find.assert_called_once_with("chrome")

    def test_windows_legacy_order(self):
        with mock.patch.object(browser.sys, "platform", "win32"), \
             mock.patch.object(browser, "_find_darwin", side_effect=AssertionError), \
             mock.patch.object(browser, "_from_registry", return_value="C:/registry/chrome.exe") as reg, \
             mock.patch.object(browser, "_candidates", side_effect=AssertionError):
            self.assertEqual(browser.find("chrome"), "C:/registry/chrome.exe")
            reg.assert_called_once_with("chrome.exe")
        with mock.patch.object(browser.sys, "platform", "win32"), \
             mock.patch.object(browser, "_from_registry", return_value=None), \
             mock.patch.object(browser, "_candidates", return_value=[]), \
             mock.patch.object(browser.shutil, "which", return_value=None) as path:
            self.assertIsNone(browser.find("ego"))
            path.assert_not_called()
            self.assertIsNone(browser.find("chrome"))
            path.assert_called_once_with("google-chrome")


class Field:
    def __init__(self, value=None):
        self.value = value
        self.enabled = True
        self.text = ""
        self.checked = False
    def currentData(self): return self.value
    def setText(self, text): self.text = text
    def setEnabled(self, b): self.enabled = b
    def setChecked(self, b): self.checked = b
    def isChecked(self): return self.checked


def method(name):
    return next(x for x in ast.walk(UI) if isinstance(x, ast.FunctionDef) and x.name == name)


def compile_nodes(nodes, namespace):
    mod = ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))
    exec(compile(mod, "<exact UI AST>", "exec"), namespace)
    return namespace


class UIStatusTests(unittest.TestCase):
    def setUp(self):
        self.platform = types.SimpleNamespace(platform="darwin")
        self.pkg = types.ModuleType("cm_ui_fixture")
        self.pkg.__path__ = []
        self.pkg.browser = browser
        self.pkg.consultant = types.SimpleNamespace(
            settings=lambda _: types.SimpleNamespace(proto_dir="synthetic"),
            proto_state=lambda _: "test")
        patch = mock.patch.dict(sys.modules, {"cm_ui_fixture": self.pkg})
        patch.start()
        self.addCleanup(patch.stop)
        self.env = {"sys": self.platform, "__package__": "cm_ui_fixture"}

    def test_browser_status_default_mac(self):
        f = compile_nodes([method("_browser_info")], self.env)["_browser_info"]
        self_ui = types.SimpleNamespace(browser=Field("edge"),
                                        browser_path=Field(), browser_info=Field())
        with mock.patch.object(browser, "find", return_value=None):
            f(self_ui)
        self.assertIn("macOS по умолчанию", self_ui.browser_info.text)
        self.assertFalse(self_ui.browser_path.enabled)

    def test_ego_fallback_actual_text(self):
        f = compile_nodes([method("_browser_info")], self.env)["_browser_info"]
        self_ui = types.SimpleNamespace(browser=Field("ego"),
                                        browser_path=Field(), browser_info=Field())
        with mock.patch.object(browser, "find", side_effect=[None, "/synthetic/chrome"]):
            f(self_ui)
        self.assertIn("Google Chrome: /synthetic/chrome", self_ui.browser_info.text)

    def test_windows_status_unchanged(self):
        self.platform.platform = "win32"
        f = compile_nodes([method("_browser_info")], self.env)["_browser_info"]
        self_ui = types.SimpleNamespace(browser=Field("edge"),
                                        browser_path=Field(), browser_info=Field())
        with mock.patch.object(browser, "find", return_value=None):
            f(self_ui)
        self.assertIn("Windows по умолчанию", self_ui.browser_info.text)

    def test_flash_status_and_action_unavailable(self):
        f = compile_nodes([method("_cons_state"), method("kplus_test")], self.env)
        self_ui = types.SimpleNamespace(db=object(), cons_proto=Field(), kplus_state=Field())
        f["_cons_state"](self_ui)
        self.assertIn("только в Windows", self_ui.kplus_state.text)
        f["kplus_test"](self_ui)  # early return before Qt / credentials / helper import

    def test_autostart_nonwindows_never_queries_or_sets(self):
        nodes = [n for n in ast.walk(UI) if isinstance(n, ast.If)
                 and isinstance(n.test, ast.Compare)
                 and any(isinstance(c, ast.Constant) and c.value == "win32" for c in n.test.comparators)
                 and any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                         and x.func.id in ("autostart_enabled", "set_autostart")
                         for statement in n.body for x in ast.walk(statement))]
        self.assertEqual(len(nodes), 2)
        self_ui = types.SimpleNamespace(autostart=Field())
        env = dict(self.env, self=self_ui, autostart_enabled=mock.Mock(side_effect=AssertionError),
                   set_autostart=mock.Mock(side_effect=AssertionError))
        compile_nodes(nodes, env)
        self.assertFalse(self_ui.autostart.enabled)
        self.assertIn("недоступен", self_ui.autostart.text)
        env["autostart_enabled"].assert_not_called()
        env["set_autostart"].assert_not_called()
        self.platform.platform = "win32"
        env["autostart_enabled"] = mock.Mock(return_value=True)
        env["set_autostart"] = mock.Mock()
        compile_nodes(nodes, env)
        env["autostart_enabled"].assert_called_once_with()
        env["set_autostart"].assert_called_once_with(True)


if __name__ == "__main__":
    unittest.main()
