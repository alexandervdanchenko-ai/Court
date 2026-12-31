"""Portable pure lexical contract checks; no real user path or macOS execution."""
import ast
from pathlib import Path, PurePosixPath
import unittest

from courtmon.macos_profile_contract import plan_profile, ProfileContractError

ROOT = Path(__file__).resolve().parents[1]
HOME = "/Users/synthetic-fixture"


def plan(edition="commercial", **changes):
    args = dict(platform="darwin", architecture="arm64", edition=edition, home=HOME)
    args.update(changes)
    return plan_profile(**args)


class MacProfileContractTests(unittest.TestCase):
    def test_commercial_paths(self):
        p = plan()
        self.assertEqual(p.bundle, PurePosixPath("/Applications/CourtMonitor Commercial.app"))
        self.assertEqual(p.application_support, PurePosixPath(HOME + "/Library/Application Support/CourtMonitor-commercial"))
        self.assertEqual(p.cache, PurePosixPath(HOME + "/Library/Caches/CourtMonitor-commercial"))
        self.assertEqual(p.logs, PurePosixPath(HOME + "/Library/Logs/CourtMonitor-commercial"))
        self.assertEqual(p.update_staging, p.application_support / "Updates")
        self.assertEqual(p.update_channel, "commercial-macos-arm64")
        self.assertIsNone(p.documents)

    def test_editions_have_distinct_locations(self):
        profiles = [plan(e) for e in ("personal", "commercial", "diagnostic")]
        for attr in ("bundle", "application_support", "cache", "logs", "update_staging", "update_channel"):
            self.assertEqual(len({getattr(p, attr) for p in profiles}), 3)
        self.assertEqual(profiles[0].update_channel, "personal-macos-arm64")
        self.assertIsNone(profiles[2].update_channel)

    def test_explicit_document_location(self):
        for doc in (HOME + "/Documents/Cases", "/Volumes/Synthetic/Cases", HOME + "/Документы/Дела"):
            with self.subTest(doc=doc):
                self.assertEqual(plan(documents=doc).documents, PurePosixPath(doc))

    def test_reject_other_platform_arch_and_edition(self):
        for kw in (dict(platform="win32"), dict(platform=None), dict(architecture="x86_64"),
                   dict(architecture="aarch64"), dict(architecture=True), dict(edition="unknown"),
                   dict(edition=[])):
            with self.subTest(kw=kw), self.assertRaises(ProfileContractError):
                plan(**kw)

    def test_home_requires_standard_private_lexical_shape(self):
        for home in ("", "/", "relative", "/Users", "/Users/Shared", "/Users/shared",
                     "/Users/fixture/extra", "/Applications/x", "//Users/fixture",
                     "/Users/./fixture", "/Users/../fixture", "/Users/fixture/",
                     "/Users/fi\\xture", "/Users/fi\x00xture", True, None):
            with self.subTest(home=home), self.assertRaises(ProfileContractError):
                plan(home=home)

    def test_documents_reject_ambiguous_paths(self):
        for doc in ("", "/", "relative", "//Volumes/Test", "/Volumes//Cases",
                    "/Volumes/../Cases", "/Volumes/./Cases", "/Volumes/Cases/",
                    "/Volumes/ca\\ses", "/Volumes/ca\n ses", False):
            with self.subTest(doc=doc), self.assertRaises(ProfileContractError):
                plan(documents=doc)

    def test_document_folder_rejects_unrelated_or_volume_root(self):
        for doc in ("/System/private", "/Library/Other", "/private/temp", "/Users/other/Cases", "/Volumes", "/Volumes/Synthetic"):
            with self.subTest(doc=doc), self.assertRaises(ProfileContractError):
                plan(documents=doc)

    def test_documents_reject_app_bundles_and_their_contents(self):
        for doc in (HOME + "/Downloads/CourtMonitor Commercial.app/Contents/Cases",
                    HOME + "/Applications/Other.App",
                    "/Volumes/Synthetic/Tool.APP/Contents/Resources",
                    "/Volumes/Synthetic/Tool.app"):
            with self.subTest(doc=doc), self.assertRaises(ProfileContractError):
                plan(documents=doc)

    def test_documents_allow_similar_folder_names(self):
        for doc in (HOME + "/Documents/Cases.app.backup", "/Volumes/Synthetic/Appeals.application"):
            with self.subTest(doc=doc):
                self.assertEqual(plan(documents=doc).documents, PurePosixPath(doc))

    def test_refuse_all_managed_roots_and_ancestors(self):
        paths = {HOME, "/Users", "/Applications", HOME + "/Library", HOME + "/Library/Elsewhere"}
        for edition in ("personal", "commercial", "diagnostic"):
            p = plan(edition)
            for attr in ("bundle", "application_support", "cache", "logs", "update_staging"):
                root = getattr(p, attr)
                paths.update((str(root), str(root / "Cases"), str(root.parent)))
        for doc in sorted(paths):
            with self.subTest(doc=doc), self.assertRaises(ProfileContractError):
                plan(documents=doc)

    def test_conservative_case_unicode_comparison(self):
        with self.assertRaises(ProfileContractError):
            plan(documents=HOME + "/library/application support/courtmonitor-PERSONAL/Cases")
        with self.assertRaises(ProfileContractError):
            plan(home="/Users/Éxample", documents="/Users/E\u0301xample/Library/Logs/CourtMonitor-commercial")

    def test_dormant_module_imports_only_pure_stdlib(self):
        text = (ROOT / "courtmon/macos_profile_contract.py").read_text(encoding="utf-8")
        tree = ast.parse(text)
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module)
        self.assertEqual(set(imports), {"dataclasses", "pathlib", "unicodedata"})
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, {"exists", "resolve", "mkdir", "open", "read_text",
                                             "write_text", "home", "environ", "platform"})


if __name__ == "__main__":
    unittest.main()
