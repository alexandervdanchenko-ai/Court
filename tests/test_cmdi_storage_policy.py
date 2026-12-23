import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter

from courtmon import casefile_page_cache as cache
from courtmon import cmdi_storage_policy as policy
from test_casefiles_pdf_pages import text_page


@unittest.skipUnless(os.name == "nt", "Windows native ACL gate")
class PrivatePolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile = self.root / "CourtMonitorSyntheticProfile"
        self.profile.mkdir()
        self.sid = policy._current_user_sid()
        self.restrict(self.profile)
        self.cache_dir = self.profile / policy.CACHE_SUBDIR
        self.cache_dir.mkdir()
        self.restrict(self.cache_dir)
        self.source = self.root / "generated.pdf"
        writer = PdfWriter()
        text_page(writer, b"synthetic 123")
        writer.write(self.source)

    def icacls(self, target, *args):
        # Only the synthetic fixture named in setUp. No shells, no /T.
        result = subprocess.run(["icacls.exe", str(target), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False)
        self.assertEqual(result.returncode, 0, repr(result.stdout[:1000]))

    def restrict(self, target):
        self.icacls(target, "/inheritance:r", "/grant:r", f"*{self.sid}:(OI)(CI)F")

    def broad(self, target, *, directory=True):
        self.icacls(target, "/grant", "*S-1-1-0:(OI)(CI)RX" if directory else "*S-1-1-0:R")

    def call(self, **kw):
        return cache.extract_pdf_pages_cached(self.source, self.cache_dir,
                                             profile_root=self.profile, enabled=True, **kw)

    def test_explicit_opt_in_and_verified_native_file(self):
        with self.assertRaises(cache.PdfCacheError):
            cache.extract_pdf_pages_cached(self.source, self.cache_dir)
        with self.assertRaises(cache.PdfCacheError):
            cache.extract_pdf_pages_cached(self.source, self.cache_dir, enabled=True)
        self.assertEqual(list(self.cache_dir.iterdir()), [])
        first = self.call()
        self.assertTrue(first.cache_written)
        target = next(self.cache_dir.glob("*.json"))
        accepted = policy.accept_private_cache(self.profile, self.cache_dir, enabled=True)
        accepted.verify_file(target)
        self.assertIn("123", first.pages[0].text)
        self.assertTrue(self.call().cache_hit)

    def test_broad_cache_directory_rejected(self):
        self.broad(self.cache_dir)
        with self.assertRaises(cache.PdfCacheError):
            self.call()
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_broad_profile_directory_rejected_even_with_protected_cache(self):
        self.broad(self.profile)
        with self.assertRaises(cache.PdfCacheError):
            self.call()
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_broad_existing_file_never_read_or_replaced(self):
        self.call()
        target = next(self.cache_dir.glob("*.json"))
        before = target.read_bytes()
        self.broad(target, directory=False)
        with patch.object(cache, "_open_checked", wraps=cache._open_checked) as opened:
            with self.assertRaises(cache.PdfCacheError):
                self.call()
        self.assertNotIn(target, [args.args[0] for args in opened.call_args_list])
        self.assertEqual(target.read_bytes(), before)

    def test_stale_and_future_cache_not_reused(self):
        self.call()
        target = next(self.cache_dir.glob("*.json"))
        old = time.time() - 3 * 86400
        os.utime(target, (old, old))
        self.assertFalse(self.call(max_age_days=1).cache_hit)
        self.assertTrue(self.call(max_age_days=1).cache_hit)
        future = time.time() + 2 * 86400
        os.utime(target, (future, future))
        self.assertFalse(self.call(max_age_days=1).cache_hit)
        self.assertTrue(self.call(max_age_days=1).cache_hit)

    def test_wrong_directory_and_invalid_retention_refused(self):
        wrong = self.profile / "ordinary-documents"
        wrong.mkdir()
        with self.assertRaises(cache.PdfCacheError):
            cache.extract_pdf_pages_cached(self.source, wrong, profile_root=self.profile, enabled=True)
        for days in (0, 31, True, 1.5, None):
            with self.subTest(days=days):
                with self.assertRaises(cache.PdfCacheError):
                    self.call(max_age_days=days)
        self.assertEqual(list(wrong.iterdir()), [])
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_cache_identity_change_refused(self):
        accepted = policy.accept_private_cache(self.profile, self.cache_dir, enabled=True)
        previous = self.profile / "previous-cache"
        self.cache_dir.rename(previous)
        self.cache_dir.mkdir()
        self.restrict(self.cache_dir)
        with self.assertRaises(policy.StoragePolicyError):
            accepted.verify_root()
        self.assertEqual(list(previous.iterdir()), [])
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_insecure_temporary_file_refused_before_plaintext(self):
        original = policy.PrivateCachePolicy.verify_file
        observed_sizes = []

        def check(instance, path):
            if path.name.startswith(".pdfcache-"):
                observed_sizes.append(path.stat().st_size)
                raise policy.StoragePolicyError("synthetic unsafe ACL")
            return original(instance, path)

        with patch.object(policy.PrivateCachePolicy, "verify_file", check):
            with self.assertRaises(cache.PdfCacheError):
                self.call()
        self.assertEqual(observed_sizes, [0])
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_unverified_volume_refused(self):
        with patch.object(policy, "_local_volume", side_effect=policy.StoragePolicyError("synthetic remote")):
            with self.assertRaises(cache.PdfCacheError):
                self.call()
        self.assertEqual(list(self.cache_dir.iterdir()), [])

    def test_unprotected_inherited_cache_root_refused(self):
        # Root remains owned by current user with private inherited rights,
        # but the protected-cache contract must be satisfied separately.
        self.icacls(self.cache_dir, "/inheritance:e")
        with self.assertRaises(cache.PdfCacheError):
            self.call()
        self.assertEqual(list(self.cache_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
