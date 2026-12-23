"""Focused offline tests of DPAPI failure behavior on the personal desktop line.

DPAPI calls are deliberately simulated; no Windows user profile or real secret
is accessed. SQLite and the production Database class are real.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from courtmon import secretstore as SS
from courtmon.db import Database

def fake_dpapi(name, data):
    return bytes(b ^ 0x5A for b in data)

def failure(name, data):
    raise OSError("synthetic-value-should-not-leak")

class PersonalDpapiTest(unittest.TestCase):
    def test_existing_and_new_secret_not_written_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(SS, "available", return_value=True):
            with patch.object(SS, "_call", side_effect=fake_dpapi):
                db = Database(Path(tmp) / "fixture.sqlite")
                db.set_setting("gh_token", "fixture-old")
                old = db.conn.execute("SELECT value FROM settings WHERE key='gh_token'").fetchone()[0]
            try:
                with patch.object(SS, "_call", side_effect=failure):
                    with self.assertRaises(SS.SecretProtectionError) as err:
                        db.set_setting("gh_token", "fixture-new")
                    self.assertNotIn("synthetic-value", str(err.exception))
                    self.assertNotIn("fixture-new", str(err.exception))
                    self.assertEqual(old, db.conn.execute("SELECT value FROM settings WHERE key='gh_token'").fetchone()[0])
                    with self.assertRaises(SS.SecretProtectionError):
                        db.set_setting("ai_key_fixture", "fixture-secret")
                    self.assertIsNone(db.conn.execute("SELECT value FROM settings WHERE key='ai_key_fixture'").fetchone())
                    db.set_setting("gh_token", "")
                    self.assertEqual("", db.get_setting("gh_token"))
            finally:
                db.conn.close()

    def test_migration_partial_failure_preserves_legacy_retries_without_logging_values(self):
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
            conn.executemany("INSERT INTO settings VALUES(?, ?)", [("gh_token", "fixture-one"), ("esia_password", "fixture-two")])
            conn.commit()
            def one_fails(name, data):
                if data == b"fixture-two":
                    raise OSError("fixture-private-value")
                return fake_dpapi(name, data)
            with patch.object(SS, "available", return_value=True):
                with patch.object(SS, "_call", side_effect=one_fails), self.assertLogs("courtmon.secretstore", "WARNING") as logs:
                    self.assertEqual(1, SS.migrate(conn))
                values = dict(conn.execute("SELECT key,value FROM settings"))
                self.assertEqual("fixture-two", values["esia_password"])
                self.assertTrue(values["gh_token"].startswith(SS.PREFIX))
                self.assertNotIn("fixture", "\n".join(logs.output))
                with patch.object(SS, "_call", side_effect=fake_dpapi):
                    self.assertEqual(1, SS.migrate(conn))
                    self.assertEqual("fixture-two", SS.unprotect(dict(conn.execute("SELECT key,value FROM settings"))["esia_password"]))
                    self.assertEqual(0, SS.migrate(conn))
        finally:
            conn.close()

    def test_empty_dpapi_result_or_nontext_fails_closed(self):
        with patch.object(SS, "available", return_value=True), patch.object(SS, "_call", return_value=b""):
            for value in ("fixture", 123):
                with self.assertRaises(SS.SecretProtectionError):
                    SS.protect(value)
            self.assertEqual("", SS.protect(""))

    def test_non_windows_compatibility_and_successful_roundtrip(self):
        with patch.object(SS, "available", return_value=False):
            self.assertEqual("fixture", SS.protect("fixture"))
        with patch.object(SS, "available", return_value=True), patch.object(SS, "_call", side_effect=fake_dpapi):
            ciphertext = SS.protect("fixture")
            self.assertNotIn("fixture", ciphertext)
            self.assertEqual("fixture", SS.unprotect(ciphertext))
            self.assertEqual(ciphertext, SS.protect(ciphertext))

if __name__ == "__main__":
    unittest.main()

