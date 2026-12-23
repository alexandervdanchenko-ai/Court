"""Synthetic preflight gate tests: no install, network, external profile, or user DB."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path, PureWindowsPath
import tempfile
import unittest

from tools import personal_test_preflight as G

SID = "S-1-5-21-100-200-300-1001"

class PersonalTestPreflightTests(unittest.TestCase):
    def test_explicit_identity_separate_from_stable(self):
        plan = G.proposed_identity(r"C:\Users\Synthetic\AppData\Local", SID)
        base = PureWindowsPath(r"C:\Users\Synthetic\AppData\Local")
        self.assertEqual(base / "CourtMonitor-personal-test" / "app", plan.install_root)
        self.assertEqual(base / "CourtMonitor-personal-test" / "data", plan.data_root)
        self.assertEqual(plan.data_root / "browser-profile", plan.browser_profile)
        self.assertEqual(plan.data_root / "browser-state", plan.browser_state)
        self.assertEqual(plan.data_root / "Дела", plan.cases_root)
        self.assertNotEqual(base / "CourtMonitor", plan.install_root)
        self.assertNotEqual("Danchenko.CourtMonitor", plan.aumid)
        self.assertNotEqual("CourtMonitor.exe", plan.launcher)
        self.assertNotIn(SID, plan.ipc_name)
        self.assertNotEqual(plan.ipc_name, G.proposed_identity(str(base), "S-1-5-21-100-200-300-1002").ipc_name)
        self.assertEqual(plan.ipc_name, G.proposed_identity(str(base), SID).ipc_name)
        for attribute in ("auto_update", "auto_start", "external_sync", "external_notifications",
                          "mcp_registration", "web_server", "stable_home_migration", "commercial_license_required"):
            self.assertFalse(getattr(plan, attribute))

    def test_reject_ambiguous_path_and_identity(self):
        for path in ("", "relative", r"C:relative", r"\\server\share", r"\\?\C:\Users\Synthetic",
                     r"C:\Users\..\Stable", r"C:\Users\.\Stable", r"C:\Users\CON",
                     r"C:\Users\x:stream", "C:\\Users\\tail ", r"C:\Users\a."):
            with self.subTest(path=path), self.assertRaises(ValueError):
                G.proposed_identity(path, SID)
        for sid in ("", "Synthetic", "S-1-5-foo", "S-1-5-21-" + "0" * 200):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                G.proposed_identity(r"C:\Users\Synthetic\Local", sid)

    def test_known_stable_source_markers_reported_without_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative, checks in G._RULES.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("\n".join(marker for _, marker in checks) +
                                  "\nSYNTHETIC_VALUE_NOT_TO_BE_PRINTED", encoding="utf-8")
            result = G.inspect_source(root)
            self.assertFalse(result.build_allowed)
            expected = {(path, code) for path, checks in G._RULES.items() for code, _ in checks}
            expected.add((".", "runtime-integration-and-native-acceptance-required"))
            self.assertEqual(expected, {(x.path, x.code) for x in result.findings})
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(2, G.main(["--source-root", tmp]))
            report = json.loads(output.getvalue())
            self.assertFalse(report["build_allowed"])
            self.assertNotIn("SYNTHETIC_VALUE_NOT_TO_BE_PRINTED", output.getvalue())
            self.assertNotIn(tmp, output.getvalue())

    def test_blank_source_never_allows_build_and_no_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in G._RULES:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# synthetic blank", encoding="utf-8")
            result = G.inspect_source(root)
            self.assertFalse(result.build_allowed)
            self.assertEqual((G.Finding(".", "runtime-integration-and-native-acceptance-required"),), result.findings)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                G.main(["--source-root", tmp, "--force"])
            self.assertEqual(2, exc.exception.code)

    def test_missing_oversized_and_bad_encoding_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "main.py"
            path.write_bytes(b"x" * (G.MAX_SOURCE_BYTES + 1))
            (root / "courtmon").mkdir()
            (root / "courtmon" / "layout.py").write_bytes(b"\xff")
            result = G.inspect_source(root)
            codes = {(x.path, x.code) for x in result.findings}
            self.assertFalse(result.build_allowed)
            for path in ("main.py", "courtmon/layout.py", "installer/CourtMonitor.iss"):
                self.assertIn((path, "source-unavailable-or-unsafe"), codes)

    def test_symlink_source_rejected_without_reading_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"; root.mkdir()
            outside = Path(tmp) / "outside"; outside.write_text("synthetic untouched")
            try:
                (root / "main.py").symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlink unsupported")
            result = G.inspect_source(root)
            self.assertFalse(result.build_allowed)
            self.assertIn(G.Finding("main.py", "source-unavailable-or-unsafe"), result.findings)
            self.assertEqual("synthetic untouched", outside.read_text())

if __name__ == "__main__":
    unittest.main()
