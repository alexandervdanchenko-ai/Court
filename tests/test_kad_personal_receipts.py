"""Offline personal KAD PDF receipt and database association regressions."""
import ast
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from courtmon import kad, kad_receipts as R

CASE = "12345678-1234-1234-1234-123456789012"
DOC = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
OTHER = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
URL = f"https://kad.arbitr.ru/Document/Pdf/{CASE}/{DOC}/act.pdf"
KEY = (CASE, DOC)
PDF = b"%PDF-1.4\nfixture one\n%%EOF\n"
FOREIGN = b"%PDF-1.4\nfixture two\n%%EOF\n"
ROOT = Path(__file__).resolve().parents[1]
def write(path, data=PDF, key=KEY):
    path.write_bytes(data)
    R.write_verified(path, key, len(data), hashlib.sha256(data).hexdigest(), max_size=kad.ACT_MAX)

class Receipts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "act.pdf"

    def test_windows_cross_source_ctime_discrepancy_keeps_file_identity(self):
        base = dict(st_dev=123, st_ino=456, st_size=27, st_mtime_ns=789, st_ctime_ns=101,
                    st_mode=0o100666, st_birthtime_ns=999, st_file_attributes=32)
        path_stat = types.SimpleNamespace(**base)
        fd_stat = types.SimpleNamespace(**{**base, "st_ctime_ns": 102})
        self.assertNotEqual(R._snapshot(path_stat), R._snapshot(fd_stat))
        self.assertEqual(R._cross_snapshot(path_stat, windows=True), R._cross_snapshot(fd_stat, windows=True))
        self.assertNotEqual(R._cross_snapshot(path_stat, windows=False), R._cross_snapshot(fd_stat, windows=False))
        for key in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_birthtime_ns", "st_file_attributes", "st_mode"):
            altered = types.SimpleNamespace(**{**base, key: base[key] + 1})
            self.assertNotEqual(R._cross_snapshot(path_stat, windows=True), R._cross_snapshot(altered, windows=True))
        for key in ("st_dev", "st_ino", "st_birthtime_ns"):
            missing = types.SimpleNamespace(**{**base, key: 0})
            with self.assertRaises(OSError):
                R._cross_snapshot(missing, windows=True)

    @unittest.skipUnless(os.name == "nt", "native Windows stat/fstat regression")
    def test_windows_repeated_receipts_use_native_file_identity(self):
        # The lstat/fstat ctime discrepancy can be timing-dependent. Do not
        # require it to occur; every newly transferred PDF must verify.
        for i in range(32):
            path = self.root / ("native-%d.pdf" % i)
            write(path)
            self.assertTrue(R.verified(path, KEY, max_size=kad.ACT_MAX))

    def test_unproved_complete_pdf_not_reused_preserved(self):
        self.path.write_bytes(FOREIGN)
        cached, destination = kad._cached_act_or_free(self.path, KEY)
        self.assertIsNone(cached)
        self.assertNotEqual(destination, self.path)
        self.assertEqual(self.path.read_bytes(), FOREIGN)

    def test_verified_suffix_found_even_if_primary_free_restart(self):
        second = self.path.with_name("act (2).pdf")
        write(second)
        self.assertEqual(kad._cached_act_or_free(self.path, KEY)[0], second)
        self.assertEqual(kad._cached_act_or_free(self.path, KEY)[0], second)
        self.assertFalse(self.path.exists())

    def test_same_size_valid_foreign_pdf_and_wrong_act_rejected(self):
        write(self.path)
        self.assertTrue(R.verified(self.path, KEY, max_size=kad.ACT_MAX))
        self.assertFalse(R.verified(self.path, (CASE, OTHER), max_size=kad.ACT_MAX))
        self.assertFalse(R.verified(self.path, (OTHER, DOC), max_size=kad.ACT_MAX))
        self.assertEqual(len(PDF), len(FOREIGN))
        self.path.write_bytes(FOREIGN)
        self.assertFalse(R.verified(self.path, KEY, max_size=kad.ACT_MAX))
        self.assertIsNone(kad._cached_act_or_free(self.path, KEY)[0])

    def test_duplicate_malformed_receipt_and_exclusive_write(self):
        write(self.path)
        receipt = R.receipt_path(self.path)
        original = receipt.read_bytes()
        with self.assertRaises(FileExistsError):
            R.write_verified(self.path, KEY, len(PDF), hashlib.sha256(PDF).hexdigest(), max_size=kad.ACT_MAX)
        self.assertEqual(receipt.read_bytes(), original)
        receipt.write_bytes(original.replace(b'{"act":', b'{"version":1,"act":', 1))
        self.assertFalse(R.verified(self.path, KEY, max_size=kad.ACT_MAX))
        receipt.write_text("{", encoding="utf-8")
        self.assertFalse(R.verified(self.path, KEY, max_size=kad.ACT_MAX))
        self.assertEqual(self.path.read_bytes(), PDF)

    def test_receipt_digest_from_transfer_cannot_be_substituted(self):
        self.path.write_bytes(FOREIGN)
        with self.assertRaises(OSError):
            R.write_verified(self.path, KEY, len(PDF), hashlib.sha256(PDF).hexdigest(), max_size=kad.ACT_MAX)
        self.assertFalse(R.receipt_path(self.path).exists())
        self.assertEqual(self.path.read_bytes(), FOREIGN)

    def test_symlink_pdf_and_receipt_never_admitted(self):
        original = self.root / "original.pdf"
        write(original)
        try:
            self.path.symlink_to(original)
            R.receipt_path(self.path).symlink_to(R.receipt_path(original))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertFalse(R.verified(self.path, KEY, max_size=kad.ACT_MAX))
        self.assertIsNone(kad._cached_act_or_free(self.path, KEY)[0])
        self.assertEqual(original.read_bytes(), PDF)

    def test_receipt_only_collision_preserved(self):
        R.receipt_path(self.path).write_text("unowned", encoding="utf-8")
        cached, free = kad._cached_act_or_free(self.path, KEY)
        self.assertIsNone(cached)
        self.assertNotEqual(free, self.path)
        self.assertEqual(R.receipt_path(self.path).read_text(), "unowned")

    def test_verified_transfer_writes_receipt_and_rejects_wrong_response(self):
        def tmp_beside(dest):
            p = dest.with_name("own-transfer.tmp")
            return p.open("wb"), p
        mock = types.SimpleNamespace(tmp_beside=tmp_beside, _unlink=lambda p: p.unlink(missing_ok=True),
                                     _set_attrs=lambda *_: None, _FILE_ATTRIBUTE_NORMAL=0)
        class Tab:
            def __init__(self, response): self.response = response
            def eval(self, script, **kwargs):
                if script.startswith(kad.FETCH_KEEP_JS):
                    return {"head": base64.b64encode(PDF).decode(), "size": len(PDF), "url": self.response,
                            "redirected": False, "type": "application/pdf"}
                if script.startswith(kad.CHUNK_JS):
                    return base64.b64encode(PDF).decode()
                return None
        import courtmon
        with patch.object(courtmon, "mosgorsud", mock, create=True):
            path, why = kad._fetch_pdf_to(Tab(URL.replace(DOC, OTHER)), URL, self.path)
            self.assertIsNone(path)
            self.assertFalse(self.path.exists())
            path, why = kad._fetch_pdf_to(Tab(URL), URL, self.path)
            self.assertEqual(path, self.path)
            self.assertEqual(why, "")
            self.assertTrue(R.verified(path, KEY, max_size=kad.ACT_MAX))
            self.assertEqual(path.read_bytes(), PDF)

    def test_actual_analyze_acts_recovery_keeps_legacy_until_proven(self):
        tree = ast.parse((ROOT / "courtmon/arb.py").read_text(encoding="utf-8"))
        names = {"_case_path", "_arb_saved", "_recheck_kad_case", "_KadCaseChanged",
                 "_act_case_roots", "_act_text", "_analyze_acts"}
        selected = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
        from courtmon import arb_extract as AX
        import courtmon
        note = types.SimpleNamespace(case_folder=lambda _: self.root,
            _act_save_note=lambda *_a, **_kw: "not verified", KIND_ERROR="error", KIND_ARB_ACT="act")
        namespace = {"Path": Path, "kad": kad, "AX": AX, "M": note, "sqlite3": sqlite3, "__package__": "courtmon"}
        exec(compile(ast.Module(body=selected, type_ignores=[]), "<exact-source>", "exec"), namespace)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE arb_acts(case_id, ext_id, saved_path)")
        self.path.write_bytes(FOREIGN)
        db.execute("INSERT INTO arb_acts VALUES(1, ?, ?)", (DOC, str(self.path)))
        db.commit()
        case = {"id": 1, "url": kad.card_url(CASE), "number": "А40-1/2026"}
        mockdb = types.SimpleNamespace(conn=db, case=lambda _: case, arb_act_known=lambda *_: True)
        inbox = types.SimpleNamespace(case_folders=lambda *_: [str(self.root)], acts_dir=lambda *_: self.root)
        card = kad.ArbCard(url=case["url"], card_id=CASE,
                           acts=[kad.ArbAct(ext_id=DOC, url=URL, name="Test", date="01.01.2026")])
        new = self.root / "new.pdf"
        def saved_path():
            return db.execute("SELECT saved_path FROM arb_acts").fetchone()[0]
        with patch.object(courtmon, "inbox", inbox, create=True):
            new.write_bytes(PDF)
            with patch.object(kad, "download_act", return_value=new):
                result = namespace["_analyze_acts"](mockdb, case, card, None, None)
                self.assertEqual(result[2], {})
                self.assertEqual(saved_path(), str(self.path))
            R.write_verified(new, KEY, len(PDF), hashlib.sha256(PDF).hexdigest(), max_size=kad.ACT_MAX)
            with patch.object(kad, "download_act", return_value=new) as down:
                result = namespace["_analyze_acts"](mockdb, case, card, None, None)
                self.assertEqual(result[2], {DOC: str(new.resolve())})
                self.assertEqual(saved_path(), str(new.resolve()))
                namespace["_analyze_acts"](mockdb, case, card, None, None)
                self.assertEqual(down.call_count, 1)
        self.assertEqual(self.path.read_bytes(), FOREIGN)

    def test_saved_database_association_uses_proof_not_path(self):
        tree = ast.parse((ROOT / "courtmon/arb.py").read_text(encoding="utf-8"))
        selected = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in ("_case_path", "_arb_saved")]
        namespace = {"Path": Path, "kad": kad, "__package__": "courtmon"}
        exec(compile(ast.Module(body=selected, type_ignores=[]), "<exact-source>", "exec"), namespace)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE arb_acts(case_id, ext_id, saved_path)")
        db.execute("INSERT INTO arb_acts VALUES(1, ?, ?)", (DOC, str(self.path)))
        roots = ((self.root.absolute(), self.root.resolve()),)
        check = namespace["_arb_saved"]
        self.path.write_bytes(PDF)
        self.assertFalse(check(types.SimpleNamespace(conn=db), 1, DOC, roots, KEY))
        R.write_verified(self.path, KEY, len(PDF), hashlib.sha256(PDF).hexdigest(), max_size=kad.ACT_MAX)
        self.assertTrue(check(types.SimpleNamespace(conn=db), 1, DOC, roots, KEY))
        self.assertFalse(check(types.SimpleNamespace(conn=db), 1, DOC, roots, (CASE, OTHER)))
        self.path.write_bytes(FOREIGN)
        self.assertFalse(check(types.SimpleNamespace(conn=db), 1, DOC, roots, KEY))
        self.assertEqual(db.execute("SELECT saved_path FROM arb_acts").fetchone()[0], str(self.path))
        
if __name__ == "__main__":
    unittest.main()
