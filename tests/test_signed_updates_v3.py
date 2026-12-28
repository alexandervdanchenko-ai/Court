"""V3 verification and isolated history tests with ephemeral keys and no network."""
import base64
import hashlib
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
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

    def test_expiry_is_exclusive(self):
        p = payload()
        raw = self.signed(p)
        expiry = NOW + timedelta(hours=24)
        def check(seconds):
            return S.verify_manifest(raw, self.pub, URL, 41,
                now=expiry + timedelta(seconds=seconds), expected_stream=STREAM)
        self.assertEqual(check(-1), p)
        for seconds in (0, 1):
            with self.subTest(seconds=seconds), self.assertRaises(S.SignedUpdateError):
                check(seconds)

    def test_exact_168_hour_validity_limit(self):
        p = payload()
        limit = NOW + timedelta(hours=168)
        p["expires_at"] = limit.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(self.verify(p), p)
        p["expires_at"] = (limit + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(S.SignedUpdateError):
            self.verify(p)

    def test_exact_five_minute_future_issue_limit(self):
        p = payload()
        limit = NOW + timedelta(minutes=5)
        p["issued_at"] = limit.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(self.verify(p), p)
        p["issued_at"] = (limit + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(S.SignedUpdateError):
            self.verify(p)

    def test_expired_v3_history_only_allows_rollback(self):
        from courtmon import build_config as cfg, commercial_install as install
        from courtmon import layout, paths, product_scope as scope

        class Clock(datetime):
            instant = NOW

            @classmethod
            def now(cls, tz=None):
                return cls.instant.astimezone(tz)

        def stage(build):
            p = payload()
            p["build"] = build
            vid = layout.vid_for(p["version"], build)
            folder = lab / vid
            launcher = folder / layout.LAUNCHER_IN_VERSION
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes(b"MZ launcher")
            exe = layout.exe_name(vid)
            (folder / exe).write_bytes(b"MZ" + b"x" * 1_000_000)
            layout.make_manifest(folder, p["version"], build, exe, db_schema=10, db_min_reader=9)
            archive = S.staging_dir() / (vid + ".zip")
            with zipfile.ZipFile(archive, "x") as z:
                for item in folder.rglob("*"):
                    if item.is_file():
                        z.write(item, item.relative_to(lab).as_posix())
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            p["assets"]["package"] = dict(size=archive.stat().st_size, sha256=digest,
                url=S.stream_package_url(URL, STREAM, build, digest))
            S._sidecar(archive).write_bytes(self.signed(p).encode())
            return archive, vid

        def seed_files(archive, vid):
            root = scope.local_root()
            shutil.copytree(lab / vid, root / layout.VERSIONS / vid)
            shutil.copyfile(lab / vid / layout.LAUNCHER_IN_VERSION, root / layout.LAUNCHER_NAME)
            setup = root / install.HISTORY / (".setup-" + vid)
            setup.mkdir(parents=True)
            shutil.copyfile(archive, setup / "package.zip")
            shutil.copyfile(S._sidecar(archive), setup / "manifest.json")
            return root

        with tempfile.TemporaryDirectory() as tmp, patch.multiple(cfg, COMMERCIAL_BUILD=True,
                UPDATE_PUBLIC_KEY_PEM=self.pub, UPDATE_MANIFEST_URL=URL, UPDATE_EXPECTED_STREAM=STREAM), \
                patch.object(S, "datetime", Clock), patch.dict(os.environ, LOCALAPPDATA=tmp), \
                patch.object(paths, "documents_dir", return_value=Path(tmp) / "documents"):
            lab = Path(tmp)
            os.environ.pop(scope.home_env(), None)
            checks = [lambda *_: None]
            first, old = stage(41)
            root = seed_files(first, old)
            self.assertEqual(install.seed_initial(root, old, 41), old)
            update, current = stage(42)
            pending, future = stage(43)
            self.assertEqual(install.activate(update, root, old, 41, checks), current)
            Clock.instant = NOW + timedelta(hours=24, seconds=1)
            for vid in (old, current):
                raw = (root / install.HISTORY / vid / "manifest.json").read_bytes()
                with self.assertRaises(S.SignedUpdateError):
                    S.verify_fresh_manifest(raw, 0)
            with self.assertRaises(S.SignedUpdateError):
                install.activate(pending, root, current, 42, checks)
            self.assertEqual(layout.read_pointer(root), current)
            self.assertFalse((root / install.HISTORY / future).exists())
            self.assertEqual(install.rollback(root, checks), (current, old))
            self.assertEqual(install.verify_active_history(root), old)
            self.assertIn(current, layout.read_rejected(root))
            with patch.dict(os.environ, LOCALAPPDATA=str(lab / "clean")):
                clean = seed_files(first, old)
                with self.assertRaises(S.SignedUpdateError):
                    install.seed_initial(clean, old, 41)
                self.assertFalse((clean / layout.POINTER).exists())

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
