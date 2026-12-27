"""Native Windows synthetic DPAPI checks. Never reads a real client or profile file."""
import base64
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from courtmon.client_directory import ClientDirectory, ClientError
from courtmon.client_directory_dpapi import ClientProtectionError, WindowsClientProtector

CONTEXT_A = b"courtmonitor:local-client:v1:00000000-0000-0000-0000-000000000001:1"
CONTEXT_B = b"courtmonitor:local-client:v1:00000000-0000-0000-0000-000000000002:1"
CONTEXT_REV = b"courtmonitor:local-client:v1:00000000-0000-0000-0000-000000000001:2"
SYNTHETIC = b"CM_SYNTHETIC_FIXTURE_ONLY"

@unittest.skipUnless(sys.platform == "win32", "Native Windows only")
class WindowsDPAPITest(unittest.TestCase):
    def setUp(self):
        self.provider = WindowsClientProtector()

    def test_roundtrip_fresh_provider(self):
        sealed = self.provider.seal(SYNTHETIC, CONTEXT_A)
        self.assertNotEqual(sealed, SYNTHETIC)
        self.assertNotIn(SYNTHETIC, sealed)
        self.assertEqual(WindowsClientProtector().open(sealed, CONTEXT_A), SYNTHETIC)

    def test_distinct_seals_same_value(self):
        first = self.provider.seal(SYNTHETIC, CONTEXT_A)
        second = self.provider.seal(SYNTHETIC, CONTEXT_A)
        self.assertNotEqual(first, second)
        self.assertEqual(self.provider.open(second, CONTEXT_A), SYNTHETIC)

    def test_other_record_and_revision_denied(self):
        sealed = self.provider.seal(SYNTHETIC, CONTEXT_A)
        for context in (CONTEXT_B, CONTEXT_REV):
            with self.assertRaises(ClientProtectionError) as err:
                self.provider.open(sealed, context)
            self.assertNotIn(SYNTHETIC.decode(), str(err.exception))

    def test_invalid_or_plaintext_non_envelope_denied(self):
        for blob in (b"", SYNTHETIC, b"CMCLIENT-DPAPI-1\x00"):
            with self.assertRaises(ClientProtectionError):
                self.provider.open(blob, CONTEXT_A)

    def test_sizes_and_context_strict(self):
        for data, context in ((b"", CONTEXT_A), (b"x"*(512*1024+1), CONTEXT_A),
                              (SYNTHETIC, b"wrong-context"), (SYNTHETIC, None)):
            with self.assertRaises(ClientProtectionError):
                self.provider.seal(data, context)
        with self.assertRaises(ClientProtectionError):
            self.provider.open(b"x"*(1024*1024+1), CONTEXT_A)

    def test_fresh_process_same_user(self):
        sealed = self.provider.seal(SYNTHETIC, CONTEXT_A)
        child = (
            "from courtmon.client_directory_dpapi import WindowsClientProtector;"
            "import sys,base64;"
            "opaque=base64.b64decode(sys.stdin.buffer.read(),validate=True);"
            "assert WindowsClientProtector().open(opaque,"
            + repr(CONTEXT_A) + ")==" + repr(SYNTHETIC) + ";"
            "print('OK')"
        )
        result = subprocess.run([sys.executable, "-B", "-c", child], input=base64.b64encode(sealed),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), b"OK")
        self.assertNotIn(SYNTHETIC, result.stderr)

    def test_same_profile_sqlite_backup_and_restore(self):
        source = sqlite3.connect(":memory:")
        restored = sqlite3.connect(":memory:")
        try:
            source.execute("PRAGMA foreign_keys=ON")
            source.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
            source.execute("INSERT INTO cases VALUES(1)")
            source.commit()
            model = ClientDirectory(source, self.provider)
            model.install()
            cid = model.create({"last_name":"Synthetic", "first_name":"Client",
                                "passport_number": SYNTHETIC.decode()})
            model.link(1, cid)
            source.backup(restored)
            source.close()
            restored.execute("PRAGMA foreign_keys=ON")
            copy = ClientDirectory(restored, WindowsClientProtector())
            self.assertEqual(copy.linked(1), (cid,))
            self.assertEqual(copy.inspect(cid)[2]["passport_number"], SYNTHETIC.decode())
            blob = restored.execute("SELECT protected_payload FROM clients WHERE id=?", (cid,)).fetchone()[0]
            self.assertNotIn(SYNTHETIC, blob)
            self.assertNotIn(SYNTHETIC, restored.serialize())
        finally:
            source.close()
            restored.close()

    def test_model_remains_redacted_on_wrong_record_context(self):
        db = sqlite3.connect(":memory:")
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY)")
            model = ClientDirectory(db, self.provider)
            model.install()
            cid = model.create({"last_name":"Synthetic", "first_name":"Client",
                                "passport_number": SYNTHETIC.decode()})
            db.execute("UPDATE clients SET revision=revision+1 WHERE id=?", (cid,))
            with self.assertRaises(ClientError) as err:
                model.inspect(cid)
            self.assertNotIn(SYNTHETIC.decode(), str(err.exception))
        finally:
            db.close()


class UnsupportedHostTest(unittest.TestCase):
    def test_non_windows_fails_closed(self):
        with patch("courtmon.client_directory_dpapi.sys.platform", "not-windows"):
            with self.assertRaises(ClientProtectionError):
                WindowsClientProtector()


if __name__ == "__main__":
    unittest.main()
