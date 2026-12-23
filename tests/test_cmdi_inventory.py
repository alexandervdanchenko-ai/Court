import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from courtmon import cmdi_inventory as registry
from courtmon.casefile_page_cache import PdfPageCacheResult, extract_pdf_pages_cached
from courtmon.casefiles import PdfPageText


A = "a" * 64
B = "b" * 64
KEY = "Судебные акты/решение.pdf"
TWIN = "Другая папка/решение.pdf"
VERSION = "pdf-text-layer-v1|pypdf:7.4.2"


def fixture_result(digest=A, pages=None, *, version=VERSION, hit=False, written=True):
    if pages is None:
        pages = (PdfPageText(1, "text_layer", "private synthetic text 123.45"),
                 PdfPageText(2, "needs_ocr"))
    return PdfPageCacheResult(pages, digest, version, hit, written)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.files = {
            KEY: {"sha256": A, "summary": "manual summary", "author": "manual author",
                  "keywords": ["manual"], "date": "23.12.2026", "size": 123},
            TWIN: {"sha256": A, "summary": "different record with same bytes"},
        }

    def test_exact_record_only_no_duplicate_inventory_or_text(self):
        before = copy.deepcopy(self.files)
        merged = registry.link_pdf_result(self.files, KEY, fixture_result())
        self.assertEqual(self.files, before)
        self.assertEqual(set(merged), set(before))
        self.assertEqual(merged[TWIN], before[TWIN])
        self.assertEqual(merged[KEY]["summary"], before[KEY]["summary"])
        self.assertEqual(merged[KEY]["author"], before[KEY]["author"])
        self.assertEqual(merged[KEY]["keywords"], before[KEY]["keywords"])
        automatic = merged[KEY][registry.AUTO_FIELD]
        self.assertEqual(automatic["pages"], [{"page": 1, "state": "text_layer"},
                                             {"page": 2, "state": "needs_ocr"}])
        self.assertNotIn("private synthetic text", json.dumps(merged, ensure_ascii=False))
        self.assertTrue(automatic["cache_observed"])

    def test_no_suffix_absolute_parent_ads_or_case_alias_matching(self):
        for key in ("решение.pdf", KEY.lower(), "../" + KEY, "/tmp/test.pdf",
                    "C:/sample.pdf", "dir/../x.pdf", "dir/x.pdf:stream", "dir\\x.pdf",
                    "dir//x.pdf", "dir/./x.pdf", "dir/x.pdf."):
            with self.subTest(key=key):
                with self.assertRaises(registry.InventoryLinkError):
                    registry.link_pdf_result(self.files, key, fixture_result())
        ambiguous = dict(self.files)
        ambiguous[KEY.upper()] = {"sha256": A}
        with self.assertRaises(registry.InventoryLinkError):
            registry.link_pdf_result(ambiguous, KEY, fixture_result())

    def test_hash_missing_or_changed_refuses_mutation(self):
        before = copy.deepcopy(self.files)
        with self.assertRaises(registry.InventoryLinkError):
            registry.link_pdf_result(self.files, KEY, fixture_result(B))
        self.assertEqual(self.files, before)
        no_hash = {KEY: {"summary": "manual"}}
        with self.assertRaises(registry.InventoryLinkError):
            registry.link_pdf_result(no_hash, KEY, fixture_result())
        self.assertEqual(registry.view_document_status(no_hash, KEY)["state"], "hash_required")

    def test_unsound_page_sequences_status_and_result_flags(self):
        for result in (
                fixture_result(pages=(PdfPageText(2, "text_layer", "text"),)),
                fixture_result(pages=(PdfPageText(True, "text_layer", "text"),)),
                fixture_result(pages=(PdfPageText(1, "text_layer", ""),)),
                fixture_result(pages=(PdfPageText(1, "needs_ocr", "there is text"),)),
                fixture_result(pages=(PdfPageText(1, "extraction_error"),)),
                fixture_result(hit=True, written=True),
                fixture_result(version="../malformed"),
        ):
            with self.subTest(result=result):
                with self.assertRaises(registry.InventoryLinkError):
                    registry.link_pdf_result(self.files, KEY, result)
        self.assertNotIn(registry.AUTO_FIELD, self.files[KEY])

    def test_manual_label_preserved_through_extractor_version_change(self):
        merged = registry.link_pdf_result(self.files, KEY, fixture_result())
        labelled = registry.set_page_label(merged, KEY, 1, "Проверено юристом")
        self.assertNotIn(registry.MANUAL_FIELD, merged[KEY])
        revised = registry.link_pdf_result(labelled, KEY,
                                           fixture_result(version="pdf-v2|pypdf:7.4.2", hit=True, written=False))
        state = registry.view_document_status(revised, KEY)
        self.assertEqual(state["state"], "needs_ocr")
        self.assertEqual(state["pages"][0]["manual_label"], "Проверено юристом")
        self.assertEqual(state["counts"], {"text_layer": 1, "needs_ocr": 1, "extraction_error": 0})
        self.assertEqual(state["extractor_version"], "pdf-v2|pypdf:7.4.2")

    def test_new_hash_detaches_automatic_and_keeps_old_label_historical(self):
        merged = registry.link_pdf_result(self.files, KEY, fixture_result())
        old = registry.set_page_label(merged, KEY, 2, "Скан проверить")[KEY]
        refreshed = registry.retain_metadata_on_rescan(old, {"sha256": B, "summary": "new document"})
        self.assertNotIn(registry.AUTO_FIELD, refreshed)
        self.assertEqual(refreshed[registry.MANUAL_FIELD][A]["2"], "Скан проверить")
        view = registry.view_document_status({KEY: refreshed}, KEY)
        self.assertEqual(view["state"], "pending")
        self.assertEqual(view["historical_label_versions"], 1)
        new = registry.link_pdf_result({KEY: refreshed}, KEY, fixture_result(B))
        state = registry.view_document_status(new, KEY)
        self.assertNotIn("manual_label", state["pages"][1])
        self.assertEqual(state["historical_label_versions"], 1)
        self.assertEqual(new[KEY][registry.MANUAL_FIELD][A]["2"], "Скан проверить")

    def test_rescan_same_digest_preserves_auto_and_merges_current_manual_conflict(self):
        old = registry.set_page_label(registry.link_pdf_result(self.files, KEY, fixture_result()),
                                      KEY, 1, "old label")[KEY]
        scanned = {"sha256": A, "summary": "fresh summary",
                   registry.MANUAL_FIELD: {A: {"1": "explicit current label", "2": "second label"}}}
        before = copy.deepcopy(scanned)
        refreshed = registry.retain_metadata_on_rescan(old, scanned)
        self.assertEqual(scanned, before)
        self.assertEqual(refreshed["summary"], "fresh summary")
        self.assertEqual(refreshed[registry.AUTO_FIELD], old[registry.AUTO_FIELD])
        self.assertEqual(refreshed[registry.MANUAL_FIELD][A],
                         {"1": "explicit current label", "2": "second label"})

    def test_corrupt_or_stale_automatic_status_never_surfaces_as_ready(self):
        merged = registry.link_pdf_result(self.files, KEY, fixture_result())
        broken = copy.deepcopy(merged)
        broken[KEY][registry.AUTO_FIELD]["pages"][0]["page"] = 2
        self.assertEqual(registry.view_document_status(broken, KEY)["state"], "pending")
        stale = copy.deepcopy(merged)
        stale[KEY]["sha256"] = B
        self.assertEqual(registry.view_document_status(stale, KEY)["state"], "pending")
        with self.assertRaises(registry.InventoryLinkError):
            registry.set_page_label(stale, KEY, 1, "invalid target")

    def test_empty_and_failed_extraction_are_not_ready(self):
        result = fixture_result(pages=(), written=False)
        merged = registry.link_pdf_result(self.files, KEY, result)
        self.assertEqual(registry.view_document_status(merged, KEY)["state"], "empty_document")
        failed = fixture_result(pages=(PdfPageText(1, "extraction_error"),), written=False)
        merged = registry.link_pdf_result(self.files, KEY, failed)
        state = registry.view_document_status(merged, KEY)
        self.assertEqual(state["state"], "extraction_error")
        self.assertFalse(state["cache_observed"])

    def test_manual_label_validation_and_malformed_history_no_overwrite(self):
        merged = registry.link_pdf_result(self.files, KEY, fixture_result())
        for page, label in ((0, "test"), (True, "test"), (3, "test"),
                            (1, ""), (1, "x" * 201), (1, "line\nbreak")):
            with self.subTest(page=page, label=label):
                with self.assertRaises(registry.InventoryLinkError):
                    registry.set_page_label(merged, KEY, page, label)
        malformed = copy.deepcopy(merged)
        malformed[KEY][registry.MANUAL_FIELD] = "unknown format"
        with self.assertRaises(registry.InventoryLinkError):
            registry.set_page_label(malformed, KEY, 1, "do not replace")
        with self.assertRaises(registry.InventoryLinkError):
            registry.retain_metadata_on_rescan(malformed[KEY], {"sha256": A})
        self.assertEqual(malformed[KEY][registry.MANUAL_FIELD], "unknown format")


