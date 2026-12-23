import copy
import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from pypdf import PdfWriter

from courtmon import casefile_page_cache as cache
from courtmon import cmdi_inventory as inventory
from courtmon import cmdi_storage_policy as storage
from courtmon import cmdi_workflow as workflow
from courtmon.ui_cmdi_workflow import CmdiWorkflowPreview
from test_casefiles_pdf_pages import text_page


KEY = "Акты/решение.pdf"
TWIN = "Другое/решение.pdf"
APP = None


@unittest.skipUnless(os.name == "nt", "Windows native cache acceptance")
class ExplicitWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global APP
        APP = QApplication.instance() or QApplication([])
        cls.app = APP

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.case = self.root / "Материалы"
        self.case.mkdir()
        (self.case / "Акты").mkdir()
        (self.case / "Другое").mkdir()
        self.source = self.case / "Акты" / "решение.pdf"
        writer = PdfWriter()
        text_page(writer, b"synthetic evidence 123.45")
        writer.add_blank_page(width=200, height=200)
        writer.write(self.source)
        self.twin = self.case / "Другое" / "решение.pdf"
        self.twin.write_bytes(self.source.read_bytes())
        self.sentinel = self.case / "unchanged.txt"
        self.sentinel.write_text("synthetic untouched", encoding="utf-8")
        self.profile = self.root / "CourtMonitorSyntheticProfile"
        self.profile.mkdir()
        sid = storage._current_user_sid()
        self.restrict(self.profile, sid)
        self.cache_dir = self.profile / storage.CACHE_SUBDIR
        self.cache_dir.mkdir()
        self.restrict(self.cache_dir, sid)
        self.sha = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.files = {
            KEY: {"sha256": self.sha, "summary": "selected manual summary"},
            TWIN: {"sha256": self.sha, "summary": "same bytes different record"},
        }

    def restrict(self, path, sid):
        result = subprocess.run(["icacls.exe", str(path), "/inheritance:r", "/grant:r",
                                 f"*{sid}:(OI)(CI)F"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0)

    def panel(self, files=None, key=KEY, enabled=True):
        widget = CmdiWorkflowPreview(
            self.files if files is None else files, key, case_root=self.case,
            profile_root=self.profile, cache_dir=self.cache_dir, workflow_enabled=enabled)
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.resize(600, 700)
        widget.show()
        self.app.processEvents()
        return widget

    def click(self, widget):
        QTest.mouseClick(widget.process_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def prepare(self, files=None, key=KEY, **kw):
        args = dict(case_root=self.case, profile_root=self.profile, cache_dir=self.cache_dir, enabled=True)
        args.update(kw)
        return workflow.prepare_pdf_preview(self.files if files is None else files, key, **args)

    def case_snapshot(self):
        # Synthetic fixture only, outside the traced workflow.
        return {str(p.relative_to(self.case)): p.read_bytes() for p in self.case.rglob("*") if p.is_file()}

    def test_explicit_qt_click_reads_only_selected_pdf_and_applies_in_memory_label(self):
        before_case = self.case_snapshot()
        before_inventory = copy.deepcopy(self.files)

        with patch.object(cache, "_open_checked", wraps=cache._open_checked) as opened:
            widget = self.panel()
            self.assertEqual(opened.call_count, 0)
            self.assertIsNone(widget.preview)
            self.assertTrue(widget.process_button.isEnabled())
            self.click(widget)
            source_reads = [call.args[0] for call in opened.call_args_list
                            if Path(call.args[0]).is_relative_to(self.case)]
            self.assertEqual(source_reads, [self.source])

        self.assertIsNotNone(widget.preview)
        self.assertFalse(widget.process_button.isEnabled())
        self.assertEqual(widget.preview.page_list.count(), 2)
        self.assertIn("проверка / OCR: 1", widget.preview.summary_label.text())
        widget.preview.label_edit.setFocus()
        QTest.keyClicks(widget.preview.label_edit, "checked")
        QTest.mouseClick(widget.preview.apply_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        result = widget.draft_record()
        self.assertEqual(result[inventory.MANUAL_FIELD][self.sha]["1"], "checked")
        self.assertEqual(result["summary"], "selected manual summary")
        self.assertNotIn(inventory.AUTO_FIELD, self.files[KEY])
        self.assertEqual(self.files, before_inventory)
        self.assertEqual(self.case_snapshot(), before_case)
        self.assertEqual(len(list(self.cache_dir.glob("*.json"))), 1)
        self.assertNotIn("123.45", str(result))
        self.assertNotIn("123.45", widget.preview.summary_label.text())

    def test_off_by_default_no_inventory_or_pdf_reads(self):
        class Forbidden(dict):
            def __getitem__(self, key):
                raise AssertionError("disabled workflow read inventory")
        with patch.object(workflow, "select_pdf_record", side_effect=AssertionError("disabled")), \
                patch.object(cache, "_open_checked", side_effect=AssertionError("disabled")):
            widget = self.panel(Forbidden(), enabled=False)
            self.click(widget)
        self.assertFalse(widget.process_button.isEnabled())
        self.assertIsNone(widget.draft_record())
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_changed_pdf_blocked_before_parsing_or_cache_on_click(self):
        with self.source.open("ab") as target:
            target.write(b"\n% synthetic replacement\n")
        changed = self.source.read_bytes()
        widget = self.panel()
        with patch.object(cache, "_extract_pdf_stream", side_effect=AssertionError("stale PDF parsed")), \
                patch.object(cache, "_read_cache", side_effect=AssertionError("stale cache read")):
            self.click(widget)
        self.assertIn("изменился", widget.status.text())
        self.assertIsNone(widget.preview)
        self.assertTrue(widget.process_button.isEnabled())
        self.assertEqual(list(self.cache_dir.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), changed)

    def test_existing_cache_does_not_override_stale_inventory(self):
        before = self.prepare()
        self.assertTrue(before[KEY][inventory.AUTO_FIELD]["cache_observed"])
        target = next(self.cache_dir.glob("*.json"))
        old_cache = target.read_bytes()
        with self.source.open("ab") as out:
            out.write(b"\n% changed\n")
        with patch.object(cache, "_read_cache", side_effect=AssertionError("must not read cache")):
            with self.assertRaisesRegex(workflow.PreviewWorkflowError, "изменился"):
                self.prepare()
        self.assertEqual(target.read_bytes(), old_cache)
        self.assertEqual(len(list(self.cache_dir.glob("*.json"))), 1)

    def test_invalid_key_missing_hash_or_case_alias_fail_before_open(self):
        alias = copy.deepcopy(self.files)
        alias[KEY.upper()] = {"sha256": self.sha}
        with patch.object(cache, "_open_checked", side_effect=AssertionError("invalid input")):
            for files, key in ((self.files, "решение.pdf"), (self.files, "../outside.pdf"),
                               ({KEY: {"summary": "missing hash"}}, KEY), (alias, KEY.upper())):
                with self.subTest(key=key):
                    widget = self.panel(files, key=key)
                    self.assertFalse(widget.process_button.isEnabled())
                    self.assertIsNone(widget.preview)
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_overlapping_profile_and_case_root_rejected_before_cache(self):
        with patch.object(workflow, "extract_pdf_pages_cached", side_effect=AssertionError("overlap")):
            with self.assertRaisesRegex(workflow.PreviewWorkflowError, "отдельными"):
                self.prepare(profile_root=self.case, cache_dir=self.case / storage.CACHE_SUBDIR)
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_broad_profile_blocks_before_source_content_read(self):
        result = subprocess.run(["icacls.exe", str(self.profile), "/grant", "*S-1-1-0:(OI)(CI)RX"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0)
        with patch.object(cache, "_open_checked", side_effect=AssertionError("unsafe profile")):
            with self.assertRaises(workflow.PreviewWorkflowError):
                self.prepare()
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_selected_hardlink_rejected_without_reading_twin(self):
        before = self.twin.read_bytes()
        self.source.unlink()
        os.link(self.twin, self.source)
        with patch.object(cache, "_open_checked", side_effect=AssertionError("hardlink opened")):
            with self.assertRaises(workflow.PreviewWorkflowError):
                self.prepare()
        self.assertEqual(self.twin.read_bytes(), before)
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_public_cache_invalid_expected_hash_fails_before_open(self):
        with patch.object(cache, "_open_checked", side_effect=AssertionError("invalid expected hash")):
            with self.assertRaises(cache.PdfCacheError):
                cache.extract_pdf_pages_cached(self.source, self.cache_dir, profile_root=self.profile,
                                               enabled=True, expected_source_sha256="../malformed")
        self.assertEqual(list(self.cache_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
