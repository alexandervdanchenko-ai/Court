"""Run the real entry script with synthetic account, kernel and build values."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from courtmon import build_config

ENTRY = Path(__file__).resolve().parents[1] / "main.py"
FLAG = "--macos-profile-plan"


class StartupPlanTests(unittest.TestCase):
    def invoke(self, *, commercial=True, platform="darwin", machine="arm64",
               home="/Users/fixture", extra=()):
        passwd = Mock(return_value=SimpleNamespace(pw_dir=home))
        output = io.StringIO()
        env = {"HOME": "/Users/untrusted", "COURTMON_HOME": "/tmp/personal",
               "COURTMON_COMMERCIAL_HOME": "/tmp/business", "LOCALAPPDATA": "/tmp/local",
               "COMMERCIAL_BUILD": str(not commercial)}
        with (patch.object(sys, "argv", [str(ENTRY), FLAG, *extra]),
              patch.object(sys, "platform", platform),
              patch.object(build_config, "COMMERCIAL_BUILD", commercial),
              patch.dict(os.environ, env, clear=True),
              patch.dict(sys.modules, {"pwd": SimpleNamespace(getpwuid=passwd),
                                       "courtmon.layout": None, "PySide6": None}),
              patch.object(os, "getuid", return_value=501, create=True),
              patch.object(os, "uname", return_value=SimpleNamespace(machine=machine), create=True),
              patch.object(Path, "mkdir", side_effect=AssertionError("profile write")),
              patch.object(Path, "read_text", side_effect=AssertionError("profile read")),
              redirect_stdout(output), self.assertRaises(SystemExit) as exit_status):
            runpy.run_path(str(ENTRY), run_name="__main__")
        if exit_status.exception.code == 0:
            passwd.assert_called_once_with(501)
        return exit_status.exception.code, output.getvalue()

    def test_build_selects_fixed_data_and_database_paths(self):
        for edition in ("commercial", "personal"):
            with self.subTest(edition=edition):
                code, output = self.invoke(commercial=edition == "commercial")
                self.assertEqual(code, 0)
                root = "/Users/fixture/Library/Application Support/CourtMonitor-" + edition
                self.assertEqual(json.loads(output), {
                    "edition": edition, "application_support": root,
                    "database": root + "/court_monitor.db", "lexical_only": True})

    def test_reject_unsupported_or_ambiguous_inputs_before_gui(self):
        for args in (dict(platform="win32"), dict(platform="linux"), dict(machine="x86_64"),
                     dict(home="/Users/Shared"), dict(home="/Users/x/../fixture"),
                     dict(extra=("--smoke-exit",)), dict(extra=("--demo",)),
                     dict(extra=("--edition=diagnostic",))):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(**args), (2, ""))
