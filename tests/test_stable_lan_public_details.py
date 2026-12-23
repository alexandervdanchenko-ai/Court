"""Native synthetic SQLite/Qt proof of explicit public-detail projection."""
import hashlib
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from courtmon.stable_lan_snapshot import StableSnapshotSource

class DetailSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"fixture.sqlite"
        with sqlite3.connect(self.path) as c:
            c.executescript("""CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
            CREATE TABLE cases(id INTEGER PRIMARY KEY,created_at TEXT,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,parties TEXT,notes TEXT,url TEXT,uid TEXT,site_snapshot TEXT,check_status TEXT,last_checked TEXT,last_ok TEXT);
            CREATE TABLE events(case_id INTEGER,name TEXT,event_date TEXT,event_time TEXT,place TEXT,removed INTEGER,missing_since TEXT,result TEXT);
            CREATE TABLE settings(key,value);
            INSERT INTO courts VALUES(1,'Synthetic');
            INSERT INTO settings VALUES('password','PRIVATE');
            """)
            snap=json.dumps({"number":"2-123/2026","parties":[["ИСТЕЦ","Учебный истец"],["ОТВЕТЧИК","Учебный ответчик"]],"tabs":["СТОРОНЫ"]},ensure_ascii=False)
            for n,status in ((1,"ok"),(2,"partial")):
                c.execute("INSERT INTO cases VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (n,"2026-01-01","2-123/2026",1,"first","2026-12-25 09:35","PRIVATE","PRIVATE",
                     "https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id="+str(n),"",
                     snap,status,"2026-12-23 08:30","2026-12-23 08:31"))
                c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?)",
                    (n,"Предварительное судебное заседание","25.12.2026","09:35","Зал 12" if n==1 else "Зал 13",0,None,"PRIVATE"))
        # sqlite context manager does not close; explicit close in fixture.
        c.close()
        self.before=hashlib.sha256(self.path.read_bytes()).digest()
    def tearDown(self):
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).digest(),self.before)
        self.assertEqual(set(self.path.parent.iterdir()),{self.path})
    def test_opt_in_versions_and_public_only(self):
        s=StableSnapshotSource(self.path,backup=True);s.review()
        s.authorize(all_cases=True)
        a=s.snapshot("node","upload")
        self.assertEqual(a["v"],3)
        self.assertNotIn("details",str(a))
        s.authorize(all_cases=True,include_public=True)
        b=s.snapshot("node","upload")
        self.assertEqual(b["v"],4)
        self.assertNotIn("details",str(b))
        s.authorize(all_cases=True,include_details=True)
        c=s.snapshot("node","upload")
        self.assertEqual(c["v"],5)
        d=c["cases"][0]["details"]
        self.assertEqual(d["hearing_type"],"preliminary")
        self.assertEqual(d["room"],"Зал 12")
        self.assertEqual(d["plaintiffs"],["Учебный истец"])
        self.assertNotIn("details",c["cases"][1])
        self.assertNotIn("PRIVATE",str(c))
        self.assertEqual(c["cases"][0]["public_url"],b["cases"][0]["public_url"])
        self.assertEqual(c["cases"][0]["case_ref"],b["cases"][0]["case_ref"])
    def test_selected_scope_never_reads_other_case(self):
        s=StableSnapshotSource(self.path,backup=True);s.review()
        s.authorize(ids=[2],include_details=True)
        r=s.snapshot("n","u")
        self.assertEqual(len(r["cases"]),1)
        self.assertNotIn("details",r["cases"][0])
    def test_legacy_schema_missing_detail_fields_remains_v5_registry(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"legacy.sqlite"
            c=sqlite3.connect(p)
            c.executescript("""CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
            CREATE TABLE cases(id INTEGER PRIMARY KEY,created_at TEXT,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,url TEXT,uid TEXT);
            INSERT INTO courts VALUES(1,'Synthetic');
            INSERT INTO cases VALUES(1,'2026-01-01','A-1',1,'first','2026-12-25','https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1','');""")
            c.commit();c.close()
            s=StableSnapshotSource(p,backup=True);s.review();s.authorize(all_cases=True,include_details=True)
            r=s.snapshot("n","u")
            self.assertEqual(r["v"],5)
            self.assertNotIn("details",r["cases"][0])
            self.assertIn("public_url",r["cases"][0])
    def test_actual_qt_grant_explicit_and_frozen(self):
        from PySide6.QtWidgets import QApplication,QMessageBox,QFileDialog
        from tools import personal_lan_sidecar as ui
        app=QApplication.instance() or QApplication([])
        server=Mock();server.status.return_value={"running":True,"devices":0};server.issue_qr.return_value=object()
        with patch.object(ui,"private_ipv4_addresses",return_value=["192.168.1.1"]), \
             patch.object(ui,"PersonalLanServer",return_value=server) as factory, \
             patch.object(QFileDialog,"getOpenFileName",return_value=(str(self.path),"SQLite")), \
             patch.object(QMessageBox,"question",return_value=QMessageBox.Yes), \
             patch.object(QMessageBox,"warning"),patch.object(QMessageBox,"information"):
            w=ui.Sidecar()
            try:
                self.assertFalse(w.public_details.isChecked())
                w.backup.setChecked(True);w.pick.click();w.all_cases.setChecked(True)
                w.public_details.setChecked(True)
                with patch.object(w,"show_qr"):
                    w.pair.click()
                self.assertTrue(factory.call_args.kwargs["allow_public_details"])
                self.assertFalse(w.public_details.isEnabled())
                r=factory.call_args.kwargs["snapshot_provider"]("n","u")
                self.assertEqual(r["v"],5)
                self.assertIn("details",r["cases"][0])
                w.revoke.click();server.stop.assert_called_once()
            finally:
                w.close();app.processEvents()
