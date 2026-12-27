"""Synthetic only: preserve different ordinary court documents and recover missing paths."""
from datetime import datetime
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from courtmon import act_storage as AS, build_config, mosgorsud as MG
from courtmon.monitor_base import safe_name
from courtmon.sudrf import SudrfError


A = MG.BASE + "/rs/fixture/cases/docs/content/id-a"
B = MG.BASE + "/rs/fixture/cases/docs/content/id-b"


class Response:
    def __init__(self, data, size=None):
        self.data = data
        self.headers = {"Content-Type": "application/pdf",
                        "Content-Length": str(len(data) if size is None else size)}
        self.status_code = 200
        self.history = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, _n):
        yield self.data


class Session:
    def __init__(self, data, size=None):
        self.s = self
        self.response = Response(data, size)

    def get(self, url, **kw):
        assert kw["stream"] is True and kw["allow_redirects"] is False
        self.response.url = url
        return self.response


class Records:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE acts(case_id INTEGER, name TEXT, url TEXT, saved_path TEXT, "
                          "detected_at TEXT, UNIQUE(case_id,url))")

    def add_act(self, cid, name, key, path):
        self.conn.execute("INSERT OR IGNORE INTO acts VALUES(?,?,?,?,'original detection')",
                          (cid, name, key, path))
        self.conn.commit()


class ActStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        p = patch.object(build_config, "COMMERCIAL_BUILD", True)
        p.start()
        self.addCleanup(p.stop)
        self.db = Records()
        self.addCleanup(self.db.conn.close)

    def download(self, key, data, size=None):
        return MG.download_doc(Session(data, size), key, self.root, "Судебный акт")

    def test_distinct_urls_same_title_different_contents(self):
        a = self.download(A, b"synthetic A")
        b = self.download(B, b"synthetic B")
        self.assertNotEqual(a,b)
        self.assertEqual(a.read_bytes(),b"synthetic A")
        self.assertEqual(b.read_bytes(),b"synthetic B")
        self.assertFalse(AS.record_download(self.db,1,"Акт",A,a))
        self.assertFalse(AS.record_download(self.db,1,"Акт",B,b))
        self.assertEqual(AS.record_path(self.db,1,A),str(a))
        self.assertEqual(AS.record_path(self.db,1,B),str(b))

    def test_distinct_urls_same_bytes_keep_separate_identity(self):
        a=self.download(A,b"same")
        b=self.download(B,b"same")
        self.assertNotEqual(a,b)
        self.assertEqual(a.read_bytes(),b.read_bytes())

    def test_same_url_same_bytes_reuse(self):
        a = self.download(A,b"synthetic A")
        self.assertEqual(self.download(A,b"synthetic A"),a)
        self.assertEqual(list(self.root.iterdir()),[a])

    def test_same_url_different_bytes_never_replaces(self):
        a=self.download(A,b"version A")
        b=self.download(A,b"version B")
        self.assertNotEqual(a,b)
        self.assertEqual(a.read_bytes(),b"version A")
        self.assertEqual(b.read_bytes(),b"version B")
        self.assertEqual(self.download(A,b"version B"),b)

    def test_old_non_tagged_file_is_preserved(self):
        old=self.root/(safe_name(f"{datetime.now():%Y-%m-%d} Судебный акт")+".pdf")
        old.write_bytes(b"old legacy")
        new=self.download(A,b"new source")
        self.assertNotEqual(old,new)
        self.assertEqual(old.read_bytes(),b"old legacy")

    def test_known_existing_reference_not_downloaded_again(self):
        a=self.download(A,b"original")
        AS.record_download(self.db,1,"Акт",A,a)
        self.assertFalse(AS.needs_download(self.db,1,A))
        self.assertTrue(AS.needs_download(self.db,2,A))
        alt=self.download(A,b"new")
        with self.assertRaises(OSError):
            AS.record_download(self.db,1,"Акт",A,alt)
        self.assertEqual(AS.record_path(self.db,1,A),str(a))
        self.assertEqual(a.read_bytes(),b"original")
        self.assertEqual(alt.read_bytes(),b"new")

    def test_unavailable_existing_reference_is_not_proven_missing(self):
        old=self.root/"offline.pdf"
        self.db.add_act(1,"Акт",A,str(old))
        real=Path.stat
        def inaccessible(p,*args,**kwargs):
            if p==old:
                raise PermissionError("fixture")
            return real(p,*args,**kwargs)
        with patch.object(Path,"stat",inaccessible):
            self.assertFalse(AS.needs_download(self.db,1,A))
        self.assertEqual(AS.record_path(self.db,1,A),str(old))

    def test_missing_known_file_recover_at_same_path(self):
        a=self.download(A,b"original")
        AS.record_download(self.db,1,"Акт",A,a)
        a.unlink()
        self.assertTrue(AS.needs_download(self.db,1,A))
        new=self.download(A,b"restored")
        self.assertEqual(a,new)
        self.assertTrue(AS.record_download(self.db,1,"Акт",A,new))
        self.assertFalse(AS.needs_download(self.db,1,A))
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM acts").fetchone()[0],1)

    def test_missing_legacy_reference_repoint_only_after_save(self):
        old=self.root/"missing-old.pdf"
        self.db.add_act(1,"Акт",A,str(old))
        self.assertTrue(AS.needs_download(self.db,1,A))
        with self.assertRaises(SudrfError):
            self.download(A,b"incomplete",size=500)
        self.assertEqual(AS.record_path(self.db,1,A),str(old))
        self.assertEqual(list(self.root.iterdir()),[])
        new=self.download(A,b"complete")
        self.assertTrue(AS.record_download(self.db,1,"Акт",A,new))
        self.assertEqual(self.db.conn.execute("SELECT saved_path,detected_at FROM acts").fetchone(),
                         (str(new),"original detection"))

    def test_inline_document_publication(self):
        p=AS.destination(self.root,"Решение",".html","inline-A")
        a=MG.write_document(p,b"body A")
        b=MG.write_document(p,b"body B")
        self.assertNotEqual(a,b)
        self.assertEqual(a.read_bytes(),b"body A")
        self.assertEqual(b.read_bytes(),b"body B")
        self.assertEqual(MG.write_document(p,b"body B"),b)

    def test_existing_link_not_replaced_or_read(self):
        outside=self.root/"sentinel"
        outside.write_bytes(b"unchanged")
        p=AS.destination(self.root,"Акт",".html","source")
        try:
            p.symlink_to(outside)
        except (OSError,NotImplementedError):
            self.skipTest("symlink permission unavailable")
        saved=MG.write_document(p,b"different")
        self.assertNotEqual(saved,p)
        self.assertTrue(p.is_symlink())
        self.assertEqual(outside.read_bytes(),b"unchanged")

    def test_failed_publication_does_not_replace_old_or_leave_part(self):
        p=AS.destination(self.root,"Акт",".html","source")
        a=MG.write_document(p,b"original")
        import os
        with patch.object(os,"rename" if os.name=="nt" else "link",side_effect=OSError("fixture disk error")):
            with self.assertRaises(OSError):
                MG.write_document(p,b"other")
        self.assertEqual(list(self.root.iterdir()),[a])
        self.assertEqual(a.read_bytes(),b"original")

    def test_missing_configured_case_folder_not_created(self):
        lost=self.root/"missing-folder"
        with self.assertRaises(OSError):
            AS.configured_folder_available({"folder":str(lost)})
        self.assertFalse(lost.exists())
        AS.configured_folder_available({"folder":str(self.root)})
        AS.configured_folder_available({"folder":""})

    def test_existing_nonregular_prior_reference_preserved(self):
        old = self.root / "directory-not-document"
        old.mkdir()
        self.db.add_act(1, "fixture", A, str(old))
        self.assertFalse(AS.needs_download(self.db, 1, A))
        self.assertEqual(AS.record_path(self.db, 1, A), str(old))

    def test_relative_reference_preserved(self):
        old = "unresolved-relative-name.pdf"
        self.db.add_act(1, "fixture", A, old)
        self.assertFalse(AS.needs_download(self.db, 1, A))
        self.assertEqual(AS.record_path(self.db, 1, A), old)

    def test_lost_parent_preserves_prior_reference(self):
        old = str(self.root / "unavailable-directory" / "document.pdf")
        self.db.add_act(1, "fixture", A, old)
        self.assertFalse(AS.needs_download(self.db, 1, A))
        self.assertEqual(AS.record_path(self.db, 1, A), old)

    def test_dangling_alias_preserves_prior_reference(self):
        alias = self.root / "old-alias.pdf"
        try:
            alias.symlink_to(self.root / "missing.pdf")
        except (OSError, NotImplementedError):
            self.skipTest("symlink permission unavailable")
        self.db.add_act(1, "fixture", A, str(alias))
        self.assertFalse(AS.needs_download(self.db, 1, A))
        self.assertEqual(AS.record_path(self.db, 1, A), str(alias))

    def test_personal_legacy_replace_unchanged(self):
        old=self.root/(safe_name(f"{datetime.now():%Y-%m-%d} Судебный акт")+".pdf")
        old.write_bytes(b"legacy")
        with patch.object(build_config,"COMMERCIAL_BUILD",False):
            self.assertEqual(self.download(A,b"existing legacy behaviour"),old)
        self.assertEqual(old.read_bytes(),b"existing legacy behaviour")


if __name__=="__main__":
    unittest.main()