@unittest.skipUnless(os.name == "nt", "Windows native cache acceptance")
class EndToEndMetadataTests(unittest.TestCase):
    def test_real_synthetic_pdf_through_public_cache_and_inventory_view(self):
        import hashlib
        from pypdf import PdfWriter
        from courtmon import cmdi_storage_policy as policy
        from test_casefiles_pdf_pages import text_page

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / "SyntheticCourtMonitorProfile"
            profile.mkdir()
            sid = policy._current_user_sid()

            def restrict(path):
                process = subprocess.run(["icacls.exe", str(path), "/inheritance:r",
                                          "/grant:r", f"*{sid}:(OI)(CI)F"],
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(process.returncode, 0)
            restrict(profile)
            cache_dir = profile / policy.CACHE_SUBDIR
            cache_dir.mkdir()
            restrict(cache_dir)
            pdf = root / "sample.pdf"
            writer = PdfWriter()
            text_page(writer, b"synthetic extraction 99.87")
            writer.add_blank_page(width=200, height=200)
            writer.write(pdf)
            record = {"sample.pdf": {"sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                                     "summary": "user label from existing inventory"}}
            result = extract_pdf_pages_cached(pdf, cache_dir, profile_root=profile, enabled=True)
            linked = registry.link_pdf_result(record, "sample.pdf", result)
            linked = registry.set_page_label(linked, "sample.pdf", 1, "checked")
            view = registry.view_document_status(linked, "sample.pdf")
            self.assertEqual(view["counts"], {"text_layer": 1, "needs_ocr": 1, "extraction_error": 0})
            self.assertEqual(view["pages"][0]["manual_label"], "checked")
            self.assertNotIn("99.87", json.dumps(linked, ensure_ascii=False))
            self.assertEqual(linked["sample.pdf"]["summary"], record["sample.pdf"]["summary"])
            self.assertNotIn(registry.AUTO_FIELD, record["sample.pdf"])


if __name__ == "__main__":
    unittest.main()
