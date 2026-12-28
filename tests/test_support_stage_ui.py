"""Offline Qt coverage of support actions. No DB, HTTP or report file."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import courtmon
from courtmon import ui_personal_diagnostics as ui
from PySide6.QtWidgets import QApplication


class SupportStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
                cls.app = QApplication([])
        else:
            cls.app = QApplication.instance()

    def setUp(self):
        self.post = Mock()
        license_stub = SimpleNamespace(COMMERCIAL_BUILD=True, _account_post=self.post,
            install_id=lambda db: "synthetic-device", _secure_account_token=lambda db: "fixture")
        self.enterContext(patch.object(courtmon, "license", license_stub, create=True))
        self.enterContext(patch.object(ui, "Database"))
        self.mail = self.enterContext(patch.object(ui.diag, "email_envelope"))
        body = ui.diag._report_body
        self.enterContext(patch.object(ui.diag, "_report_body", side_effect=lambda events, **kw:
            body(events, version="0.69.3", build=211, os_family="windows", os_build="10")))
        self.choose = self.enterContext(patch.object(ui.QFileDialog, "getSaveFileName",
                                                    return_value=("fixture.json", "")))
        self.output = self.enterContext(patch.object(ui, "QSaveFile"))
        self.dialog = ui.SupportReportDialog(SimpleNamespace(path="unused"))
        self.addCleanup(self.dialog.deleteLater)

    def test_mail_unavailable_even_after_consent(self):
        d = self.dialog
        d.prepare_button.click()
        self.assertIn("не отправлено", d.status.text())
        self.assertIn("недоступ", d.status.text())
        self.assertFalse(d.send_button.isEnabled())
        d.consent.click()
        self.assertTrue(d.send_button.isEnabled())
        self.assertFalse(d.mail_button.isEnabled())
        self.assertIn("недоступ", d.mail_button.text())
        with patch.object(ui, "_ReportWorker") as worker:
            d.mail_button.click()
            d._start(True)
            worker.assert_not_called()
        self.mail.assert_not_called()
        self.post.assert_not_called()
        self.choose.assert_not_called()
        self.output.assert_not_called()

    def _direct(self, exact):
        d = self.dialog
        d.prepare_button.click()
        preview = json.loads(d.payload.toPlainText())
        ack = "11111111-1111-4111-8111-111111111111"
        echo = preview if exact else dict(preview, consent=1)
        self.post.return_value = (200, {"report_id": ack, "report": echo})
        d.send_button.click()
        self.assertIsNone(d.worker)
        d.consent.click()
        d.send_button.click()
        self.assertTrue(d.worker.wait(3000))
        self.app.processEvents()
        self.assertIsNone(d.worker)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[1], "/api/account/desktop/support/reports")
        self.assertEqual(self.post.call_args.args[2]["report"], preview)
        self.assertIs(preview["consent"], True)
        self.assertFalse(d.mail_button.isEnabled())
        self.mail.assert_not_called()
        self.choose.assert_not_called()
        self.assertEqual(ack in d.status.text(), exact)
        self.assertEqual("Отчёт принят" in d.status.text(), exact)

    def test_direct_exact_ack(self):
        self._direct(True)

    def test_direct_wrong_echo(self):
        self._direct(False)

    def test_local_file_is_explicit_and_unsubmitted(self):
        d = self.dialog
        d.prepare_button.click()
        d.consent.click()
        d.local_prepare_button.click()
        self.assertFalse(d.consent.isChecked())
        self.assertFalse(d.send_button.isEnabled())
        self.assertTrue(d.mail_button.isHidden())
        self.choose.assert_not_called()
        self.output.assert_not_called()
        data = d.payload.toPlainText().encode()
        self.assertIs(json.loads(data)["submitted"], False)
        self.output.return_value.write.return_value = len(data)
        d.save_local_button.click()
        self.choose.assert_called_once()
        self.output.return_value.write.assert_called_once_with(data)
        self.output.return_value.commit.assert_called_once()
        self.assertIn("не отправ", d.status.text())
        self.assertIn("номер обращения не", d.status.text())
        self.post.assert_not_called()
        self.mail.assert_not_called()
