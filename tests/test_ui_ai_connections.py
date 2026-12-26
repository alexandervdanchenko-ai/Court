"""Offline UI and stdio transport checks; synthetic only."""
from contextlib import nullcontext
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
from courtmon.ui_ai_connections import AIConnectionsDialog
from courtmon import mcp_client_catalog as C

LAUNCHER = r"C:\Users\Fixture Name\AppData\Local\CourtMonitor-commercial\CourtMonitor.exe"

class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = AIConnectionsDialog(LAUNCHER, launcher_verified=True)
        self.addCleanup(self.w.close)

    def select(self, key):
        self.w.client.setCurrentIndex(self.w.client.findData(key))

    def approve(self):
        self.w.consent.setChecked(True)
        self.w.shared_ack.setChecked(True)

    def test_default_deny_explicit_preview_and_copy(self):
        self.assertFalse(self.w.prepare.isEnabled())
        self.assertFalse(self.w.copy_preview.isEnabled())
        self.w.consent.setChecked(True)
        self.assertFalse(self.w.prepare.isEnabled())
        self.w.shared_ack.setChecked(True)
        self.assertTrue(self.w.prepare.isEnabled())
        clipboard = Mock()
        with patch.object(QApplication, "clipboard", return_value=clipboard):
            self.w.prepare.click()
            clipboard.setText.assert_not_called()
            self.assertIn("не изменены", self.w.status.text())
            self.assertTrue(self.w.copy_preview.isEnabled())
            self.w.copy_preview.click()
            clipboard.setText.assert_called_once_with(self.w.output.toPlainText())
        self.assertIn("не изменено",self.w.status.text())

    def test_all_local_clients_and_scope_changes_reset(self):
        for row in C.catalogue():
            if not row["preview_available"]:
                continue
            self.select(row["key"])
            self.w.scope.setCurrentIndex(self.w.scope.findData("documents"))
            self.assertIn("постраничное",self.w.scope_note.text())
            self.assertFalse(self.w.prepare.isEnabled())
            self.approve()
            self.w.prepare.click()
            self.assertTrue(self.w.copy_preview.isEnabled())
            self.assertIn("--mcp",self.w.output.toPlainText())
            self.w.scope.setCurrentIndex(self.w.scope.findData("metadata"))
            self.assertFalse(self.w.prepare.isEnabled())
            self.assertFalse(self.w.copy_preview.isEnabled())
            self.assertEqual(self.w.output.toPlainText(),"")

    def test_paged_copy_is_conditional_and_not_a_transfer(self):
        meta=frozenset({"list_cases_page","case_records_page"})
        docs=frozenset({"case_documents_page","read_case_document_page","read_case_document_bytes_page"})
        with patch.object(C,"SCOPES",{"off":frozenset(),"metadata":meta,"documents":meta|docs}):
            w=AIConnectionsDialog(LAUNCHER,launcher_verified=True)
            self.addCleanup(w.close)
            w.scope.setCurrentIndex(w.scope.findData("documents"))
            self.assertIn("постраничное",w.scope_note.text())
            self.assertNotIn("ещё не доступно",w.scope_note.text())
            self.assertIn("64 КиБ",w.scope_note.toolTip())
            self.assertIn("не проверена",w.scope_note.toolTip())
            self.assertFalse(w.prepare.isEnabled())
            self.assertFalse(w.copy_preview.isEnabled())
            w.client.setCurrentIndex(w.client.findData("chatgpt"))
            self.assertFalse(w.prepare.isEnabled())
            self.assertIn("не настроен",w.mode.text())

    def test_chatgpt_plan_only_after_success(self):
        self.approve()
        self.w.prepare.click()
        self.select("chatgpt")
        self.assertFalse(self.w.scope.isEnabled())
        self.assertFalse(self.w.consent.isEnabled())
        self.assertFalse(self.w.prepare.isEnabled())
        self.assertFalse(self.w.copy_preview.isEnabled())
        self.assertEqual(self.w.output.toPlainText(),"")
        self.assertIn("не настроен",self.w.mode.text())
        self.assertTrue(self.w.scope.isHidden())
        self.assertTrue(self.w.output.isHidden())
        self.select("kimi-code")
        self.assertFalse(self.w.consent.isChecked())
        self.assertFalse(self.w.shared_ack.isChecked())

    def test_unverified_launcher_and_invalid_shape(self):
        unverified=AIConnectionsDialog(LAUNCHER,launcher_verified=False)
        self.addCleanup(unverified.close)
        unverified.consent.setChecked(True);unverified.shared_ack.setChecked(True)
        self.assertFalse(unverified.prepare.isEnabled())
        self.assertIn("не подтверждён",unverified.status.text())
        invalid=AIConnectionsDialog("arbitrary-command",launcher_verified=True)
        self.addCleanup(invalid.close)
        invalid.consent.setChecked(True);invalid.shared_ack.setChecked(True)
        invalid.prepare.click()
        self.assertFalse(invalid.copy_preview.isEnabled())
        self.assertEqual(invalid.output.toPlainText(), "")
        self.assertIn("не подготовлен",invalid.status.text())

    def test_withdrawal_clears_prepared_text(self):
        self.approve();self.w.prepare.click()
        self.w.consent.setChecked(False)
        self.assertEqual(self.w.output.toPlainText(),"")
        self.assertFalse(self.w.copy_preview.isEnabled())

    def test_compact_geometry_and_scroll_accessibility(self):
        screen=self.app.primaryScreen().availableGeometry()
        width=min(500,screen.width()-24)
        height=min(420,screen.height()-56)
        self.w.resize(width,height)
        self.w.show();self.app.processEvents()
        self.assertLessEqual(self.w.width(),screen.width())
        self.assertLessEqual(self.w.height(),screen.height())
        self.assertEqual(self.w.scroll.horizontalScrollBar().maximum(),0)
        for button in (self.w.prepare,self.w.copy_preview,self.w.close_btn):
            p=button.mapTo(self.w,QPoint(0,0))
            self.assertGreaterEqual(p.x(),0)
            self.assertGreaterEqual(p.y(),0)
            self.assertLessEqual(p.x()+button.width(),self.w.width())
            self.assertLessEqual(p.y()+button.height(),self.w.height())
        for widget in (self.w.client,self.w.scope,self.w.consent,self.w.shared_ack,self.w.output):
            self.w.scroll.ensureWidgetVisible(widget)
            self.app.processEvents()
            pos=widget.mapTo(self.w.scroll.viewport(),QPoint(0,0))
            self.assertLess(pos.y(),self.w.scroll.viewport().height())
            self.assertGreater(pos.y()+widget.height(),0)
            self.assertTrue(widget.isEnabled())

