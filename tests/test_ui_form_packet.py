"""Synthetic Qt interaction only. No account, browser, working database or network."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton
from PySide6.QtCore import QCoreApplication, QEvent

from courtmon import form_packet, ui_gas, ui_jobs, ui_windows
from courtmon.ui_form_packet import PacketDialog


class PacketWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "Иск.pdf"
        self.file.write_bytes(b"synthetic")
        self.plan = self.root / "опись.json"
        self.plan.write_text(json.dumps(dict(representative=False, fee="none",
            documents=[dict(role="main", file=self.file.name)])), encoding="utf-8")
        self.proof = self.plan.with_suffix(".sha256")
        self.dlg = PacketDialog()
        self.dlg.show()

    def tearDown(self):
        self.wait()
        self.dlg.close()
        self.dlg.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def wait(self):
        limit = time.monotonic() + 5
        while self.dlg.busy or ui_jobs.busy():
            self.assertLess(time.monotonic(), limit)
            self.app.processEvents()
            time.sleep(.002)

    def choose(self):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.plan), "")):
            self.dlg.pick.click()
        self.wait()

    def test_tab_launch_single_window(self):
        service, db = Mock(), Mock()
        db.get_setting.return_value = ""
        with patch.object(ui_gas.GasTab, "refresh"):
            tab = ui_gas.GasTab(db, service)
        self.addCleanup(tab.deleteLater)
        button = tab.findChild(QPushButton, "gasPacketCheck")
        button.click()
        button.click()
        windows = [w for w in ui_windows.open_windows() if isinstance(w, PacketDialog)]
        for win in windows:
            win.close()
        self.assertEqual(len(windows), 1)
        db.conn.execute.assert_not_called()
        service.gas_status.emit.assert_not_called()

    def test_record_and_compare(self):
        self.choose()
        self.assertIn("Иск.pdf", self.dlg.view.toPlainText())
        self.assertFalse(self.dlg.record.isEnabled())
        self.assertFalse(self.dlg.verify.isEnabled())
        self.assertFalse(self.proof.exists())
        self.dlg.confirm.click()
        self.dlg.record.click()
        self.wait()
        self.assertTrue(self.proof.exists())
        self.assertTrue(self.dlg.verify.isEnabled())
        self.assertFalse(self.dlg.record.isEnabled())
        self.dlg.verify.click()
        self.wait()
        self.assertIn("совпали", self.dlg.status.toPlainText())

    def test_content_changed_between_preview_and_record(self):
        self.choose()
        self.file.write_bytes(b"edited")
        self.dlg.confirm.click()
        self.dlg.record.click()
        self.wait()
        self.assertFalse(self.proof.exists())
        self.assertIsNone(self.dlg.snapshot)
        self.assertIn("После просмотра", self.dlg.status.toPlainText())

    def test_changed_inventory_after_preview(self):
        self.choose()
        self.plan.write_text(self.plan.read_text(encoding="utf-8") + " ", encoding="utf-8")
        self.dlg.confirm.click()
        self.dlg.record.click()
        self.wait()
        self.assertFalse(self.proof.exists())
        self.assertFalse(self.dlg.confirm.isEnabled())

    def test_existing_proof_mismatch(self):
        form_packet.check(self.plan, True)
        before = self.proof.read_bytes()
        self.file.write_bytes(b"changed")
        self.choose()
        self.assertFalse(self.dlg.confirm.isEnabled())
        self.dlg.verify.click()
        self.wait()
        self.assertIn("изменилось", self.dlg.status.toPlainText())
        self.assertEqual(before, self.proof.read_bytes())

    def test_invalid_selection_clears_previous(self):
        self.choose()
        self.dlg.confirm.click()
        self.file.unlink()
        self.choose()
        self.assertFalse(self.dlg.confirm.isChecked())
        self.assertFalse(self.dlg.record.isEnabled())
        self.assertEqual("", self.dlg.view.toPlainText())
        self.assertNotIn(str(self.root), self.dlg.status.toPlainText())

    def test_worker_failure_is_private(self):
        with patch.object(form_packet, "preview", side_effect=RuntimeError("SECRET")):
            self.choose()
        self.assertNotIn("SECRET", self.dlg.status.toPlainText())
        self.assertTrue(self.dlg.pick.isEnabled())

    def test_start_failure(self):
        with patch.object(ui_jobs, "start", side_effect=RuntimeError("SECRET")):
            self.choose()
        self.assertIn("запустить", self.dlg.status.toPlainText())
        self.assertTrue(self.dlg.pick.isEnabled())

    def test_busy_reentrancy(self):
        gate = threading.Event()
        original = form_packet.preview
        def delayed(path):
            gate.wait(3)
            return original(path)
        with patch.object(form_packet, "preview", side_effect=delayed) as run:
            self.dlg.path = self.plan
            self.dlg._start("preview")
            try:
                self.dlg._start("preview")
                self.assertFalse(self.dlg.pick.isEnabled())
                self.dlg.close()
                self.assertTrue(self.dlg.isVisible())
            finally:
                gate.set()
            self.wait()
            self.assertEqual(run.call_count, 1)
        self.assertTrue(self.dlg.pick.isEnabled())
