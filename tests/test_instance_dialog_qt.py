"""Qt offscreen regression of the actual CasesTab search action and modal result."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from courtmon import monitor, sudrf
from courtmon.ui_main import CasesTab


class SearchTabFixture(QWidget):
    def __init__(self):
        super().__init__()
        self.base = dict(id=1, court_id=None)
        self.db = SimpleNamespace(case=lambda _cid: self.base)
        self.refreshed = 0
        self.checked = []

    def current_id(self):
        return 1

    def refresh(self):
        self.refreshed += 1

    def _check(self, ids):
        self.checked.append(ids)


class InstanceDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tab = SearchTabFixture()

    def tearDown(self):
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        self.tab.close()
        self.tab.deleteLater()
        self.app.processEvents()

    def run_dialog(self, result, choice=QMessageBox.Ok):
        state = {}
        def inspect():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QMessageBox):
                state["error"] = "Qt message box not present"
                if dialog:
                    dialog.reject()
                return
            state.update(text=dialog.text(), info=dialog.informativeText(),
                         detail=dialog.detailedText(), icon=dialog.icon(),
                         format=dialog.textFormat(),
                         cursor=QApplication.overrideCursor() is not None,
                         default=dialog.standardButton(dialog.defaultButton()) if dialog.defaultButton() else None)
            button = dialog.button(choice)
            if button:
                button.click()
            else:
                state["error"] = f"Missing button: {choice}"
                dialog.reject()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(inspect)
        with patch.object(sudrf, "Session", return_value=object()), patch.object(monitor, "find_all_instances", return_value=result), patch.object(monitor, "add_linked_case", side_effect=lambda *args: int(args[-1].number.split("-")[-1])) as add:
            try:
                timer.start(0)
                CasesTab.find_appeal(self.tab)
            finally:
                timer.stop()
            count = add.call_count
        self.assertNotIn("error", state)
        self.assertFalse(state["cursor"], "busy cursor must be restored before modal")
        self.assertIsNone(QApplication.overrideCursor())
        return state, count

    def test_partial_empty_is_warning_not_global_negative_and_all_errors_visible(self):
        errors = [f"source-{n:02}" for n in range(12)]
        state, count = self.run_dialog(([], errors))
        self.assertEqual(state["icon"], QMessageBox.Warning)
        self.assertIn("не полностью", state["text"])
        self.assertIn("не подтверждено", state["info"])
        self.assertIn("source-11", state["detail"])
        self.assertEqual(sum(f"source-{n:02}" in state["detail"] for n in range(12)), 12)
        self.assertEqual(count, 0)
        self.assertEqual(self.tab.checked, [])

    def test_empty_complete_only_claims_checked_sources(self):
        state, count = self.run_dialog(([], []))
        self.assertEqual(state["icon"], QMessageBox.Information)
        self.assertIn("проверенных источниках", state["text"])
        self.assertEqual(count, 0)

    def test_partial_results_confirm_all_not_just_preview(self):
        found = [(dict(name="<b>synthetic court</b>"), f"https://example.invalid/{n}",
                  SimpleNamespace(number=f"case-{n:02}", title="fixture")) for n in range(12)]
        errors = [f"error-{n:02}" for n in range(11)]
        state, count = self.run_dialog((found, errors), QMessageBox.Yes)
        self.assertEqual(state["icon"], QMessageBox.Warning)
        self.assertEqual(state["format"], Qt.PlainText)
        self.assertEqual(state["default"], QMessageBox.No)
        self.assertIn("12", state["text"])
        self.assertIn("не полностью", state["text"])
        self.assertIn("case-11", state["detail"])
        self.assertIn("error-10", state["detail"])
        self.assertEqual(count, 12)
        self.assertEqual(self.tab.refreshed, 1)
        self.assertEqual(self.tab.checked, [list(range(12))])

    def test_declining_results_keeps_register_untouched(self):
        found = [(dict(name="fixture"), "https://example.invalid/1",
                  SimpleNamespace(number="case-01", title="fixture"))]
        state, count = self.run_dialog((found, []), QMessageBox.No)
        self.assertEqual(state["icon"], QMessageBox.Question)
        self.assertEqual(count, 0)
        self.assertEqual(self.tab.checked, [])

    def test_unexpected_error_restores_cursor_before_propagating(self):
        with patch.object(sudrf, "Session", return_value=object()), patch.object(monitor, "find_all_instances", side_effect=RuntimeError("fixture")):
            with self.assertRaises(RuntimeError):
                CasesTab.find_appeal(self.tab)
        self.assertIsNone(QApplication.overrideCursor())


if __name__ == "__main__":
    unittest.main()

