"""POSIX metadata regressions for the VPS fixture, never real service paths."""
from pathlib import Path
from types import SimpleNamespace
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from deploy_preflight import assess, STATE_DIR, DB_PATH, KEY_DIR, KEY_PATH, ENV_PATH
from deploy_backup_fixture import SOURCE, BackupFixtureError, snapshot_fixture


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0,
                     "unprivileged Linux only")
class PosixFixtureMetadata(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="vps-linux-metadata-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.uid = os.geteuid()
        self.root_owned_roles = frozenset(("/", "/var", "/var/lib", "/etc", KEY_DIR))
        self.env = {
            "COURTMON_VPS_DEPLOYMENT_STAGE": "licensing-pilot",
            "COURTMON_LICENSE_MODE": "production",
            "ADMINCENTER_DB": DB_PATH,
            "LICENSE_PRIVATE_KEY": KEY_PATH,
            "PUBLIC_BASE_URL": "https://license.synthetic-courtmonitor.ru",
        }
        for directory in ("/var/lib", "/etc"):
            self.path(directory).mkdir(parents=True)
        for directory in self.root_owned_roles:
            self.path(directory).mkdir(exist_ok=True)
            self.path(directory).chmod(0o700 if directory == "/" else (0o750 if directory == KEY_DIR else 0o755))
        self.path(STATE_DIR).mkdir(mode=0o700)
        self.path(STATE_DIR).chmod(0o700)
        with sqlite3.connect(self.path(DB_PATH)) as conn:
            conn.execute("CREATE TABLE synthetic_check (id INTEGER PRIMARY KEY)")
        conn.close()
        self.path(DB_PATH).chmod(0o600)
        # Deliberately fake file: preflight only checks metadata, not content.
        self.path(KEY_PATH).write_bytes(b"synthetic-not-an-Ed25519-private-key")
        self.path(KEY_PATH).chmod(0o600)
        self.path(ENV_PATH).write_bytes(b"synthetic-env-file-not-read")
        self.path(ENV_PATH).chmod(0o600)

    def path(self, logical):
        return self.root / logical.lstrip("/")

    def probe(self, logical):
        m = self.path(logical).lstat()
        # The managed test user cannot provision a new OS account or chown
        # root-owned ancestors. Simulate ONLY owner UID for those five
        # directory roles; permission/type/link/device/size are real lstat.
        return SimpleNamespace(
            st_uid=0 if logical in self.root_owned_roles or logical == ENV_PATH else m.st_uid,
            st_mode=m.st_mode, st_nlink=m.st_nlink, st_size=m.st_size, st_dev=m.st_dev,
        )

    def result(self):
        # The service role label is supplied to assess, not installed.
        return assess(self.env, platform=sys.platform, uid=self.uid,
                      service_user="courtlic", probe=self.probe)

    def test_real_private_file_and_directory_modes(self):
        self.assertTrue(self.result().ready)
        self.assertEqual(self.path(DB_PATH).lstat().st_uid, self.uid)
        self.assertEqual(stat.S_IMODE(self.path(DB_PATH).lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path(STATE_DIR).lstat().st_mode), 0o700)
        for logical, mode, expected in (
            (DB_PATH, 0o644, "MISSING_OR_UNSAFE_DB"),
            (KEY_PATH, 0o640, "MISSING_OR_UNSAFE_KEY"),
            (ENV_PATH, 0o644, "MISSING_OR_UNSAFE_ENV_FILE"),
            (STATE_DIR, 0o755, "UNSAFE_STATE_DIR"),
            (KEY_DIR, 0o770, "UNSAFE_KEY_DIR"),
            ("/var/lib", 0o775, "UNSAFE_SYSTEM_ANCESTOR"),
        ):
            p = self.path(logical)
            original = stat.S_IMODE(p.lstat().st_mode)
            try:
                p.chmod(mode)
                self.assertIn(expected, self.result().errors)
            finally:
                p.chmod(original)
        self.assertTrue(self.result().ready)

    def test_real_linux_symlink_and_hardlink_fail(self):
        db = self.path(DB_PATH)
        alias = self.path(STATE_DIR) / "synthetic-alias.sqlite"
        os.link(db, alias)
        self.assertIn("MISSING_OR_UNSAFE_DB", self.result().errors)
        alias.unlink()
        db.rename(alias)
        db.symlink_to(alias)
        self.assertIn("MISSING_OR_UNSAFE_DB", self.result().errors)

    def test_real_linux_environment_file_links_and_missing_fail(self):
        env_file = self.path(ENV_PATH)
        alias = env_file.with_name("synthetic-env-alias")
        os.link(env_file, alias)
        self.assertIn("MISSING_OR_UNSAFE_ENV_FILE", self.result().errors)
        alias.unlink()
        env_file.rename(alias)
        self.assertIn("MISSING_OR_UNSAFE_ENV_FILE", self.result().errors)
        env_file.symlink_to(alias)
        self.assertIn("MISSING_OR_UNSAFE_ENV_FILE", self.result().errors)

    def test_real_posix_backup_scope_rejects_nonprivate_source_and_root(self):
        temp = tempfile.TemporaryDirectory(prefix="synthetic-vps-backup-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        src = root / SOURCE
        src.write_bytes(b"synthetic-not-real-database" * 100)
        with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development"}):
            root.chmod(0o750)
            try:
                with self.assertRaisesRegex(BackupFixtureError, "^Private fixture directory required$"):
                    snapshot_fixture(root)
            finally:
                root.chmod(0o700)
            src.chmod(0o644)
            with self.assertRaisesRegex(BackupFixtureError, "^Missing or unsafe fixture database$"):
                snapshot_fixture(root)
            self.assertFalse((root / "synthetic-licensing-backup.sqlite").exists())

    def test_actual_non_service_user_cli_fails_closed(self):
        import pwd
        if pwd.getpwuid(self.uid).pw_name == "courtlic":
            self.skipTest("do not run CLI against an actual service account")
        script = Path(__file__).resolve().parents[1] / "deploy_preflight.py"
        proc = subprocess.run([sys.executable, str(script)], env=self.env,
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "REJECT LINUX_UNPRIVILEGED_COURTLIC_REQUIRED\n")


if __name__ == "__main__":
    unittest.main()
