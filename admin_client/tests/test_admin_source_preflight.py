"""Source fixture checks, not a package or installation acceptance."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from admin_client.packaging import admin_source_preflight as gate

ROOT = Path(__file__).resolve().parents[2]


class AdminSourceCheck(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.stage = Path(self.temp.name) / "fixture"
        self.stage.mkdir()
        for rel in gate.EXPECTED:
            dest = self.stage / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / rel, dest)

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_input_and_unconditional_release_block(self):
        self.assertEqual(gate.verify(self.stage), ())
        self.assertIs(gate.RELEASE_ALLOWED, False)
        self.assertEqual(gate.ENTRYPOINT, "admin_client.operator")
        fixture = (ROOT / "admin_client/packaging/CourtMonitorAdmin.fixture.iss").read_text(
            encoding="utf-8")
        self.assertIn(gate.BLOCK, fixture.splitlines())
        self.assertIn("AppId={" + gate.INSTALLER_ID + "}", fixture)
        self.assertIn("DefaultDirName={localappdata}\\CourtMonitor-admin", fixture)
        self.assertIn("PrivilegesRequired=lowest", fixture)
        for forbidden in ("[Files]", "[Run]", "[Registry]", "[UninstallRun]", "[UninstallDelete]"):
            self.assertNotIn(forbidden, fixture.splitlines())
        subscriber = (ROOT / "installer/CourtMonitor.iss").read_text(encoding="utf-8")
        self.assertNotIn(gate.INSTALLER_ID, subscriber)
        self.assertNotIn(gate.APP_ID, subscriber)

    def test_extra_entries_rejected_without_reading(self):
        for rel in ("admin_client/app.py", "server/keys/private.pem",
                    "courtmon/license.py", "courtmon/mcp.py", "case.db", ".env",
                    "admin_client/__pycache__/operator.pyc", "extra.exe"):
            with self.subTest(path=rel):
                extra = self.stage / rel
                extra.parent.mkdir(parents=True, exist_ok=True)
                extra.write_bytes(b"synthetic extra, not inspected")
                self.assertIn("unexpected_entry", gate.verify(self.stage))
                extra.unlink()

    def test_tamper_disconnect_and_missing_rejected(self):
        target = self.stage / "admin_client/operator.py"
        raw = target.read_bytes()
        target.write_bytes(raw.replace(b"LIVE_STAFF_ENABLED = False", b"LIVE_STAFF_ENABLED = True"))
        errors = gate.verify(self.stage)
        self.assertIn("reviewed_hash_mismatch", errors)
        self.assertIn("operator_config_not_disconnected", errors)
        target.write_bytes(raw + b"\n# unsafe mutation")
        self.assertIn("reviewed_hash_mismatch", gate.verify(self.stage))
        target.unlink()
        self.assertIn("missing_reviewed_files", gate.verify(self.stage))

    def test_hardlink_rejected(self):
        source = self.stage / "admin_client/operator.py"
        try:
            os.link(source, Path(self.temp.name) / "linked")
        except OSError:
            self.skipTest("hard links unavailable in fixture environment")
        self.assertTrue(gate.verify(self.stage))

    def test_symlink_rejected(self):
        extra = self.stage / "extra"
        try:
            os.symlink(self.stage / "assets", extra, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        self.assertIn("link_or_reparse", gate.verify(self.stage))


if __name__ == "__main__":
    unittest.main()
