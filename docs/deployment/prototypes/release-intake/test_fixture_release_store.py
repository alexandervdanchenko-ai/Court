"""Offline fixture transitions; no server or durable authorization."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import unittest
from unittest.mock import patch

from courtmon.signed_updates import SignedUpdateError
import test_release_intake as fixture
from fixture_release_store import FixtureReleaseStore


class TestStore(unittest.TestCase):
    def setUp(self):
        self.f = fixture.TestIntake()
        self.f.setUp()
        self.store = FixtureReleaseStore()
        self.addCleanup(self.store.close)

    def inputs(self, build, previous):
        self.f.payload["build"] = build
        self.f.payload["assets"]["package"]["url"] = (
            fixture.ORIGIN + f"/commercial/windows-x64/packages/b{build}/"
            "CourtMonitor-commercial-win64.zip"
        )
        raw = self.f.signed()
        approval = replace(self.f.approve, build=build, previous_build=previous,
                           manifest_sha256=hashlib.sha256(raw).hexdigest())
        return approval, raw, self.f.pem, self.f.package

    def stage(self, build, previous):
        inputs = self.inputs(build, previous)
        self.store.stage(*inputs, fixture.NOW)
        return inputs

    def test_stage_does_not_promote(self):
        a, raw, _, _ = self.stage(42, 41)
        self.assertIsNone(self.store.manifest_bytes())
        self.assertIsNone(self.store.current)
        self.assertEqual(self.store.receipts, ())
        result = self.store.promote(a, fixture.NOW)
        self.assertEqual((None, 42), (result.previous_build, result.current_build))
        self.assertEqual(raw, self.store.manifest_bytes())

    def test_stage_rejects_modified_package(self):
        a, raw, pem, b = self.inputs(42, 41)
        with self.assertRaises(SignedUpdateError):
            self.store.stage(a, raw, pem, b[:-1], fixture.NOW)
        self.assertEqual(list(self.store.root.iterdir()), [])
        self.assertIsNone(self.store.current)

    def test_immutable_version(self):
        a, raw, pem, b = self.stage(42, 41)
        with self.assertRaises(SignedUpdateError):
            self.store.stage(a, raw, pem, b, fixture.NOW)
        self.assertEqual((self.store.root / "b42" / "manifest.json").read_bytes(), raw)

    def test_revalidation_before_promotion(self):
        a, _, _, b = self.stage(42, 41)
        (self.store.root / "b42" / "package.zip").write_bytes(b[:-1])
        with self.assertRaises(SignedUpdateError):
            self.store.promote(a, fixture.NOW)
        self.assertIsNone(self.store.manifest_bytes())

    def test_reject_unapproved_or_unstaged_promotion(self):
        a, _, _, _ = self.inputs(42, 41)
        with self.assertRaises(SignedUpdateError):
            self.store.promote(a, fixture.NOW)
        self.stage(42, 41)
        with self.assertRaises(SignedUpdateError):
            self.store.promote(replace(a, version="1.2.4"), fixture.NOW)

    def test_forward_and_explicit_rollback(self):
        first, raw1, _, _ = self.stage(42, 41)
        self.store.promote(first, fixture.NOW)
        second, raw2, _, _ = self.stage(43, 42)
        receipt = self.store.promote(second, fixture.NOW)
        self.assertEqual(raw2, self.store.manifest_bytes())
        with self.assertRaises(SignedUpdateError):
            self.store.rollback(receipt, first, fixture.NOW)
        result = self.store.rollback(receipt, first, fixture.NOW, explicitly_approved=True)
        self.assertEqual(result.action, "rollback")
        self.assertEqual(raw1, self.store.manifest_bytes())
        self.assertTrue((self.store.root / "b43" / "package.zip").exists())
        with self.assertRaises(SignedUpdateError):
            self.store.rollback(receipt, first, fixture.NOW, explicitly_approved=True)

    def test_failed_pointer_replace_keeps_previous(self):
        first, raw1, _, _ = self.stage(42, 41)
        self.store.promote(first, fixture.NOW)
        second, _, _, _ = self.stage(43, 42)
        with patch("fixture_release_store.os.replace", side_effect=OSError("fixture disk failure")):
            with self.assertRaises(OSError):
                self.store.promote(second, fixture.NOW)
        self.assertEqual(self.store.current, 42)
        self.assertEqual(self.store.manifest_bytes(), raw1)
        self.assertEqual(len(self.store.receipts), 1)

    def test_expired_prior_release_not_rolled_back(self):
        first, _, _, _ = self.stage(42, 41)
        self.store.promote(first, fixture.NOW)
        second, raw2, _, _ = self.stage(43, 42)
        receipt = self.store.promote(second, fixture.NOW)
        later = datetime(2026, 12, 29, tzinfo=timezone.utc)
        with self.assertRaises(SignedUpdateError):
            self.store.rollback(receipt, first, later, explicitly_approved=True)
        self.assertEqual(raw2, self.store.manifest_bytes())

    def test_first_release_can_withdraw_with_approval(self):
        first, _, _, _ = self.stage(42, 41)
        receipt = self.store.promote(first, fixture.NOW)
        self.store.rollback(receipt, None, fixture.NOW, explicitly_approved=True)
        self.assertIsNone(self.store.current)
        self.assertIsNone(self.store.manifest_bytes())
        self.assertTrue((self.store.root / "b42").is_dir())

    def test_reject_wrong_previous_build(self):
        first, raw1, _, _ = self.stage(42, 41)
        self.store.promote(first, fixture.NOW)
        second, _, _, _ = self.stage(43, 41)
        with self.assertRaises(SignedUpdateError):
            self.store.promote(second, fixture.NOW)
        self.assertEqual(raw1, self.store.manifest_bytes())


if __name__ == "__main__":
    unittest.main()
