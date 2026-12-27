"""Synthetic close/reopen, interrupted transactions and audit consistency."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import unittest
from unittest.mock import patch

from courtmon.signed_updates import SignedUpdateError
from durable_release_fixture import FixtureRoot
import test_release_intake as fixture


class TestDurableFixture(unittest.TestCase):
    def setUp(self):
        self.f = fixture.TestIntake()
        self.f.setUp()
        self.root = FixtureRoot()
        self.addCleanup(self.root.__exit__, None, None, None)

    def inputs(self, build, previous):
        self.f.payload["build"] = build
        self.f.payload["assets"]["package"]["url"] = (
            fixture.ORIGIN + f"/commercial/windows-x64/packages/b{build}/"
            "CourtMonitor-commercial-win64.zip")
        raw = self.f.signed()
        a = replace(self.f.approve, build=build, previous_build=previous,
                    manifest_sha256=hashlib.sha256(raw).hexdigest())
        return a, raw, self.f.pem, self.f.package

    def stage(self, store, build, previous):
        a, raw, key, b = self.inputs(build, previous)
        ref = f"approval-{build}"
        store.approve(a, key, ref)
        store.stage(build, ref, raw, b, fixture.NOW)
        return raw, ref

    def test_approval_and_stage_survive_restart_without_promotion(self):
        a, raw, key, b = self.inputs(42, 41)
        with self.root.open(41) as s:
            s.approve(a, key, "approval-42")
        with self.root.open(41) as s:
            self.assertIsNone(s.read_current(fixture.NOW))
            s.stage(42, "approval-42", raw, b, fixture.NOW)
        with self.root.open(41) as s:
            self.assertIsNone(s.read_current(fixture.NOW))
            self.assertEqual(["approve", "stage"], [e.action for e in s.history()])
            event = s.promote(42, "approval-42", fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw)
            self.assertEqual(s.history()[-1], event)

    def test_stage_without_independent_approval_refused(self):
        _, raw, _, b = self.inputs(42, 41)
        with self.root.open(41) as s:
            with self.assertRaises(SignedUpdateError):
                s.stage(42, "approval-42", raw, b, fixture.NOW)
            self.assertEqual(s.history(), ())

    def test_second_approval_or_artifact_immutable_across_restart(self):
        a, raw, key, b = self.inputs(42, 41)
        with self.root.open(41) as s:
            s.approve(a, key, "approval-42")
            s.stage(42, "approval-42", raw, b, fixture.NOW)
        with self.root.open(41) as s:
            with self.assertRaises(SignedUpdateError):
                s.approve(a, key, "approval-new")
            with self.assertRaises(SignedUpdateError):
                s.stage(42, "approval-42", raw, b, fixture.NOW)

    def test_interrupted_stage_rolls_back_artifact_and_audit(self):
        a, raw, key, b = self.inputs(42, 41)
        with self.root.open(41) as s:
            s.approve(a, key, "approval-42")
            with patch.object(s, "_append", side_effect=OSError("fixture disk failure")):
                with self.assertRaises(OSError):
                    s.stage(42, "approval-42", raw, b, fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(["approve"], [e.action for e in s.history()])
            with self.assertRaises(SignedUpdateError):
                s.promote(42, "approval-42", fixture.NOW)
            s.stage(42, "approval-42", raw, b, fixture.NOW)

    def test_interrupted_promotion_preserves_prior_manifest(self):
        with self.root.open(41) as s:
            raw1, ref1 = self.stage(s, 42, 41)
            s.promote(42, ref1, fixture.NOW)
            _, ref2 = self.stage(s, 43, 42)
            with patch.object(s, "_append", side_effect=OSError("fixture disk failure")):
                with self.assertRaises(OSError):
                    s.promote(43, ref2, fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw1)
            self.assertEqual("stage", s.history()[-1].action)

    def test_rollback_after_reopen_requires_fresh_exact_transition(self):
        with self.root.open(41) as s:
            raw1, ref1 = self.stage(s, 42, 41)
            s.promote(42, ref1, fixture.NOW)
            raw2, ref2 = self.stage(s, 43, 42)
            event = s.promote(43, ref2, fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw2)
            result = s.rollback(event, "rollback-43", fixture.NOW)
        with self.root.open(41) as s:
            self.assertEqual(s.read_current(fixture.NOW)[0], raw1)
            self.assertEqual(s.history()[-1], result)
            with self.assertRaises(SignedUpdateError):
                s.rollback(event, "rollback-43-again", fixture.NOW)

    def test_expired_current_does_not_read(self):
        with self.root.open(41) as s:
            _, ref = self.stage(s, 42, 41)
            s.promote(42, ref, fixture.NOW)
        with self.root.open(41) as s:
            with self.assertRaises(SignedUpdateError):
                s.read_current(datetime(2026, 12, 29, tzinfo=timezone.utc))

    def test_reopen_mismatched_baseline_refused(self):
        with self.root.open(41):
            pass
        with self.assertRaises(SignedUpdateError):
            self.root.open(40)

    def test_integrity_mismatch_closed_on_reopen(self):
        with self.root.open(41) as s:
            _, ref = self.stage(s, 42, 41)
            s.promote(42, ref, fixture.NOW)
            # Artificial fixture corruption, never a real data path.
            s._db.execute("UPDATE meta SET current_build=NULL WHERE singleton=1")
        with self.assertRaises(SignedUpdateError):
            self.root.open(41)


if __name__ == "__main__":
    unittest.main()
