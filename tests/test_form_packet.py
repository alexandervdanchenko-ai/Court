from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from courtmon import form_packet as packet


class PacketTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = self.root / "опись.json"
        self.proof = self.plan.with_suffix(".sha256")
        self.docs = [{"role": "main", "file": "Иск.pdf", "signature": "Иск.sig"},
                     {"role": "authority", "file": "Полномочия.pdf"},
                     {"role": "receipt", "file": "Квитанция.pdf"}]
        for doc in self.docs:
            for field in ("file", "signature"):
                if field in doc:
                    (self.root / doc[field]).write_text(doc[field], encoding="utf-8")
        self.save()

    def save(self, fee="receipt", representative=True):
        self.plan.write_text(json.dumps(dict(documents=self.docs, fee=fee, representative=representative)),
                             encoding="utf-8")

    def record(self):
        return packet.check(self.plan, True)

    def test_roundtrip(self):
        self.assertEqual(self.record(), 4)
        self.assertEqual(packet.check(self.plan), 4)
        self.assertEqual(len(self.proof.read_text("ascii").splitlines()), 5)

    def test_personal(self):
        self.docs = [self.docs[0]]
        del self.docs[0]["signature"]
        self.save("none", False)
        self.assertEqual(self.record(), 1)

    def test_fee(self):
        for mode in ("exemption", "motion"):
            self.save(mode)
            with self.assertRaisesRegex(packet.CliError, "пошлине"):
                self.record()

    def test_authority(self):
        del self.docs[1]
        self.save()
        with self.assertRaisesRegex(packet.CliError, "полномочиях"):
            self.record()

    def test_main(self):
        for role in ("attachment", "main"):
            self.docs[0]["role"] = role
            self.docs[1]["role"] = role
            self.save("none", False)
            with self.assertRaisesRegex(packet.CliError, "основной"):
                self.record()

    def test_missing_and_private(self):
        (self.root / "Иск.sig").unlink()
        (self.root / "Квитанция.pdf").unlink()
        output = StringIO()
        with redirect_stderr(output):
            self.assertEqual(packet.main([str(self.plan), "--record"]), 2)
        self.assertIn("Подпись к документу № 1", output.getvalue())
        self.assertIn("Документ № 3", output.getvalue())
        self.assertNotIn("Квитанция", output.getvalue())
        self.assertNotIn(str(self.root), output.getvalue())
        self.assertFalse(self.proof.exists())

    def test_modified_bytes(self):
        self.record()
        (self.root / "Иск.sig").write_bytes(b"changed")
        with self.assertRaisesRegex(packet.CliError, "Подпись.*изменилось"):
            packet.check(self.plan)

    def test_changed_roles(self):
        self.record()
        self.save("none", False)
        with self.assertRaisesRegex(packet.CliError, "Изменилась опись"):
            packet.check(self.plan)

    def test_duplicate_content(self):
        (self.root / "Иск.sig").write_bytes((self.root / "Иск.pdf").read_bytes())
        with self.assertRaisesRegex(packet.CliError, "совпадает"):
            self.record()

    def test_no_overwrite(self):
        self.proof.write_bytes(b"first")
        with self.assertRaises(packet.CliError):
            self.record()
        self.assertEqual(self.proof.read_bytes(), b"first")

    def test_cannot_check_without_proof(self):
        with self.assertRaises(packet.CliError):
            packet.check(self.plan)
        self.assertFalse(self.proof.exists())

    def test_unsafe_names(self):
        for name in ("../case", r"..\case", "C:case", "/case", "NUL.pdf", "опись.json",
                     "file:stream", "file.", "тест ", "COM1 .pdf", "", None):
            with self.subTest(name=name):
                self.docs[0]["file"] = name
                self.save()
                with self.assertRaises(packet.CliError):
                    self.record()

    def test_bad_plan(self):
        for raw in ('{"fee":1,"fee":2}', 'null', '[]', '{}', '{'):
            self.plan.write_text(raw, encoding="utf-8")
            with self.assertRaises(packet.CliError):
                self.record()

    def test_empty(self):
        (self.root / "Иск.pdf").write_bytes(b"")
        with self.assertRaisesRegex(packet.CliError, "пустой"):
            self.record()

    def test_total_limit(self):
        with patch.object(packet, "MAX_BYTES", (self.root / "Иск.pdf").stat().st_size):
            with self.assertRaisesRegex(packet.CliError, "лимит"):
                self.record()

    def test_changed_earlier_file(self):
        original = packet._digest
        def read(path, budget):
            if path.name == "Квитанция.pdf":
                (self.root / "Иск.pdf").write_bytes(b"x")
            return original(path, budget)
        with patch.object(packet, "_digest", read):
            with self.assertRaisesRegex(packet.CliError, "до завершения"):
                self.record()
        self.assertFalse(self.proof.exists())
