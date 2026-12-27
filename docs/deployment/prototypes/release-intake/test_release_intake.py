"""Only synthetic local archive bytes and ephemeral test keys."""
import base64
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import io
import json
import unittest
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon.signed_updates import canonical, SignedUpdateError
from release_intake import ApprovedRelease, validate_intake

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=timezone.utc)
ORIGIN = "https://updates.example.invalid"
REL = "commercial/windows-x64/packages/b42/CourtMonitor-commercial-win64.zip"


class TestIntake(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        pub = self.key.public_key()
        self.pem = pub.public_bytes(serialization.Encoding.PEM,
                                    serialization.PublicFormat.SubjectPublicKeyInfo)
        der = pub.public_bytes(serialization.Encoding.DER,
                               serialization.PublicFormat.SubjectPublicKeyInfo)
        f = io.BytesIO()
        with zipfile.ZipFile(f, "w", compression=zipfile.ZIP_STORED) as z:
            z.writestr("fixture.txt", b"F" * 1_000_000)
        self.package = f.getvalue()
        self.payload = {
            "format": "courtmon-update/2", "channel": "commercial-windows-x64",
            "build": 42, "version": "1.2.3",
            "issued_at": "2026-12-27T09:00:00Z",
            "expires_at": "2026-12-28T09:00:00Z",
            "assets": {"package": {"url": ORIGIN + "/" + REL,
                                   "size": len(self.package),
                                   "sha256": hashlib.sha256(self.package).hexdigest()}},
        }
        self.approve = ApprovedRelease("CourtMonitor-commercial", "commercial-windows-x64",
                                       42, "1.2.3", "0" * 64,
                                       hashlib.sha256(der).hexdigest(), ORIGIN, 41)

    def signed(self):
        return json.dumps({"payload": self.payload, "signature":
            base64.b64encode(self.key.sign(canonical(self.payload))).decode("ascii")}).encode()

    def check(self, raw=None, approval=None, package=None, pem=None, now=NOW):
        raw = self.signed() if raw is None else raw
        approval = approval or replace(self.approve, manifest_sha256=hashlib.sha256(raw).hexdigest())
        return validate_intake(approval, raw, pem or self.pem,
                               io.BytesIO(self.package if package is None else package), now)

    def test_exact_approved_package(self):
        result = self.check()
        self.assertEqual((42, "1.2.3", REL, len(self.package)),
                         (result.build, result.version, result.relative_package, result.package_size))

    def test_wrong_approved_manifest_digest(self):
        with self.assertRaises(SignedUpdateError):
            self.check(approval=self.approve)

    def test_unapproved_public_key(self):
        other = Ed25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        with self.assertRaises(SignedUpdateError):
            self.check(pem=other)

    def test_signed_metadata_matches_approval(self):
        for field, value in [("build", 43), ("version", "1.2.4"), ("channel", "personal")]:
            with self.subTest(field=field):
                old = self.payload[field]
                self.payload[field] = value
                with self.assertRaises(SignedUpdateError):
                    self.check()
                self.payload[field] = old

    def test_exact_package_location(self):
        self.payload["assets"]["package"]["url"] = ORIGIN + "/another-release.zip"
        with self.assertRaises(SignedUpdateError):
            self.check()

    def test_expired_release(self):
        with self.assertRaises(SignedUpdateError):
            self.check(now=datetime(2026, 12, 29, tzinfo=timezone.utc))

    def test_wrong_package_size_short_and_long(self):
        for b in [self.package[:-1], self.package + b"X"]:
            with self.subTest(size=len(b)), self.assertRaises(SignedUpdateError):
                self.check(package=b)

    def test_wrong_package_digest(self):
        altered = self.package[:100] + b"X" + self.package[101:]
        with self.assertRaises(SignedUpdateError):
            self.check(package=altered)

    def test_previous_build_not_older(self):
        raw = self.signed()
        approval = replace(self.approve, previous_build=42,
                           manifest_sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaises(SignedUpdateError):
            self.check(raw=raw, approval=approval)

    def test_wrong_product_approval(self):
        raw = self.signed()
        approval = replace(self.approve, product="Other", manifest_sha256=hashlib.sha256(raw).hexdigest())
        with self.assertRaises(SignedUpdateError):
            self.check(raw=raw, approval=approval)

    def test_signature_must_match(self):
        raw = json.loads(self.signed())
        raw["payload"]["notes"] = "changed"
        with self.assertRaises(SignedUpdateError):
            self.check(raw=json.dumps(raw).encode())


if __name__ == "__main__":
    unittest.main()