class GenericStdioTests(unittest.TestCase):
    def test_actual_generic_stdio_protocol_synthetic_records(self):
        from courtmon import build_config, license as LIC, mcp_policy as P, mcp_server as M
        from courtmon.db import Database
        with tempfile.TemporaryDirectory(prefix="cm-mcp-stdio-synth-") as tmp:
            root=Path(tmp);home=root/"commercial-home";home.mkdir()
            folder=home/"Дела"/"fixture";folder.mkdir(parents=True)
            doc=folder/"act.txt";doc.write_text("synthetic fixture act",encoding="utf-8")
            forbidden=folder/"credentials.txt";forbidden.write_text("synthetic forbidden fixture",encoding="utf-8")
            with patch.dict(os.environ,{"COURTMON_COMMERCIAL_HOME":str(home),"LOCALAPPDATA":str(root/"local")}), \
                 patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(build_config,"COMMERCIAL_BUILD",True), \
                 patch.object(LIC,"_secure_account_token",lambda _: "fixture-session"*3), \
                 patch.object(LIC,"background_allowed",lambda _: True),patch.object(LIC,"paid_operation",lambda _:nullcontext()), \
                 patch.object(M,"_log",lambda _:None):
                db=Database(home/"court_monitor.db")
                try:
                    db.add_court("Test Court","Test","sudrf","https://court.example.invalid")
                    court=db.conn.execute("SELECT id FROM courts WHERE name='Test Court'").fetchone()[0]
                    cid=db.save_case({"court_id":court,"number":"2-TEST/2026","folder":str(folder),
                      "client":"Synthetic","category":"Гражданское","status":"Истец","instance":"Первая инстанция","state":"В производстве","monitored":1})
                    def exchange(*msgs):
                        fin=io.BytesIO(b"".join((json.dumps(x)+"\n").encode() for x in msgs))
                        fout=io.BytesIO()
                        M.serve(fin,fout,db_factory=lambda:db,srv=M.COURT)
                        return [json.loads(x) for x in fout.getvalue().splitlines()]
                    def request(i,method,params=None):
                        return {"jsonrpc":"2.0","id":i,"method":method,"params":params or {}}
                    def tool(i,name,args=None):
                        return request(i,"tools/call",{"name":name,"arguments":args or {}})
                    init,listing,denied=exchange(request(1,"initialize",{"protocolVersion":"2025-06-18"}),
                        request(2,"tools/list"),tool(3,"list_cases"))
                    self.assertEqual(init["result"]["protocolVersion"],"2025-06-18")
                    names={x["name"] for x in listing["result"]["tools"]}
                    self.assertTrue(names <= P.CATALOG)
                    self.assertTrue(denied["result"]["isError"])
                    P.set_policy(db,"metadata",False)
                    okay,doc_denied=exchange(tool(4,"list_cases"),tool(5,"read_file",{"case_id":cid,"path":str(doc)}))
                    self.assertFalse(okay["result"]["isError"])
                    self.assertIn("2-TEST/2026",str(okay))
                    self.assertTrue(doc_denied["result"]["isError"])
                    P.set_policy(db,"documents",False)
                    before=db.conn.total_changes
                    files,read,blocked=exchange(tool(6,"case_files",{"case_id":cid}),
                         tool(7,"read_file",{"case_id":cid,"path":str(doc)}),
                         tool(8,"read_file",{"case_id":cid,"path":str(forbidden)}))
                    self.assertFalse(files["result"]["isError"])
                    self.assertNotIn("credentials.txt",str(files))
                    self.assertFalse(read["result"]["isError"])
                    self.assertIn("synthetic fixture act",str(read))
                    self.assertTrue(blocked["result"]["isError"])
                    self.assertEqual(db.conn.total_changes,before)
                    P.set_policy(db,"off",False)
                    self.assertTrue(exchange(tool(9,"list_cases"))[0]["result"]["isError"])
                    with patch.object(LIC,"background_allowed",lambda _:False):
                        P.set_policy(db,"documents",False)
                        self.assertTrue(exchange(tool(10,"list_cases"))[0]["result"]["isError"])
                finally:
                    db.conn.close()

if __name__=="__main__":unittest.main(verbosity=2)
