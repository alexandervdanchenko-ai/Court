"""Linux-only readiness fixture using an actual Flask application test client."""
from contextlib import closing
import hashlib
import io
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter import create_app
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from deploy_readiness import DEV_PUBLIC_SHA256, _check_artifacts, main
from deploy_preflight import Readiness


def _public_pin(key):
    return hashlib.sha256(key.public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "unprivileged Linux only")
class LocalReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="synthetic-vps-ready-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.db = root / "synthetic-licensing.sqlite"
        self.key = root / "synthetic-signing.pem"
        self.private = Ed25519PrivateKey.generate()
        self.pin = _public_pin(self.private.public_key())
        self.write_key(self.private)
        fd = os.open(self.db, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        environment = patch.dict(os.environ, {
            "COURTMON_LICENSE_MODE": "production",
            "LICENSE_PRIVATE_KEY": str(self.key),
            "STAFF_DASHBOARD_ENABLED": "0",
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

        def no_external(*args, **kwargs):
            raise AssertionError("Synthetic readiness must not call a payment provider")

        # Explicit offline bootstrap, then production opens existing schema.
        with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development"}):
            bootstrap = create_app(self.db, public_base_url="https://license.synthetic-courtmonitor.ru")
            bootstrap.config["STORE"].close_current()
        self.app = create_app(self.db, webhook_secret="", yookassa_fetch=no_external,
                              yookassa_create=no_external,
                              public_base_url="https://license.synthetic-courtmonitor.ru")
        self.addCleanup(self.app.config["STORE"].close_current)
        self.app.config["STORE"].close_current()

    def write_key(self, key):
        raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        if self.key.exists():
            self.key.write_bytes(raw)
        else:
            fd = os.open(self.key, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as target:
                target.write(raw)

    def ready(self, pin=None):
        return _check_artifacts(self.db, self.key, self.pin if pin is None else pin)

    def liveness(self):
        response = self.app.test_client().get("/api/health")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_testclient_liveness_and_real_schema_key_pinned(self):
        before = hashlib.sha256(self.db.read_bytes()).digest()
        self.assertEqual(self.liveness(), {"ok": True, "format": "courtmon-license/1"})
        response = self.app.test_client().get("/api/pubkey")
        self.assertEqual(response.status_code, 200)
        public = serialization.load_pem_public_key(response.data)
        self.assertEqual(_public_pin(public), self.pin)
        self.assertTrue(self.ready())
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).digest(), before)

    def test_liveness_is_not_readiness_if_key_damaged(self):
        self.key.write_bytes(b"synthetic-damaged-key-not-PEM")
        self.assertEqual(self.liveness(), {"ok": True, "format": "courtmon-license/1"})
        self.assertFalse(self.ready())

    def test_known_development_pin_tracks_repository_public_key(self):
        from admincenter.keys import DEV_PUBLIC_PEM
        self.assertEqual(_public_pin(serialization.load_pem_public_key(DEV_PUBLIC_PEM)),
                         DEV_PUBLIC_SHA256)
        with patch("deploy_readiness._read_key", side_effect=AssertionError("unexpected key read")):
            self.assertFalse(self.ready(DEV_PUBLIC_SHA256))

    def test_other_valid_private_key_and_bad_pin_reject(self):
        self.write_key(Ed25519PrivateKey.generate())
        self.assertFalse(self.ready())
        for pin in ("0"*64, "malformed", DEV_PUBLIC_SHA256):
            with self.subTest(pin=pin):
                self.assertFalse(self.ready(pin))

    def test_missing_database_does_not_create_new_file(self):
        missing = self.db.parent / "synthetic-missing.sqlite"
        self.assertFalse(_check_artifacts(missing, self.key, self.pin))
        self.assertFalse(missing.exists())

    def test_corrupt_database_and_absent_key_never_ready(self):
        missing = self.key.parent / "synthetic-missing.pem"
        self.assertFalse(_check_artifacts(self.db, missing, self.pin))
        self.assertFalse(missing.exists())
        self.db.write_bytes(b"synthetic-corrupted-db" * 100)
        self.assertFalse(self.ready())

    def test_required_column_not_just_table_name(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("ALTER TABLE installations DROP COLUMN last_seen")
        self.assertFalse(self.ready())

    def test_existing_schema_missing_required_table_fails(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("DROP TABLE desktop_permits")
        self.assertFalse(self.ready())

    def test_referential_integrity_violation_fails_closed(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("INSERT INTO payments(firm_id, provider, ext_id) VALUES (99999,'synthetic','test')")
        self.assertFalse(self.ready())

    def test_committed_uncheckpointed_wal_violation_is_visible(self):
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("PRAGMA foreign_keys=OFF")
            writer.execute("INSERT INTO payments(firm_id, provider, ext_id) VALUES (99999,'synthetic','wal')")
            writer.commit()
            self.assertGreater(Path(str(self.db) + "-wal").stat().st_size, 0)
            self.assertFalse(self.ready())

    def test_private_artifact_modes_and_symlink_are_required(self):
        for path in (self.key, self.db):
            with self.subTest(path=path.name):
                path.chmod(0o644)
                try:
                    self.assertFalse(self.ready())
                finally:
                    path.chmod(0o600)
        alternate = self.key.parent / "synthetic-key-other.pem"
        self.key.rename(alternate)
        self.key.symlink_to(alternate)
        self.assertFalse(self.ready())

    def test_cli_minimal_response_and_no_private_probe_if_preflight_denies(self):
        with patch("deploy_readiness.assess", return_value=Readiness(("REJECTED",))), \
                patch("deploy_readiness._check_artifacts", side_effect=AssertionError("unexpected artifact read")), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(main(), 2)
            self.assertEqual(stdout.getvalue(), '{"ready":false}\n')

    def test_cli_ready_response_contains_no_identifiers(self):
        # No probe of actual fixed VPS paths in this synthetic CLI test.
        with patch("deploy_readiness.assess", return_value=Readiness(())), \
                patch("deploy_readiness.DB_PATH", self.db), patch("deploy_readiness.KEY_PATH", self.key), \
                patch.dict(os.environ, {"COURTMON_LICENSE_PUBLIC_KEY_SHA256": self.pin}), \
                patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(main(), 0)
            self.assertEqual(stdout.getvalue(), '{"ready":true}\n')


if __name__ == "__main__":
    unittest.main()
