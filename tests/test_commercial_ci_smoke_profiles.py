"""Regression for VM-only commercial packaging smoke profile isolation.

No program, subprocess, browser, VM or actual Windows installation is started.
The product guard is invoked only on synthetic directories.
"""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from courtmon import paths, product_scope


def _load():
    path = Path(__file__).resolve().parents[1] / "tools/packaging/commercial_ci_smoke.py"
    spec = importlib.util.spec_from_file_location("commercial_ci_smoke_test", path)
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    return smoke


class SmokeProfilesTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.enterContext(patch.object(product_scope, "commercial", lambda: True))
        self.enterContext(patch.object(paths, "documents_dir", lambda: self.root / "fake-documents"))
        self.enterContext(patch.dict(os.environ, {
            "LOCALAPPDATA": str(self.root / "fake-localappdata"),
            "COURTMON_HOME": str(self.root / "inherited-personal"),
            "COURTMON_COMMERCIAL_HOME": str(self.root / "inherited-commercial"),
        }))
        self.smoke = _load()

    def assert_isolated(self, home, env):
        home = Path(home)
        personal = Path(env["COURTMON_HOME"])
        commercial = Path(env["COURTMON_COMMERCIAL_HOME"])
        self.assertEqual(home, commercial)
        self.assertTrue(personal.is_dir() and commercial.is_dir())
        self.assertEqual(personal.parent, commercial.parent)
        self.assertNotEqual(personal, commercial)
        with patch.dict(os.environ, {"COURTMON_HOME": str(personal), "COURTMON_COMMERCIAL_HOME": str(commercial)}):
            self.assertEqual(paths.validate_commercial_home(commercial), commercial)
        with patch.dict(os.environ, {"COURTMON_HOME": str(commercial)}):
            with self.assertRaises(paths.ProfilePathError):
                paths.validate_commercial_home(commercial)
        return commercial.parent

    def test_siblings_and_guard_remains_strict(self):
        workspace = self.root / "scratch"
        workspace.mkdir()
        home, env = self.smoke.smoke_profile(workspace)
        self.assertEqual(self.assert_isolated(home, env), workspace)
        self.assertFalse((self.root / "inherited-personal").exists())
        self.assertFalse((self.root / "inherited-commercial").exists())

    def _mcp(self, keep):
        smoke, case = self.smoke, self
        workspace = self.root / "mcp_workspace"
        workspace.mkdir()

        class FakeSession:
            def __init__(self, cmd, home, timeout, env):
                case.assertEqual(cmd, ["not-a-real-executable", "--mcp"])
                case.assertEqual(case.assert_isolated(home, env), workspace)
                self.stderr_path = home / "_smoke_stderr.txt"

            def request(self, mid, method, params=None):
                if method == "initialize":
                    return {"protocolVersion": smoke.PROTOCOL, "serverInfo": {"name": "court-monitor"},
                            "capabilities": {"tools": {}}}
                if method == "tools/list":
                    return {"tools": [{"name": "list_cases", "description": "test", "inputSchema": {}}]}
                if method == "tools/call":
                    return {"isError": True, "content": [{"text": "Доступ заблокирован"}]}
                raise AssertionError(method)

            def send(self, msg):
                pass

            def close(self):
                return 0

            def kill(self):
                pass

        with patch.object(smoke.tempfile, "mkdtemp", return_value=str(workspace)), patch.object(smoke, "Session", FakeSession):
            self.assertTrue(smoke.check_mode(["not-a-real-executable"], "--mcp", 1, keep, True))
        self.assertEqual(workspace.exists(), keep)

    def test_mcp_cleanup(self):
        self._mcp(False)

    def test_mcp_keep(self):
        self._mcp(True)

    def _window(self, keep):
        smoke = self.smoke
        workspace = self.root / "window_workspace"
        workspace.mkdir()

        class FakeProcess:
            def wait(self, timeout):
                return 0

        def fake_popen(cmd, **kwargs):
            self.assertEqual(cmd, ["not-a-real-executable", "--smoke-exit"])
            home = Path(kwargs["cwd"])
            self.assertEqual(self.assert_isolated(home, kwargs["env"]), workspace)
            (home / "Журнал действий.log").write_text("SMOKE LICENSE LOCK", encoding="utf-8")
            return FakeProcess()

        with patch.object(smoke.tempfile, "mkdtemp", return_value=str(workspace)), patch.object(smoke.subprocess, "Popen", fake_popen), patch.object(smoke, "kill_tree", lambda proc: None):
            self.assertTrue(smoke.check_window(["not-a-real-executable"], 1, keep, True))
        self.assertEqual(workspace.exists(), keep)

    def test_window_cleanup(self):
        self._window(False)

    def test_window_keep(self):
        self._window(True)
