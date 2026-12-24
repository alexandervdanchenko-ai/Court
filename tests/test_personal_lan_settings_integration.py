"""Personal LAN settings lifecycle and real *synthetic* schema. No listeners."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import hashlib
import json
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit

from PySide6.QtCore import QCoreApplication,QEvent
from PySide6.QtWidgets import QApplication
from courtmon import ui_personal_lan as ui
from courtmon import personal_lan as L
from courtmon import personal_lan_crypto as P
from courtmon.db import Database
from courtmon.stable_lan_snapshot import StableSnapshotSource


class PersonalLanSettingsIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def tearDown(self):
        if ui._window is not None:
            ui._window.close()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        self.app.processEvents()

    def test_modeless_single_window_manual_close_and_app_exit(self):
        self.assertIsNone(ui._window)
        with patch.object(ui,"private_ipv4_addresses",return_value=["192.168.10.2"]), \
             patch.object(ui,"PersonalLanServer") as constructor:
            window=ui.open_window()
            self.assertIsNone(window.source)
            self.assertFalse(window.allowed)
            self.assertFalse(window.pair.isEnabled())
            self.assertFalse(window.public_details.isChecked())
            constructor.assert_not_called()
            self.assertIs(ui.open_window(),window)
            # Simulate previously approved listener only; no real server.
            server=Mock()
            window.server=server
            window.allowed=True
            window.close()
            server.stop.assert_called_once_with()
            self.assertFalse(window.allowed)
            QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
            self.app.processEvents()
            self.assertIsNone(ui._window)
            second=ui.open_window()
            self.assertIsNone(second.source)
            server2=Mock()
            second.server=server2
            second.allowed=True
            self.app.aboutToQuit.emit()
            server2.stop.assert_called_once_with()
            self.assertFalse(second.allowed)
            second.close()
            server2.stop.assert_called_once_with()
            constructor.assert_not_called()

    def test_owner_consent_revocation_returns_explicit_denial(self):
        with patch.object(ui,"private_ipv4_addresses",return_value=["192.168.10.2"]):
            w=ui.Sidecar()
            try:
                w.allowed=True;w.deadline=time.monotonic()+120
                w.expires=int(time.time())+120;w.binding="synthetic-owner"
                server=L.PersonalLanServer(None,w.guard,host="192.168.10.2",
                                           snapshot_provider=lambda *_:{"cases":[]})
                server._http=object();server._binding=w.binding
                server._origin="https://192.168.10.2:8799";server._node="p-fixture";server._pin="a"*64
                qr={k:v[0] for k,v in parse_qs(urlsplit(server.issue_qr().code).query).items()}
                def send(method,path,token):
                    out=[]
                    server._dispatch(method,path,qr["d"],"Bearer "+token,
                        lambda status,body:out.append((status,json.loads(body))))
                    self.assertEqual(len(out),1)
                    return out[0]
                status,body=send("POST","/api/personal/pair",qr["t"])
                self.assertEqual(status,200)
                w.allowed=False
                status,body=send("GET","/api/personal/snapshot?node_id="+qr["n"]+"&after=0",body["token"])
                self.assertEqual((status,body),(403,{}))
            finally:
                w.close()

    def test_personal_database_schema_projection_and_no_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"synthetic.sqlite"
            db=Database(p)
            try:
                c=db.conn
                court=c.execute("INSERT INTO courts(name) VALUES(?)",("Synthetic LAN court",)).lastrowid
                fields=json.dumps({"number":"2-123/2026","parties":[["ИСТЕЦ","Synthetic plaintiff"],["ОТВЕТЧИК","Synthetic defendant"]],"tabs":["СТОРОНЫ"]},ensure_ascii=False)
                case=c.execute("""INSERT INTO cases(category,court_id,number,uid,url,client,instance,parties,next_hearing,notes,created_at,site_snapshot,check_status,last_checked,last_ok)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("civil",court,"2-123/2026","","https://fixture.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1","PRIVATE_CLIENT","first","PRIVATE_PARTIES","2026-12-25 09:35","PRIVATE_NOTES","2026-01-01",fields,"ok","2026-12-23 08:30","2026-12-23 08:31")).lastrowid
                c.execute("INSERT INTO events(case_id,event_date,event_time,name,result,place) VALUES(?,?,?,?,?,?)",
                          (case,"25.12.2026","09:35","Предварительное судебное заседание","PRIVATE_RESULT","Зал 12"))
                c.commit()
            finally:
                db.conn.close()
            before=hashlib.sha256(p.read_bytes()).digest()
            source=StableSnapshotSource(p,backup=True)
            selected=source.review()
            self.assertEqual([x.id for x in selected],[case])
            source.authorize(ids=[case])
            basic=source.snapshot("node","upload")
            self.assertEqual(set(basic["cases"][0]),{"number","court_name","instance","next_hearing"})
            source.authorize(ids=[case],include_details=True)
            public=source.snapshot("node","upload")
            self.assertEqual(public["v"],5)
            self.assertEqual(public["cases"][0]["details"]["plaintiffs"],["Synthetic plaintiff"])
            self.assertNotIn("PRIVATE",str(public))
            self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),before)
            self.assertEqual(set(p.parent.iterdir()),{p})

    def test_extracted_ephemeral_tls_factory_pin_and_temp_cleanup(self):
        first=P.create_identity();second=P.create_identity()
        self.assertNotEqual(first.spki_sha256,second.spki_sha256)
        self.assertNotIn("PRIVATE KEY",repr(first))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"tls";path.mkdir()
            with patch.object(P.tempfile,"mkdtemp",return_value=str(path)):
                context=first.ssl_context()
            self.assertIsInstance(context,ssl.SSLContext)
            self.assertEqual(context.minimum_version,ssl.TLSVersion.TLSv1_2)
            self.assertFalse(path.exists())


if __name__=="__main__":
    unittest.main()
