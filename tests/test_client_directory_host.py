"""Isolated synthetic host tests; never opens real Database or license state."""
from contextlib import contextmanager
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

from courtmon.client_directory import ClientDirectory, ClientError
from courtmon.client_directory_host import ClientHost, CommercialClientAdmission
from test_client_directory import FakeProtector

CLIENT = {"last_name":"Synthetic", "first_name":"Client", "passport_number":"CLIENT-ONLY-TEST"}


class CountingProtector(FakeProtector):
    def __init__(self):
        super().__init__()
        self.opens = 0

    def open(self, token, context):
        self.opens += 1
        return super().open(token, context)


class Admission:
    def __init__(self):
        self.permitted = True
        self.entered = 0
        self.active = 0

    def allowed(self):
        return self.permitted

    @contextmanager
    def operation(self):
        if not self.permitted:
            raise ClientError("Denied")
        self.entered += 1
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1


class HostTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript("""
        CREATE TABLE cases(id INTEGER PRIMARY KEY, created_at TEXT,uid TEXT,number TEXT,court_id INTEGER,url TEXT);
        CREATE TABLE case_parties(id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
            role TEXT, is_client INTEGER, source TEXT, created_at TEXT,updated_at TEXT,passport TEXT);
        INSERT INTO cases VALUES(1,'created1','synthetic1','TEST-1',4,'https://example.invalid/1');
        INSERT INTO cases VALUES(2,'created2','synthetic2','TEST-2',4,'https://example.invalid/2');
        INSERT INTO case_parties VALUES(10,1,'Истец',1,'вручную','orig1','rev1','PARTY-ONLY-TEST');
        INSERT INTO case_parties VALUES(11,1,'Ответчик',1,'вручную','orig2','rev1','PARTY-SECOND');
        INSERT INTO case_parties VALUES(12,2,'Ответчик',1,'вручную','orig3','rev1','PARTY-OTHER-CASE');
        INSERT INTO case_parties VALUES(13,1,'Третье лицо',1,'сайт суда','orig4','rev1','PARTY-NOT-CONFIRMED');
        """)
        self.conn.commit()
        self.db = types.SimpleNamespace(conn=self.conn)
        self.protector = CountingProtector()
        self.admission = Admission()
        self.selected = True
        self.invalidations = 0
        self.preview_closes = 0

    def tearDown(self):
        self.conn.close()

    def host(self, case_id=1, party_id=10):
        def invalidate():
            self.invalidations += 1
        def close_preview():
            self.preview_closes += 1
        return ClientHost(self.db, self.protector, self.admission, case_id=case_id, party_id=party_id,
                          selection_current=lambda *_: self.selected,
                          invalidate_view=invalidate, close_preview=close_preview)

    def exists(self, name):
        return self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    def test_denied_and_wrong_party_do_not_migrate(self):
        self.admission.permitted = False
        with self.assertRaises(ClientError):
            self.host().start()
        self.assertFalse(self.exists("clients"))
        self.admission.permitted = True
        for pid in (12, 13):
            with self.assertRaises(ClientError):
                self.host(party_id=pid).start()
            self.assertFalse(self.exists("clients"))
        self.assertEqual(self.admission.active, 0)

    def test_additive_migration_no_copy_and_idempotent(self):
        before = self.conn.execute("SELECT * FROM case_parties ORDER BY id").fetchall()
        service = self.host().start()
        self.assertEqual(service.search(), ([], False))
        self.assertEqual(self.conn.execute("SELECT * FROM case_parties ORDER BY id").fetchall(), before)
        self.host().start()
        self.assertTrue(self.exists("client_party_links"))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM clients").fetchone()[0], 0)
        self.assertEqual(self.admission.active, 0)

    def test_schema_collision_rolls_back(self):
        self.conn.execute("CREATE TABLE client_party_links(x INTEGER)")
        self.conn.commit()
        with self.assertRaises(ClientError):
            self.host().start()
        self.assertFalse(self.exists("clients"))
        self.assertFalse(self.exists("case_client_links"))
        self.assertTrue(self.exists("client_party_links"))

    def test_explicit_role_link_no_piicopy_and_multiple_cases(self):
        first = self.host()
        s = first.start()
        cid = s.save(None, None, CLIENT)
        s.link(1, cid)
        self.assertEqual(s.preview(cid, 1, 1, ("first_name",)), (("first_name","Client"),))
        self.assertEqual(self.conn.execute("SELECT role,passport FROM case_parties WHERE id=10").fetchone(),
                         ("Истец","PARTY-ONLY-TEST"))
        self.assertEqual(self.conn.execute("SELECT party_role,client_id FROM client_party_links").fetchone(),
                         ("Истец",cid))
        second = self.host(case_id=2, party_id=12)
        t = second.start()
        t.read(cid)
        t.link(2, cid)
        self.assertEqual(t.links(cid), (1,2))
        self.assertEqual(self.conn.execute("SELECT case_id,party_role FROM client_party_links ORDER BY case_id").fetchall(),
                         [(1,"Истец"),(2,"Ответчик")])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM clients").fetchone()[0], 1)
        self.assertFalse(first.recheck())  # cross-window link change revokes old view
        self.assertEqual(self.admission.active, 0)

    def test_wrong_case_wrong_client_and_existing_role_rejected(self):
        h = self.host()
        s = h.start()
        a = s.save(None, None, CLIENT)
        s.link(1, a)
        b = s.save(None, None, CLIENT)
        with self.assertRaises(ClientError):
            s.link(1, a)  # a is not the selected observation
        with self.assertRaises(ClientError):
            s.link(2, b)
        with self.assertRaises(ClientError):
            s.link(1, b)  # different client, same selected party
        self.assertEqual(h.model.linked(1), (a,))
        self.assertEqual(h.model.linked(2), ())

    def test_unlink_does_not_remove_client_or_role_row(self):
        h = self.host()
        s = h.start()
        cid = s.save(None, None, CLIENT)
        s.link(1,cid)
        s.unlink(1,cid)
        self.assertEqual(h.model.linked(1), ())
        self.assertEqual(h.model.inspect(cid)[2]["first_name"], "Client")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM client_party_links").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM case_parties").fetchone()[0], 4)

    def test_metadata_recheck_invalidates_no_decrypt(self):
        h = self.host()
        s = h.start()
        cid = s.save(None, None, CLIENT)
        s.link(1,cid)
        count = self.protector.opens
        self.assertTrue(h.recheck())
        self.assertEqual(self.protector.opens, count)
        self.conn.execute("UPDATE clients SET revision=revision+1 WHERE id=?", (cid,))
        self.conn.commit()
        closes_before = self.preview_closes
        self.assertFalse(h.recheck())
        self.assertEqual(self.invalidations, 1)
        self.assertGreater(self.preview_closes, closes_before)
        self.assertEqual(self.protector.opens, count)
        with self.assertRaises(ClientError):
            s.read(cid)
        self.assertEqual(self.protector.opens, count)

    def test_case_party_and_selection_changes_revoke(self):
        h = self.host()
        h.start()
        self.conn.execute("UPDATE case_parties SET role='Ответчик',updated_at='rev2' WHERE id=10")
        self.conn.commit()
        self.assertFalse(h.recheck())
        h2 = self.host()
        h2.start()
        self.conn.execute("UPDATE cases SET number='TEST-CHANGED' WHERE id=1")
        self.conn.commit()
        self.assertFalse(h2.recheck())
        h3 = self.host()
        h3.start()
        self.selected = False
        self.assertFalse(h3.recheck())

    def test_own_revision_updates_observation_and_close_preview(self):
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        s.link(1,cid)
        s.save(cid,1,{**CLIENT,"first_name":"Changed"})
        self.assertTrue(h.recheck())
        with self.assertRaises(ClientError):
            s.preview(cid,1,1,("first_name",))
        self.assertEqual(s.preview(cid,2,1,("first_name",)), (("first_name","Changed"),))

    def test_wrong_party_link_rev_and_unrelated_transaction(self):
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        h.model.link(1,cid)  # simulate independent explicit case-only association
        self.assertFalse(h.recheck())
        h2 = self.host()
        t = h2.start()
        t.read(cid)
        with self.assertRaises(ClientError):
            t.preview(cid,1,1,("first_name",))  # no selected-party mapping
        t.link(1,cid)
        self.conn.execute("BEGIN")
        self.conn.execute("UPDATE cases SET number='uncommitted' WHERE id=2")
        with self.assertRaises(ClientError):
            t.read(cid)
        self.assertTrue(self.conn.in_transaction)
        self.conn.rollback()
        self.assertEqual(self.conn.execute("SELECT number FROM cases WHERE id=2").fetchone()[0], "TEST-2")

    def test_global_directory_requires_explicit_case_context(self):
        h = self.host(case_id=None, party_id=None)
        s = h.start()
        cid = s.save(None,None,CLIENT)
        self.assertEqual(s.read(cid)[2]["first_name"], "Client")
        with self.assertRaises(ClientError):
            s.link(1,cid)
        with self.assertRaises(ClientError):
            s.preview(cid,1,1,("first_name",))

    def test_admission_revoked_no_read(self):
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        count = self.protector.opens
        self.admission.permitted = False
        with self.assertRaises(ClientError):
            s.read(cid)
        self.assertEqual(self.invalidations,1)
        self.assertEqual(self.protector.opens,count)

    def test_direct_linked_uuid_beyond_search_cap_unreadable_unrelated(self):
        import uuid
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        s.link(1,cid)
        # 1001 earlier unrelated unreadable dummy records. A random v4 UUID
        # necessarily sorts after these small UUIDs by the version bits.
        self.conn.executemany("INSERT INTO clients(id,revision,protected_payload) VALUES(?,1,?)",
                              ((str(uuid.UUID(int=i)),b"unreadable-unrelated-test")
                               for i in range(1,1002)))
        self.conn.commit()
        self.assertGreater(self.conn.execute("SELECT count(*) FROM clients WHERE id<?",(cid,)).fetchone()[0],1000)
        count = self.protector.opens
        self.assertEqual(s.case_clients(1),(cid,))
        self.assertEqual(self.protector.opens,count)
        self.assertEqual(s.read(cid)[2]["first_name"],"Client")
        self.assertEqual(self.protector.opens,count+1)
        with self.assertRaises(ClientError):
            s.case_clients(2)

    def test_case_only_link_never_implies_procedural_role(self):
        h = self.host(case_id=1,party_id=None)
        s = h.start()
        cid = s.save(None,None,CLIENT)
        with self.assertRaises(ClientError):
            s.link(1,cid)
        h.model.link(1,cid)  # synthetic historic association, not role authorization
        self.assertFalse(h.recheck())
        k = self.host(case_id=1,party_id=None)
        t = k.start()
        self.assertEqual(t.case_clients(1),(cid,))
        t.read(cid)
        with self.assertRaises(ClientError):
            t.preview(cid,1,1,("first_name",))


    def test_linked_search_only_linked_and_partial(self):
        import uuid
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        s.link(1,cid)
        unrelated = h.model.create({"last_name":"Synthetic","first_name":"Client"})
        missing = str(uuid.UUID(int=1))
        self.conn.execute("INSERT INTO clients(id,revision,protected_payload) VALUES(?,1,?)",(missing,b"unreadable-fixture"))
        self.conn.execute("INSERT INTO case_client_links VALUES(1,?)",(missing,))
        self.conn.commit()
        self.assertFalse(h.recheck())  # membership changed, stale view revoked
        k = self.host()
        t = k.start()
        count = self.protector.opens
        self.assertEqual(set(t.case_clients(1)),{cid,missing})
        self.assertEqual(self.protector.opens,count)
        rows, partial = t.linked_search(1)
        self.assertEqual(rows,[(cid,"Synthetic Client",1,False)])
        self.assertTrue(partial)
        self.assertEqual(self.protector.opens,count+2)
        count = self.protector.opens
        with self.assertRaises(ClientError):
            t.linked_search(2)
        with self.assertRaises(ClientError):
            t.reference(unrelated)
        self.assertEqual(self.protector.opens,count)
        self.assertEqual(t.reference(cid),rows[0])
        self.assertNotIn("CLIENT-ONLY-TEST",str(rows))

    def test_linked_search_observed_and_same_names_roles(self):
        h = self.host()
        s = h.start()
        a = s.save(None,None,CLIENT)
        self.assertEqual(s.reference(a),(a,"Synthetic Client",1,False))
        s.link(1,a)
        k = self.host(party_id=11)
        t = k.start()
        b = t.save(None,None,CLIENT)
        t.link(1,b)
        self.assertFalse(h.recheck())  # even another link in the same case revokes old view
        rows, partial = t.linked_search(1,"Synthetic")
        self.assertFalse(partial)
        self.assertEqual({row[0] for row in rows},{a,b})
        self.assertEqual({row[1] for row in rows},{"Synthetic Client"})
        self.assertEqual(t.preview(b,1,1,("first_name",)),(("first_name","Client"),))
        t.read(a)
        with self.assertRaises(ClientError):
            t.preview(a,1,1,("first_name",))
        self.assertEqual(self.conn.execute("SELECT COUNT(DISTINCT party_role) FROM client_party_links").fetchone()[0],2)

    def test_unselected_linked_revision_and_admission_revoke_before_decrypt(self):
        h = self.host()
        s = h.start()
        cid = s.save(None,None,CLIENT)
        s.link(1,cid)
        k = self.host()
        t = k.start()
        t.linked_search(1)
        self.conn.execute("UPDATE clients SET revision=revision+1 WHERE id=?",(cid,))
        self.conn.commit()
        count = self.protector.opens
        self.assertFalse(k.recheck())
        self.assertEqual(self.protector.opens,count)
        with self.assertRaises(ClientError):
            t.linked_search(1)
        self.assertEqual(self.protector.opens,count)
        l = self.host()
        u = l.start()
        self.admission.permitted = False
        with self.assertRaises(ClientError):
            u.linked_search(1)
        self.assertEqual(self.protector.opens,count)

    def test_corrected_native_widget_host_signal(self):
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from courtmon.ui_client_directory import ClientDirectoryWidget
        app = QApplication.instance() or QApplication([])
        widgets = []
        def close_preview():
            if widgets and widgets[0]._preview is not None:
                widgets[0]._preview.reject()
                widgets[0]._preview = None
        def invalidate():
            self.invalidations += 1
            if widgets:
                widgets[0].lock()
        host = ClientHost(self.db, self.protector, self.admission,
                          case_id=1, party_id=10, selection_current=lambda *_: True,
                          close_preview=close_preview, invalidate_view=invalidate)
        service = host.start()
        cid = service.save(None,None,CLIENT)
        widget = ClientDirectoryWidget(service,case_id=1)
        widgets.append(widget)
        try:
            widget.resize(1024,768)
            widget.show()
            app.processEvents()
            self.assertEqual(widget.list.count(),0)  # default: only direct linked cards
            QTest.keyClick(widget.search_box, Qt.Key.Key_Return)  # explicit general search
            app.processEvents()
            widget.list.setCurrentRow(0)
            app.processEvents()
            self.assertEqual(widget._selected,cid)
            QTest.mouseClick(widget.link_button,Qt.MouseButton.LeftButton)
            app.processEvents()
            self.assertEqual(host.model.linked(1),(cid,))
            QTest.mouseClick(widget.preview_button,Qt.MouseButton.LeftButton)
            app.processEvents()
            preview = widget._preview
            self.assertIsNotNone(preview)
            checkbox = preview.checks["first_name"]
            QTest.mouseClick(checkbox,Qt.MouseButton.LeftButton,pos=QPoint(8,checkbox.height()//2))
            app.processEvents()
            self.assertIn("Client",preview.output.toPlainText())
            count = self.protector.opens
            self.conn.execute("UPDATE case_parties SET updated_at='changed' WHERE id=10")
            self.conn.commit()
            self.assertFalse(host.recheck())  # synchronous metadata-only signal
            app.processEvents()
            self.assertFalse(widget.isEnabled())
            self.assertEqual(widget.list.count(),0)
            self.assertTrue(all(not field.text() for field in widget.fields.values()))
            self.assertEqual(preview.output.toPlainText(),"")
            self.assertFalse(preview.isVisible())
            self.assertEqual(self.protector.opens,count)
        finally:
            widget.lock()
            widget.close()
            app.processEvents()


class CommercialAdmissionContractTest(unittest.TestCase):
    def test_calls_reviewed_gate_without_real_license(self):
        db = types.SimpleNamespace(get_setting=lambda key, default="":"synthetic-install" if key=="install_id" else default)
        admissions = []
        @contextmanager
        def paid(target):
            admissions.append(target)
            yield
        lic = types.SimpleNamespace(COMMERCIAL_BUILD=True, ui_allowed=lambda _: True,
                                    background_allowed=lambda _: True, paid_operation=paid)
        maintenance = types.SimpleNamespace(pending=lambda _:False)
        import courtmon as package
        with patch.object(package, "license", lic, create=True), patch.object(package, "maintenance", maintenance, create=True), patch.dict(sys.modules, {"courtmon.license":lic,"courtmon.maintenance":maintenance}):
            guard = CommercialClientAdmission(db, lambda target:target is db)
            self.assertTrue(guard.allowed())
            with guard.operation():
                pass
            self.assertEqual(admissions,[db])
            db.get_setting = lambda key, default="": default
            self.assertFalse(guard.allowed())  # do not initialize missing profile identity
            db.get_setting = lambda key, default="":"synthetic-install"
            maintenance.pending = lambda _:True
            self.assertFalse(guard.allowed())
            with self.assertRaises(ClientError):
                with guard.operation():
                    pass


if __name__ == "__main__":
    unittest.main()
