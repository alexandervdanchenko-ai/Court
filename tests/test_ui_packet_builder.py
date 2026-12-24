"""Synthetic local files only. Exercise the actual Qt editor and worker queue."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QFileDialog
from PySide6.QtCore import QCoreApplication, QEvent
from courtmon import form_packet as packet, ui_jobs
from courtmon.ui_form_packet import PacketDialog
from courtmon.ui_packet_builder import PacketBuilder


class BuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "Учебное дело"
        self.folder.mkdir()
        self.plan = self.folder / "Опись.json"
        self.parent = PacketDialog()
        self.parent.show()
        self.parent.create.click()
        self.editor = self.parent.findChild(PacketBuilder)
        self.assertTrue(self.editor.isVisible())

    def wait(self):
        end = time.monotonic() + 5
        while ui_jobs.busy() or self.parent.busy:
            self.assertLess(time.monotonic(), end)
            self.app.processEvents()
            time.sleep(.002)
        self.app.processEvents()

    def tearDown(self):
        self.wait()
        self.parent.close()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def files(self, *names):
        paths = []
        for name in names:
            path = self.folder / name
            path.write_bytes(("fixture-" + name).encode())
            paths.append(str(path))
        self.select(paths)

    def select(self, paths):
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(paths, "")):
            self.editor.add_files()

    def sign(self, path):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.editor.sign()

    def role(self, row, name):
        combo = self.editor.table.cellWidget(row, 1)
        combo.setCurrentIndex(combo.findData(name))

    def scan(self, error=None):
        self.editor.scan.click()
        self.wait()
        msg = self.editor.status.toPlainText()
        self.assertEqual(self.editor.save.isEnabled(), error is None, msg)
        if error:
            self.assertIn(error, msg)
        self.assertFalse(self.plan.exists())

    def test_roundtrip(self):
        self.files("Claim.pdf", "Расчёт № 2.pdf", "Доверенность.pdf", "fee.pdf")
        e = self.editor
        e.representative.click()
        e.fee.setCurrentIndex(e.fee.findData("receipt"))
        self.role(2, "authority")
        self.role(3, "receipt")
        signature = self.folder / "Иск.sig"
        signature.write_bytes(b"fixture-signature")
        self.sign(signature)
        self.scan()
        self.assertIn("Всего файлов — 5", e.status.toPlainText())
        expected = e.inventory()
        e.save.click()
        self.wait()
        raw = self.plan.read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw), expected)
        self.assertNotIn(str(self.root), raw)
        self.assertIn("Иск.sig", self.parent.view.toPlainText())
        self.assertFalse(self.plan.with_suffix(".sha256").exists())
        self.parent.confirm.click()
        self.parent.record.click()
        self.wait()
        self.assertEqual(packet.check(self.plan), 5)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.plan), "")):
            self.parent.pick.click()
        self.wait()
        self.parent.verify.click()
        self.wait()
        self.assertIn("совпали", self.parent.status.toPlainText())

    def test_empty_file(self):
        self.files("empty.pdf")
        (self.folder / "empty.pdf").write_bytes(b"")
        self.scan("пустой")

    def test_duplicate_bytes(self):
        self.files("one", "two")
        (self.folder / "two").write_bytes((self.folder / "one").read_bytes())
        self.scan("совпадает")

    def test_duplicate_signature(self):
        self.files("one")
        self.sign(self.folder / "one")
        self.scan("совпадает")
        self.editor.unsign()
        self.scan()

    def test_missing_main(self):
        self.files("one")
        self.role(0, "attachment")
        self.scan("основной")

    def test_two_main(self):
        self.files("one", "two")
        self.role(1, "main")
        self.scan("основной")

    def test_missing_authority(self):
        self.files("one")
        self.editor.representative.click()
        self.scan("полномочиях")

    def test_missing_fee(self):
        self.files("one")
        for code in ("receipt", "exemption", "motion"):
            self.editor.fee.setCurrentIndex(self.editor.fee.findData(code))
            self.scan("госпошлине")

    def test_replaced_after_review(self):
        self.files("one")
        self.scan()
        (self.folder / "one").write_bytes(b"replacement")
        self.editor.save.click()
        self.wait()
        self.assertIn("изменились", self.editor.status.toPlainText())
        self.assertFalse(self.plan.exists())
        self.assertFalse(self.editor.save.isEnabled())

    def test_review_invalidated(self):
        self.files("one", "two")
        self.scan()
        self.role(1, "authority")
        self.assertFalse(self.editor.save.isEnabled())
        self.scan()
        self.editor.name.setText("new.json")
        self.assertFalse(self.editor.save.isEnabled())
        self.scan()
        self.editor.remove()
        self.assertFalse(self.editor.save.isEnabled())

    def test_cancel_no_writes(self):
        self.select([])
        self.assertFalse(self.editor.scan.isEnabled())
        self.files("one")
        self.sign("")
        self.scan()
        self.editor.cancel.click()
        self.wait()
        self.assertIsNone(self.parent.path)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "one"])

    def test_read_denied(self):
        self.files("private")
        with patch.object(packet.os, "open", side_effect=PermissionError("SECRET")):
            self.scan("недоступен")
        self.assertNotIn("SECRET", self.editor.status.toPlainText())

    def test_write_denied(self):
        self.files("one")
        self.scan()
        original = os.open
        def deny_write(name, flags, *args):
            if flags & os.O_CREAT:
                raise PermissionError("SECRET")
            return original(name, flags, *args)
        with patch.object(packet.os, "open", side_effect=deny_write):
            self.editor.save.click()
            self.wait()
        self.assertIn("создать", self.editor.status.toPlainText())
        self.assertNotIn("SECRET", self.editor.status.toPlainText())
        self.assertFalse(self.plan.exists())

    def test_folder_isolation(self):
        self.files("one")
        outside = self.root / "second"
        outside.write_bytes(b"external")
        self.select([str(outside)])
        self.assertEqual(self.editor.table.rowCount(), 1)
        self.sign(outside)
        self.assertNotIn("signature", self.editor.inventory()["documents"][0])
        self.editor.name.setText("../escape.json")
        self.scan("имя")
        self.assertFalse((self.root / "escape.json").exists())

    def test_existing_proof(self):
        self.files("one")
        proof = self.plan.with_suffix(".sha256")
        proof.write_bytes(b"untouched")
        self.scan("уже существует")
        self.assertEqual(proof.read_bytes(), b"untouched")

    def test_collision_at_save(self):
        self.files("one")
        self.scan()
        self.plan.write_bytes(b"first")
        self.editor.save.click()
        self.wait()
        self.assertEqual(self.plan.read_bytes(), b"first")
        self.assertIn("уже существует", self.editor.status.toPlainText())

    def test_english_name_and_isolation(self):
        self.files("main.txt")
        self.editor.name.setText("inventory.json")
        self.scan()
        self.editor.save.click()
        self.wait()
        self.assertEqual(set(self.folder.iterdir()), {self.folder / "main.txt", self.folder / "inventory.json"})
        self.assertEqual(self.parent.path, self.folder / "inventory.json")
        self.assertEqual(list(self.root.iterdir()), [self.folder])
