"""Cryptographic paired-build plan fixture; no EXE is executed or compiled."""
import base64
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from courtmon import signed_updates as signed
from tools.packaging.synthetic_pair_gate import SyntheticBundle, validate_pair, SYNTHETIC_ISSUER, SYNTHETIC_UPDATE


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


class PairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.now = datetime(2026, 12, 24, 1, 0, tzinfo=timezone.utc)
        self.lic = Ed25519PrivateKey.generate()
        self.update = Ed25519PrivateKey.generate()
        self.base = self.make(65181, "0.69.3")
        self.next = self.make(65182, "0.69.3")

    def tearDown(self):
        self.temp.cleanup()

    def make(self, build, version, *, signing_key=None, public_key=None, origin="https://updates.example.invalid", expires=None, package_only=False):
        package = self.root / f"{build}.zip"
        exe = self.root / f"{build}.exe"
        package.write_bytes((f"archive fixture {build}".encode() * signed.MIN_ASSET)[:signed.MIN_ASSET])
        if not package_only:
            exe.write_bytes((f"executable bytes fixture {build}".encode() * signed.MIN_ASSET)[:signed.MIN_ASSET])
        def asset(path):
            return {"url": origin + "/" + path.name, "size": path.stat().st_size,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        expires = expires or self.now + timedelta(hours=2)
        payload = {"format": signed.PACKAGE_ONLY_FORMAT if package_only else signed.FORMAT,
                   "channel": signed.CHANNEL, "version": version, "build": build,
                   "issued_at": (self.now-timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "assets": {"package": asset(package)}}
        if not package_only:
            payload["assets"]["exe"] = asset(exe)
        key = signing_key or self.update
        raw = json.dumps({"payload": payload, "signature": base64.b64encode(key.sign(signed.canonical(payload))).decode()}).encode()
        return SyntheticBundle(build, version, public(self.lic), public_key or public(self.update), SYNTHETIC_ISSUER,
                               SYNTHETIC_UPDATE, raw, package, None if package_only else exe)

    def test_matched_ephemeral_public_keys_and_distinct_bytes(self):
        result = validate_pair(self.base, self.next, now=self.now)
        self.assertEqual(result["base"], "0.69.3-b65181")
        self.assertEqual(result["successor"], "0.69.3-b65182")
        self.assertFalse(result["installed_or_launched"])
        self.assertFalse(result["native_install_acceptance"])
        self.assertEqual(len(result["manifest_sha256"]), 2)
        self.assertEqual(result["manifest_format"], signed.FORMAT)

    def test_package_only_pair_without_loose_exes(self):
        base = self.make(65183, "0.69.3", package_only=True)
        successor = self.make(65184, "0.69.3", package_only=True)
        self.assertIsNone(base.exe)
        self.assertFalse((self.root / "65183.exe").exists())
        result = validate_pair(base, successor, now=self.now)
        self.assertEqual(result["manifest_format"], signed.PACKAGE_ONLY_FORMAT)
        self.assertFalse(result["native_install_acceptance"])
        successor.package.write_bytes(b"x" * signed.MIN_ASSET)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            validate_pair(base, successor, now=self.now)

    def test_mixed_format_and_unnecessary_exe_rejected(self):
        successor = self.make(65184, "0.69.3", package_only=True)
        with self.assertRaisesRegex(ValueError, "Mixed"):
            validate_pair(self.base, successor, now=self.now)
        with self.assertRaisesRegex(ValueError, "separate EXE"):
            validate_pair(self.base, replace(successor, exe=self.next.exe), now=self.now)
        with self.assertRaisesRegex(ValueError, "EXE evidence"):
            validate_pair(replace(self.base, exe=None), self.next, now=self.now)

    def test_key_rotation_not_a_paired_build(self):
        another = Ed25519PrivateKey.generate()
        successor = self.make(65182, "0.69.3", signing_key=another, public_key=public(another))
        with self.assertRaisesRegex(ValueError, "key changed"):
            validate_pair(self.base, successor, now=self.now)
        with self.assertRaises(ValueError):
            validate_pair(self.base, replace(self.next, license_public=self.base.update_public), now=self.now)

    def test_tampered_signature_or_expired_manifest(self):
        another = Ed25519PrivateKey.generate()
        with self.assertRaises(signed.SignedUpdateError):
            validate_pair(self.base, self.make(65182, "0.69.3", signing_key=another), now=self.now)
        with self.assertRaises(signed.SignedUpdateError):
            validate_pair(self.base, self.make(65182, "0.69.3", expires=self.now-timedelta(seconds=1)), now=self.now)

    def test_reversed_or_mismatched_build(self):
        with self.assertRaisesRegex(ValueError, "increasing"):
            validate_pair(self.next, self.base, now=self.now)
        with self.assertRaisesRegex(ValueError, "version/build"):
            validate_pair(self.base, replace(self.next, build=65183), now=self.now)

    def test_cross_origin_and_tampered_archive(self):
        with self.assertRaises(signed.SignedUpdateError):
            validate_pair(self.base, self.make(65182, "0.69.3", origin="https://not-approved.example.invalid"), now=self.now)
        self.next.package.write_bytes(b"x" * signed.MIN_ASSET)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            validate_pair(self.base, self.next, now=self.now)

    def test_not_a_production_endpoint(self):
        with self.assertRaisesRegex(ValueError, "fixed invalid"):
            validate_pair(self.base, replace(self.next, update_manifest_url="https://somewhere.example.test/latest.json"), now=self.now)


if __name__ == "__main__":
    unittest.main()
