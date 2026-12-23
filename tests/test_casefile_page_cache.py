import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter, PageObject

from courtmon import casefile_page_cache as cache
from courtmon.casefiles import PdfPageText
from test_casefiles_pdf_pages import text_page


class PdfCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "private-fixture-name.pdf"
        self.cache_dir = self.root / "cache"
        self.cache_dir.mkdir()
        self.write_pdf(b"source value 123.45")

    def write_pdf(self, value):
        writer = PdfWriter()
        text_page(writer, value)
        writer.add_blank_page(width=200, height=200)
        writer.write(self.source)

    def call(self, **kw):
        return cache._extract_pdf_pages_cached(self.source, self.cache_dir, **kw)

    def cache_files(self):
        return list(self.cache_dir.glob("*.json"))

    def test_exact_hash_cache_hit_and_no_reextract(self):
        original = self.source.read_bytes()
        first = self.call()
        self.assertFalse(first.cache_hit)
        self.assertTrue(first.cache_written)
        self.assertEqual(len(self.cache_files()), 1)
        self.assertNotIn(self.source.name, self.cache_files()[0].read_text(encoding="utf-8"))
        self.assertEqual(first.pages[1].status, "needs_ocr")
        with patch.object(cache, "_extract_pdf_stream", side_effect=AssertionError("not a hit")):
            second = self.call()
        self.assertTrue(second.cache_hit)
        self.assertFalse(second.cache_written)
        self.assertEqual(first.pages, second.pages)
        self.assertEqual(first.source_sha256, second.source_sha256)
        self.assertEqual(original, self.source.read_bytes())

    def test_content_change_and_extractor_version_separate(self):
        first = self.call()
        self.write_pdf(b"other value 678.90")
        second = self.call()
        self.assertNotEqual(first.source_sha256, second.source_sha256)
        self.assertFalse(second.cache_hit)
        self.assertIn("678.90", second.pages[0].text)
        with patch.object(cache, "EXTRACTOR_VERSION", "future"):
            third = self.call()
        self.assertEqual(second.source_sha256, third.source_sha256)
        self.assertFalse(third.cache_hit)
        self.assertNotEqual(second.extractor_version, third.extractor_version)
        self.assertEqual(len(self.cache_files()), 3)

    def test_corrupt_text_and_checksum_recomputed(self):
        self.call()
        target = self.cache_files()[0]
        wrapper = json.loads(target.read_text(encoding="utf-8"))
        wrapper["payload"]["pages"][0]["text"] = "modified"
        target.write_text(json.dumps(wrapper), encoding="utf-8")
        new = self.call()
        self.assertFalse(new.cache_hit)
        self.assertIn("123.45", new.pages[0].text)
        self.assertTrue(self.call().cache_hit)
        target.write_text("{", encoding="utf-8")
        self.assertTrue(self.call().cache_written)
        self.assertTrue(self.call().cache_hit)

    def test_invalid_page_status_recomputed_even_with_digest(self):
        import hashlib
        self.call()
        target = self.cache_files()[0]
        wrapper = json.loads(target.read_text(encoding="utf-8"))
        wrapper["payload"]["pages"][0]["page"] = 2
        wrapper["sha256"] = hashlib.sha256(cache._canonical(wrapper["payload"])).hexdigest()
        target.write_text(json.dumps(wrapper), encoding="utf-8")
        new = self.call()
        self.assertFalse(new.cache_hit)
        self.assertEqual(new.pages[0].page, 1)

    def test_limits_apply_on_cache_hit(self):
        self.call()
        with self.assertRaises(cache.PdfCacheError):
            self.call(max_pages=1)
        with self.assertRaises(cache.PdfCacheError):
            self.call(max_bytes=1)
        with patch.object(cache, "MAX_CACHE_BYTES", 10):
            new = self.call()
        self.assertFalse(new.cache_hit)
        self.assertFalse(new.cache_written)

    def test_extraction_error_not_cached(self):
        error_pages = (PdfPageText(1, "extraction_error"), PdfPageText(2, "needs_ocr"))
        with patch.object(cache, "_extract_pdf_stream", return_value=error_pages):
            new = self.call()
        self.assertEqual(new.pages, error_pages)
        self.assertFalse(new.cache_written)
        self.assertEqual(self.cache_files(), [])
        self.assertTrue(self.call().cache_written)

    def test_source_hash_changes_mid_extraction_no_cache(self):
        real_hash = cache._hash_stream
        calls = 0

        def changing_hash(stream, max_bytes):
            nonlocal calls
            calls += 1
            if calls == 2:
                return "0" * 64
            return real_hash(stream, max_bytes)

        with patch.object(cache, "_hash_stream", side_effect=changing_hash):
            with self.assertRaisesRegex(cache.PdfCacheError, "изменился"):
                self.call()
        self.assertEqual(self.cache_files(), [])

    def test_actual_source_change_while_extracting_rejected(self):
        real_extract = cache._extract_pdf_stream

        def change_source(stream, max_pages):
            pages = real_extract(stream, max_pages)
            with self.source.open("ab") as writer:
                writer.write(b"\n% synthetic change\n")
            return pages

        with patch.object(cache, "_extract_pdf_stream", side_effect=change_source):
            with self.assertRaisesRegex(cache.PdfCacheError, "изменился"):
                self.call()
        self.assertIn(b"% synthetic change", self.source.read_bytes())
        self.assertEqual(self.cache_files(), [])

    def test_windows_reparse_flag_rejected(self):
        import stat
        from types import SimpleNamespace
        self.assertTrue(cache._is_reparse(SimpleNamespace(st_mode=stat.S_IFDIR,
                                                         st_file_attributes=0x400)))
        self.assertFalse(cache._is_reparse(SimpleNamespace(st_mode=stat.S_IFDIR,
                                                          st_file_attributes=0)))

    def test_atomic_replace_failure_preserves_existing_and_removes_owned_temp(self):
        self.call()
        target = self.cache_files()[0]
        target.write_bytes(b"old-invalid")
        with patch.object(cache.os, "replace", side_effect=OSError("private test path")):
            with self.assertRaises(cache.PdfCacheError) as caught:
                self.call()
        self.assertNotIn("private test path", str(caught.exception))
        self.assertEqual(target.read_bytes(), b"old-invalid")
        self.assertEqual(list(self.cache_dir.iterdir()), [target])
        self.assertTrue(self.call().cache_written)

    def test_hardlink_rejected_and_unrelated_file_untouched(self):
        import hashlib
        target = cache._cache_path(self.cache_dir, hashlib.sha256(self.source.read_bytes()).hexdigest(), cache._version())
        unrelated = self.root / "unrelated.txt"
        unrelated.write_bytes(b"do not touch")
        os.link(unrelated, target)
        with self.assertRaises(cache.PdfCacheError):
            self.call()
        self.assertEqual(unrelated.read_bytes(), b"do not touch")
        self.assertEqual(target.read_bytes(), b"do not touch")

    def test_missing_relative_and_parent_transition_roots_rejected(self):
        for root in (self.root / "missing", Path("cache"), self.cache_dir / ".." / "cache"):
            with self.subTest(root=root):
                with self.assertRaises(cache.PdfCacheError):
                    cache._extract_pdf_pages_cached(self.source, root)
        self.assertEqual(self.cache_files(), [])

    def test_symbolic_link_root_or_file_rejected_where_supported(self):
        outside = self.root / "unrelated"
        outside.mkdir()
        link = self.root / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlink unavailable")
        with self.assertRaises(cache.PdfCacheError):
            cache._extract_pdf_pages_cached(self.source, link)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
