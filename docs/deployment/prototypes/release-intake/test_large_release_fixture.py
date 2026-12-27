"""Synthetic bounded streaming and restart checks, including one 120 MiB blob."""
from dataclasses import replace
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from courtmon.signed_updates import SignedUpdateError
from large_release_fixture import LargeFixtureRoot, CHUNK
import test_release_intake as fixture


class TestLargeStore(unittest.TestCase):
    def setUp(self):
        self.f = fixture.TestIntake()
        self.f.setUp()
        self.root = LargeFixtureRoot()
        self.addCleanup(self.root.__exit__, None, None, None)

    def inputs(self, build, previous, size=None, digest=None):
        self.f.payload["build"] = build
        asset = self.f.payload["assets"]["package"]
        asset["url"] = fixture.ORIGIN + f"/commercial/windows-x64/packages/b{build}/CourtMonitor-commercial-win64.zip"
        asset["size"] = len(self.f.package) if size is None else size
        asset["sha256"] = hashlib.sha256(self.f.package).hexdigest() if digest is None else digest
        raw = self.f.signed()
        return replace(self.f.approve, build=build, previous_build=previous,
                       manifest_sha256=hashlib.sha256(raw).hexdigest()), raw

    def stage(self, store, build, previous):
        a, raw = self.inputs(build, previous)
        ref = f"approval-{build}"
        store.approve(a, self.f.pem, ref)
        store.stage_stream(build, ref, raw, io.BytesIO(self.f.package), fixture.NOW)
        return raw, ref

    def test_large_120_mib_roundtrip_reopen(self):
        with tempfile.TemporaryDirectory(prefix="large-synthetic-input-") as work:
            path = Path(work) / "fixture.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as z:
                with z.open("synthetic.bin", "w", force_zip64=True) as f:
                    for _ in range(120 * 1024 * 1024 // CHUNK):
                        f.write(b"F" * CHUNK)
            digest = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(CHUNK), b""):
                    digest.update(chunk)
            size = path.stat().st_size
            self.assertGreaterEqual(size, 120 * 1024 * 1024)
            approval, raw = self.inputs(42, 41, size, digest.hexdigest())
            with self.root.open(41) as s:
                s.approve(approval, self.f.pem, "approval-42")
                with path.open("rb") as f:
                    result = s.stage_stream(42, "approval-42", raw, f, fixture.NOW)
                self.assertEqual(result.package_size, size)
                self.assertIsNone(s.read_current(fixture.NOW))
                self.assertLess(len(s._db.execute("SELECT package FROM artifacts").fetchone()[0]), 256)
            with self.root.open(41) as s:
                s.promote(42, "approval-42", fixture.NOW)
            with self.root.open(41) as s:
                self.assertEqual(s.read_current(fixture.NOW)[1].package_sha256, digest.hexdigest())

    def test_wrong_bytes_leave_no_blob(self):
        a, raw = self.inputs(42, 41)
        with self.root.open(41) as s:
            s.approve(a, self.f.pem, "approval-42")
            with self.assertRaises(SignedUpdateError):
                s.stage_stream(42, "approval-42", raw, io.BytesIO(self.f.package[:-1]), fixture.NOW)
            self.assertEqual(list(s._blobs.iterdir()), [])

    def test_immutable_version(self):
        with self.root.open(41) as s:
            raw, ref = self.stage(s, 42, 41)
            with self.assertRaises(SignedUpdateError):
                s.stage_stream(42, ref, raw, io.BytesIO(self.f.package), fixture.NOW)
            self.assertEqual(s._path(42).stat().st_size, len(self.f.package))

    def test_interrupted_transaction_cleans_only_uncommitted_blob(self):
        a, raw = self.inputs(42, 41)
        with self.root.open(41) as s:
            s.approve(a, self.f.pem, "approval-42")
            with patch.object(s, "_append", side_effect=OSError("fixture disk failure")):
                with self.assertRaises(OSError):
                    s.stage_stream(42, "approval-42", raw, io.BytesIO(self.f.package), fixture.NOW)
            self.assertEqual(list(s._blobs.iterdir()), [])
        with self.root.open(41) as s:
            self.assertEqual(["approve"], [e.action for e in s.history()])

    def test_orphan_restart_requires_explicit_quarantine(self):
        with self.root.open(41) as s:
            raw, ref = self.stage(s, 42, 41)
            s.promote(42, ref, fixture.NOW)
            # Synthetic lost process after linking file, before metadata commit.
            s._path(43).write_bytes(self.f.package)
        with self.assertRaises(SignedUpdateError):
            self.root.open(41)
        with self.root.open(41, recover_uncommitted=True) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw)
            self.assertFalse(s._path(43).exists())
            self.assertEqual(len(s.recovery_history()), 1)
            self.assertEqual(s.history()[-1].action, "promote")
        with self.root.open(41) as s:
            self.assertEqual(len(s.recovery_history()), 1)
            self.assertEqual(s.read_current(fixture.NOW)[0], raw)

    def test_missing_referenced_blob_refuses_reopen(self):
        with self.root.open(41) as s:
            self.stage(s, 42, 41)
            s._path(42).unlink()
        with self.assertRaises(SignedUpdateError):
            self.root.open(41, recover_uncommitted=True)

    def test_before_pointer_revalidate_blob(self):
        with self.root.open(41) as s:
            _, ref = self.stage(s, 42, 41)
            p = s._path(42)
            with p.open("r+b") as f:
                f.seek(100)
                f.write(b"X")
            with self.assertRaises(SignedUpdateError):
                s.promote(42, ref, fixture.NOW)
            self.assertIsNone(s.read_current(fixture.NOW))

    def test_pointer_and_audit_atomic_on_failed_promotion(self):
        with self.root.open(41) as s:
            raw, ref = self.stage(s, 42, 41)
            s.promote(42, ref, fixture.NOW)
            _, ref2 = self.stage(s, 43, 42)
            with patch.object(s, "_append", side_effect=OSError("fixture disk failure")):
                with self.assertRaises(OSError):
                    s.promote(43, ref2, fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw)
            self.assertEqual(s.history()[-1].action, "stage")

    def test_recovery_reconciles_quarantine_move_before_metadata_commit(self):
        with self.root.open(41) as s:
            _, ref = self.stage(s, 42, 41)
            s.promote(42, ref, fixture.NOW)
            digest = hashlib.sha256(self.f.package).hexdigest()
            (s._quarantine / f"b43.zip-{digest}").write_bytes(self.f.package)
        with self.assertRaises(SignedUpdateError):
            self.root.open(41)
        with self.root.open(41, recover_uncommitted=True) as s:
            self.assertEqual(len(s.recovery_history()), 1)
            self.assertEqual(s.read_current(fixture.NOW)[1].build, 42)


if __name__ == "__main__":
    unittest.main()
