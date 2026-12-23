import copy
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from courtmon import cmdi_inventory as inventory
from courtmon.casefile_page_cache import PdfPageCacheResult
from courtmon.casefiles import PdfPageText
from courtmon.ui_cmdi_inventory import CmdiInventoryPreview


KEY = "Судебные акты/решение.pdf"
SHA = "a" * 64
OLD_SHA = "b" * 64
APP = None


def sample(label=None):
    raw = {
        KEY: {"sha256": SHA, "summary": "user summary", "keywords": ["manual"]},
        "Другой файл.pdf": {"sha256": SHA, "summary": "other record"},
    }
    extracted = PdfPageCacheResult(
        (PdfPageText(1, "text_layer", "secret synthetic text"),
         PdfPageText(2, "needs_ocr"), PdfPageText(3, "text_layer", "third page")),
        SHA, "pdf-v1|pypdf:7.4.2", False, True)
    files = inventory.link_pdf_result(raw, KEY, extracted)
    return inventory.set_page_label(files, KEY, 1, label) if label else files


class CmdiInventoryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global APP
        APP = QApplication.instance() or QApplication([])
        cls.app = APP

    def panel(self, files=None, key=KEY, enabled=True):
        widget = CmdiInventoryPreview(sample() if files is None else files, key, preview_enabled=enabled)
        self.addCleanup(widget.deleteLater)
        widget.resize(420, 540)
        widget.show()
        self.addCleanup(widget.close)
        self.app.processEvents()
        return widget

    def click_page(self, widget, page_index):
        item = widget.page_list.item(page_index)
        widget.page_list.scrollToItem(item)
        self.app.processEvents()
        rect = widget.page_list.visualItemRect(item)
        self.assertTrue(rect.isValid())
        QTest.mouseClick(widget.page_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.app.processEvents()

    def test_default_off_never_reads_inventory(self):
        class Forbidden(dict):
            def __getitem__(self, key):
                raise AssertionError("disabled preview read inventory")

        with patch.object(inventory, "view_document_status", side_effect=AssertionError("disabled")):
            widget = self.panel(Forbidden(), enabled=False)
        self.assertIn("не включён", widget.summary_label.text())
        self.assertFalse(widget.label_edit.isEnabled())
        self.assertFalse(widget.page_list.isEnabled())
        self.assertIsNone(widget.draft_record())

    def test_select_pages_counts_and_statuses_without_pdf_text(self):
        files = sample()
        with patch("courtmon.casefile_page_cache.extract_pdf_pages_cached",
                   side_effect=AssertionError("preview invoked cache")):
            widget = self.panel(files)
            self.assertEqual(widget.page_list.count(), 3)
            self.assertIn("Страниц: 3", widget.summary_label.text())
            self.assertIn("текст: 2", widget.summary_label.text())
            self.assertIn("доступность не проверялась", widget.cache_label.text())
            self.assertIn("Страница 1", widget.selected_label.text())
            self.click_page(widget, 1)
            self.assertIn("Страница 2", widget.selected_label.text())
            self.assertIn("OCR", widget.selected_label.text())
            self.click_page(widget, 2)
            self.assertIn("Страница 3", widget.selected_label.text())
        self.assertNotIn("secret synthetic text", widget.summary_label.text())
        self.assertFalse(widget.apply_button.isEnabled())

    def test_apply_manual_label_click_preserves_original_record_and_other_file(self):
        files = sample("old label")
        before = copy.deepcopy(files)
        widget = self.panel(files)
        self.assertEqual(widget.label_edit.text(), "old label")
        widget.label_edit.setFocus()
        widget.label_edit.selectAll()
        QTest.keyClicks(widget.label_edit, "new label")
        self.assertTrue(widget.apply_button.isEnabled())
        QTest.mouseClick(widget.apply_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertIn("только в предпросмотре", widget.feedback.text())
        draft = widget.draft_record()
        self.assertEqual(draft[inventory.MANUAL_FIELD][SHA]["1"], "new label")
        self.assertEqual(draft["summary"], "user summary")
        self.assertEqual(files, before)
        self.assertIn("есть метка", widget.page_list.item(0).text())
        self.click_page(widget, 1)
        self.assertEqual(widget.label_edit.text(), "")
        self.click_page(widget, 0)
        self.assertEqual(widget.label_edit.text(), "new label")

    def test_unsaved_label_blocks_page_switch_then_cancel_allows_selection(self):
        widget = self.panel()
        widget.label_edit.setFocus()
        QTest.keyClicks(widget.label_edit, "not applied")
        self.click_page(widget, 1)
        self.assertEqual(widget.page_list.currentRow(), 0)
        self.assertEqual(widget.label_edit.text(), "not applied")
        self.assertIn("Сначала примените", widget.feedback.text())
        self.assertTrue(widget.cancel_button.isEnabled())
        QTest.mouseClick(widget.cancel_button, Qt.MouseButton.LeftButton)
        self.assertEqual(widget.label_edit.text(), "")
        self.assertNotIn(inventory.MANUAL_FIELD, widget.draft_record())
        self.click_page(widget, 1)
        self.assertEqual(widget.page_list.currentRow(), 1)
        self.assertIn("Страница 2", widget.selected_label.text())

    def test_return_applies_only_selected_page_and_draft_is_copy(self):
        widget = self.panel()
        self.click_page(widget, 2)
        widget.label_edit.setFocus()
        QTest.keyClicks(widget.label_edit, "third")
        QTest.keyClick(widget.label_edit, Qt.Key.Key_Return)
        draft = widget.draft_record()
        self.assertEqual(draft[inventory.MANUAL_FIELD][SHA], {"3": "third"})
        draft[inventory.MANUAL_FIELD][SHA]["3"] = "external mutation"
        self.assertEqual(widget.draft_record()[inventory.MANUAL_FIELD][SHA], {"3": "third"})

    def test_invalid_stale_and_missing_metadata_disable_page_actions(self):
        stale = sample()
        stale[KEY]["sha256"] = OLD_SHA
        widget = self.panel(stale)
        self.assertIn("Актуальных", widget.summary_label.text())
        self.assertEqual(widget.page_list.count(), 0)
        self.assertFalse(widget.apply_button.isEnabled())
        missing = self.panel({KEY: {"summary": "no hash"}})
        self.assertIn("хеш", missing.summary_label.text())
        self.assertFalse(missing.label_edit.isEnabled())
        aliases = sample()
        aliases[KEY.upper()] = {"sha256": SHA}
        ambiguous = self.panel(aliases)
        self.assertIn("однозначно", ambiguous.summary_label.text())
        self.assertIsNone(ambiguous.draft_record())
        self.assertEqual(ambiguous.document_label.text(), "")

    def test_historical_metadata_and_plain_text_labels(self):
        files = sample("<b>plain label</b>")
        files[KEY][inventory.MANUAL_FIELD][OLD_SHA] = {"1": "old"}
        widget = self.panel(files)
        self.assertIn("Исторические версии с метками: 1", widget.summary_label.text())
        self.assertEqual(widget.label_edit.text(), "<b>plain label</b>")
        self.assertEqual(widget.document_label.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(widget.feedback.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(widget.label_edit.maxLength(), 200)

    def test_compact_layout_controls_visible_inside_panel(self):
        widget = self.panel()
        self.assertTrue(widget.page_list.isVisible())
        self.assertTrue(widget.label_edit.isVisible())
        self.assertTrue(widget.apply_button.isVisible())
        self.assertTrue(widget.cancel_button.isVisible())
        for control in (widget.label_edit, widget.apply_button, widget.cancel_button):
            point = control.mapTo(widget, control.rect().bottomRight())
            self.assertTrue(widget.rect().contains(point), repr(point))
        self.assertTrue(widget.page_list.viewport().height() > 0)


if __name__ == "__main__":
    unittest.main()
