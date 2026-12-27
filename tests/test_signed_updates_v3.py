"""V3 verifier-only tests using ephemeral Ed25519 keys; no network or activation."""
import base64
import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import signed_updates as S

BASE = "https://updates.example.invalid/updates/v3/courtmonitor-commercial/windows/x64/beta"
URL = BASE + "/manifest.json"
STREAM = ("courtmonitor-commercial", "windows", "x64", "beta")
NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)


def payload():
    return {"format": S.STREAM_FORMAT, "product": STREAM[0], "platform": STREAM[1],
        "architecture": STREAM[2], "channel": STREAM[3], "artifact_kind": S.STREAM_ARTIFACT_KIND,
        "build": 42, "version": "0.69.4",
        "issued_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (NOW + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": "Synthetic fixture",
        "assets": {"package": {"url": BASE + "/b42/" + hashlib.sha256(b"synthetic").hexdigest() + "/CourtMonitor-commercial-win64.zip",
            "size": 1_000_000, "sha256": hashlib.sha256(b"synthetic").hexdigest()}}}


class V3VerifierTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

    def signed(self, p):
        return json.dumps({"payload": p, "signature": base64.b64encode(
            self.key.sign(S.canonical(p))).decode("ascii")})

    def verify(self, p, current=41, stream=STREAM):
        return S.verify_manifest(self.signed(p), self.pub, URL, current,
            now=NOW, expected_stream=stream)

    def test_valid_and_equal_metadata(self):
        for current in (41, 42):
            self.assertEqual(self.verify(payload(), current)["build"], 42)

    def test_older_manifest(self):
        with self.assertRaises(S.SignedUpdateError):
            self.verify(payload(), 43)

    def test_bad_current_build(self):
        for current in (True, None, "41", -1, 2**31):
            with self.subTest(current=current), self.assertRaises(S.SignedUpdateError):
                self.verify(payload(), current)

    def test_wrong_stream_even_signed(self):
        for field, value in (("product", "courtmonitor-personal"),
            ("platform", "macos"), ("architecture", "arm64"),
            ("channel", "stable"), ("channel", "internal"),
            ("channel", "development"), ("channel", [])):
            with self.subTest(field=field, value=value), self.assertRaises(S.SignedUpdateError):
                self.verify(dict(payload(), **{field: value}))

    def test_wrong_artifact_kind(self):
        with self.assertRaises(S.SignedUpdateError):
            self.verify(dict(payload(), artifact_kind="public-installer"))

    def test_wrong_expected_stream(self):
        for stream in (("courtmonitor-commercial", "macos", "arm64", "beta"),
            ("courtmonitor-commercial", "windows", "arm64", "beta"),
            list(STREAM), ("courtmonitor-commercial", "windows", "x64", "unknown")):
            with self.subTest(stream=stream), self.assertRaises(S.SignedUpdateError):
                self.verify(payload(), stream=stream)

    def test_legacy_client_rejects_v3(self):
        with self.assertRaises(S.SignedUpdateError):
            self.verify(payload(), stream=None)

    def test_v1_v2_behavior_without_stream(self):
        for fmt in (S.FORMAT, S.PACKAGE_ONLY_FORMAT):
            p = payload()
            for field in ("product", "platform", "architecture", "artifact_kind"):
                del p[field]
            p["format"], p["channel"] = fmt, S.CHANNEL
            if fmt == S.FORMAT:
                p["assets"]["exe"] = dict(p["assets"]["package"], url="https://updates.example.invalid/42.exe")
            self.assertEqual(self.verify(p, 42, None)["build"], 42)
            with self.assertRaises(S.SignedUpdateError):
                self.verify(p)

    def test_asset_bounds(self):
        for field, value in (("size", 0), ("size", True), ("sha256", "bad"),
            ("url", "https://different.example.invalid/42.zip")):
            p = payload()
            p["assets"]["package"][field] = value
            with self.subTest(field=field), self.assertRaises(S.SignedUpdateError):
                self.verify(p)

    def test_extra_field(self):
        with self.assertRaises(S.SignedUpdateError):
            self.verify(dict(payload(), rollback=True))

    def test_wrong_immutable_paths(self):
        for suffix in ("/42.zip", "/b43/" + "a" * 64 + "/CourtMonitor-commercial-win64.zip",
            "/b42/" + "a" * 64 + "/CourtMonitor-commercial-win64.zip",
            "/b42/../42.zip", "/b42/%34%32.zip"):
            p = payload()
            p["assets"]["package"]["url"] = BASE + suffix
            with self.subTest(suffix=suffix), self.assertRaises(S.SignedUpdateError):
                self.verify(p)
        p = payload()
        with self.assertRaises(S.SignedUpdateError):
            S.verify_manifest(self.signed(p), self.pub, BASE + "/wrong.json", 41,
                now=NOW, expected_stream=STREAM)

    def test_installed_identity(self):
        p = self.verify(payload(), 42)
        asset = p["assets"]["package"]
        identity = (42, p["version"], asset["size"], asset["sha256"])
        self.assertEqual(S.verify_installed_identity(p, 42, identity), "same_build")
        for invalid in (None, (True, *identity[1:]), (42, "wrong", *identity[2:]),
            (42, identity[1], 0, identity[3]), (42, identity[1], identity[2], "0" * 64)):
            with self.subTest(invalid=invalid), self.assertRaises(S.SignedUpdateError):
                S.verify_installed_identity(p, 42, invalid)
        self.assertEqual(S.verify_installed_identity(p, 41, None), "newer")
        with self.assertRaises(S.SignedUpdateError):
            S.verify_installed_identity(p, 43, identity)

    def test_expired(self):
        p = payload()
        p["issued_at"] = (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        p["expires_at"] = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(S.SignedUpdateError):
            self.verify(p)

    def test_tampered_signature(self):
        envelope = json.loads(self.signed(payload()))
        envelope["payload"]["channel"] = "stable"
        with self.assertRaises(S.SignedUpdateError):
            S.verify_manifest(json.dumps(envelope), self.pub, URL, 41, now=NOW,
                expected_stream=STREAM[:3] + ("stable",))


if __name__ == "__main__":
    unittest.main()
