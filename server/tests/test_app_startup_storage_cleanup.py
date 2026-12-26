"""Offline regression: failed Flask startup must discard only its own SQLite handle."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import app as factory, keys


ORIGIN = "https://license.example.invalid"


class StartupStorageCleanupTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development",
                                    "PAYMENT_VERSIONED_TARIFF_SYNTHETIC": "1",
                                    "PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC": "1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        private = patch.object(keys, "load_private", return_value=Ed25519PrivateKey.generate())
        private.start()
        self.addCleanup(private.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def rejected(self, db_path, origin=ORIGIN, *, expected=None):
        captures = []
        actual = factory.Storage

        def capture(*args, **kwargs):
            st = actual(*args, **kwargs)
            captures.append((st, st.conn))
            return st

        with patch.object(factory, "Storage", side_effect=capture):
            try:
                with self.assertRaises(RuntimeError) as rejected:
                    factory.create_app(db_path, public_base_url=origin)
                if expected is not None:
                    self.assertIs(rejected.exception, expected)
                else:
                    self.assertIn("Synthetic cabinet requires isolated invalid origin", str(rejected.exception))
                self.assertEqual(len(captures), 1)
                st, conn = captures[0]
                # Retain this actual connection, independently of GC and OS
                # unlink behavior. Before the fix a SELECT still succeeds.
                with self.assertRaises(sqlite3.ProgrammingError):
                    conn.execute("SELECT 1")
                self.assertIsNone(st._local.conn)
                self.assertIsNone(st._local.pid)
            finally:
                # The assertion intentionally fails against pre-fix code.
                # Test-owned handles are closed even for a failed regression.
                for _, conn in captures:
                    conn.close()

    def test_refused_fixture_credentials_close_each_disk_handle(self):
        with patch.dict(os.environ, {"YOOKASSA_SECRET_KEY": "synthetic-but-forbidden"}):
            for i in range(3):
                path = self.root / ("rejected-%d.db" % i)
                self.rejected(path)
                path.unlink()

    def test_refused_fixture_origin_closes_disk_and_memory(self):
        self.rejected(self.root / "wrong-origin.db", "https://outside.example.com")
        self.rejected(":memory:", "https://outside.example.com")

    def test_later_route_registration_failure_preserves_cause_and_closes(self):
        from admincenter import staff_pages
        error = RuntimeError("synthetic registration error")
        with patch.object(staff_pages, "register_staff_pages", side_effect=error):
            self.rejected(self.root / "later.db", expected=error)

    def test_successful_disk_app_keeps_normal_context_lifecycle(self):
        first = factory.create_app(self.root / "success-first.db", public_base_url=ORIGIN)
        second = factory.create_app(self.root / "success-second.db", public_base_url=ORIGIN)
        st, other = first.config["STORE"], second.config["STORE"]
        original, unrelated = st.conn, other.conn
        self.addCleanup(st.close_current)
        self.addCleanup(other.close_current)
        with patch.dict(os.environ, {"YOOKASSA_SECRET_KEY": "synthetic-but-forbidden"}):
            self.rejected(self.root / "separate-failed.db")
        # A failed startup must not close another live application's handles.
        self.assertEqual(original.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(unrelated.execute("SELECT 1").fetchone()[0], 1)
        with first.app_context():
            self.assertIs(st.conn, original)
        with self.assertRaises(sqlite3.ProgrammingError):
            original.execute("SELECT 1")
        with first.app_context():
            self.assertIsNot(st.conn, original)
        self.assertEqual(first.test_client().get("/api/health", base_url=ORIGIN).status_code, 200)

    def test_successful_memory_app_survives_request_teardown(self):
        app = factory.create_app(":memory:", public_base_url=ORIGIN)
        store = app.config["STORE"]
        conn = store.conn
        self.addCleanup(conn.close)
        with app.app_context():
            self.assertIs(store.conn, conn)
        with app.app_context():
            self.assertIs(store.conn, conn)
            self.assertEqual(conn.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(app.test_client().get("/api/health", base_url=ORIGIN).status_code, 200)


if __name__ == "__main__":
    unittest.main()
