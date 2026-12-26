"""Synthetic Linux-only first-time initialization checks."""
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from deploy_commercial_initialize import _fresh_db
from admincenter.accounts import normalize_email
from admincenter.owner_complimentary import fingerprint


class InitializerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name).resolve()
        os.chmod(self.parent, 0o700)
        self.path = self.parent / "new.db"
        self.key = bytes(range(32))
        self.email = "Owner@example.invalid"
        self.now = 1800000000

    def initialize(self, path=None, **kw):
        values = dict(owner_email=self.email, owner_key=self.key,
                      authorization_ref="approved_fixture_1", now=self.now,
                      schema_check=lambda: True)
        values.update(kw)
        return _fresh_db(path or self.path, os.geteuid(), **values)

    def test_exact_pending_only(self):
        identity = self.initialize()
        m = self.path.stat()
        self.assertEqual(identity, (m.st_dev, m.st_ino, m.st_nlink))
        self.assertEqual(m.st_mode & 0o777, 0o600)
        with sqlite3.connect(self.path) as conn:
            record = conn.execute("SELECT email_fingerprint,authorization_ref,approved_at,"
                                  "account_id,firm_id,bound_at,revoked_at FROM owner_complimentary_grant").fetchone()
            self.assertEqual(record, (fingerprint(normalize_email(self.email), self.key),
                                      "approved_fixture_1", self.now, None, None, None, None))
            for table in ("personal_accounts", "firms", "payments", "payment_orders",
                          "activation_keys", "installations", "account_sessions",
                          "account_challenges", "desktop_permits"):
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertFalse(any(Path(str(self.path) + s).exists() for s in ("-wal", "-shm", "-journal")))

    def test_existing_refused_byte_exact(self):
        self.path.write_bytes(b"fixture prior bytes")
        h = hashlib.sha256(self.path.read_bytes()).digest()
        with self.assertRaises(ValueError):
            self.initialize()
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), h)

    def test_second_invocation_never_alters_initialized_database(self):
        self.initialize()
        h = hashlib.sha256(self.path.read_bytes()).digest()
        with self.assertRaises(ValueError):
            self.initialize(authorization_ref="different_approval")
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(), h)

    def test_symlink_refused(self):
        dst = self.parent / "target"
        dst.write_bytes(b"preserve")
        self.path.symlink_to(dst)
        with self.assertRaises(ValueError):
            self.initialize()
        self.assertEqual(dst.read_bytes(), b"preserve")
        self.assertTrue(self.path.is_symlink())

    def test_dangling_symlink_refused(self):
        self.path.symlink_to(self.parent / "absent")
        with self.assertRaises(ValueError):
            self.initialize()
        self.assertFalse((self.parent / "absent").exists())

    def test_sidecar_even_dangling_refused(self):
        Path(str(self.path) + "-wal").symlink_to(self.parent / "absent")
        with self.assertRaises(ValueError):
            self.initialize()
        self.assertFalse(self.path.exists())

    def test_wrong_parent_mode_refused(self):
        os.chmod(self.parent, 0o755)
        with self.assertRaises(ValueError):
            self.initialize()
        self.assertFalse(self.path.exists())

    def test_invalid_key_or_authorization_ref_no_file(self):
        for params in ({"owner_key": b"x" * 32}, {"owner_key": b"x"},
                       {"authorization_ref": "bad ref"}, {"now": True}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.initialize(**params)
            self.assertFalse(self.path.exists())

    def test_schema_check_refused_keeps_new_file_without_grant(self):
        with self.assertRaises(ValueError):
            self.initialize(schema_check=lambda: False)
        self.assertTrue(self.path.exists())
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM personal_accounts").fetchone()[0], 0)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='owner_complimentary_grant'").fetchone())
        with self.assertRaises(ValueError):
            self.initialize()

    def test_parent_symlink_refused(self):
        real = self.parent / "real"
        real.mkdir(mode=0o700)
        link = self.parent / "linked"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.initialize(path=link / "new.db")
        self.assertFalse((real / "new.db").exists())


if __name__ == "__main__":
    unittest.main()
