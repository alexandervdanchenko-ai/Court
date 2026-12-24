"""Simulate local changes during a checksum comparison, without timing sleeps."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from courtmon import form_packet as packet


class ProofSnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "plan.json"
        self.proof = self.plan.with_suffix(".sha256")
        self.data = dict(representative=False, fee="none", documents=[dict(role="main", file="one")])
        self.plan.write_text(json.dumps(self.data), encoding="utf-8")
        (self.root / "one").write_bytes(b"fixture")
        packet.check(self.plan, True)

    def verify_during(self, change):
        digest = packet._digest
        def read(path, budget):
            change()
            return digest(path, budget)
        with patch.object(packet, "_digest", read), self.assertRaises(packet.CliError):
            packet.check(self.plan)

    def test_removed_proof(self):
        self.verify_during(self.proof.unlink)

    def test_altered_proof(self):
        self.verify_during(lambda: self.proof.write_bytes(b"replacement"))

    def test_swapped_proof_same_bytes(self):
        other = self.root / "copy"
        other.write_bytes(self.proof.read_bytes())
        self.verify_during(lambda: other.replace(self.proof))

    def test_altered_inventory(self):
        self.verify_during(lambda: self.plan.write_text("{}", encoding="utf-8"))

    def test_preview_remains_independent(self):
        self.proof.unlink()
        self.assertEqual(len(packet.preview(self.plan)[1]), 2)
        self.assertFalse(self.proof.exists())
