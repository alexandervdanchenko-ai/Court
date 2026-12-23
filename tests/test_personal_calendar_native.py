"""Synthetic offscreen Qt acceptance for personal calendar tab/widget only.

No MainWindow, Service, external communication or real profile. Run with
QT_QPA_PLATFORM=offscreen and isolated test environment. Native acceptance
candidate; not yet run by the source-preparation agent.
"""
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
from contextlib import closing

from PySide6.QtWidgets import QApplication
from courtmon.calendar_local import MARKER
from courtmon.internal_calendar import PersonalDraft
from courtmon.ui_calendar_tab import CalendarTab
from courtmon.ui_calendar_widget import DesktopCalendarWidget


class Source:
    def __init__(self,path):
        self.path=path
        self.settings={}
        self.row={"id":41,"created_at":"2026-12-23 09:00","court_id":7,"number":"2-41/2026",
                  "uid":"synthetic-uid","url":"https://example.invalid/case"}
    def cases(self):return [dict(self.row)]
    def case(self,cid):return dict(self.row) if cid==41 else None
    def get_setting(self,key,default=""):return self.settings.get(key,default)
    def set_setting(self,key,value):self.settings[key]=value


class PersonalCalendarNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.local=self.root/"local"
        self.path=self.make_db("court")
        self.raw=self.path.read_bytes()
        self.db=Source(self.path)
        self.allowed=True
        self.opened=[]
        self.today=datetime.now(ZoneInfo("Europe/Moscow")).date()
        self.events=[dict(uid="hearing-synthetic",kind="hearing",summary="Synthetic hearing",
                          all_day=self.today,case_ref="41",status="open")]
        self.root_patch=patch("courtmon.layout.default_root",return_value=self.local)
        self.collect_patch=patch("courtmon.calendar_projection.collect_internal",return_value=self.events)
        self.root_patch.start()
        self.collect=self.collect_patch.start()
        self.tab=CalendarTab(self.db,self.open_case,access_allowed=lambda:self.allowed)
        self.widget=None

    def make_db(self,name):
        path=self.root/name/"court_monitor.db"
        path.parent.mkdir()
        with closing(sqlite3.connect(path)) as con,con:
            con.execute("CREATE TABLE cases(id INTEGER PRIMARY KEY, label TEXT)")
            con.execute("INSERT INTO cases VALUES(41,'synthetic')")
        return path

    def pump(self):
        for _ in range(5):self.app.processEvents()

    def open_case(self,cid,identity):
        self.opened.append((cid,identity))
        return True

    def tearDown(self):
        if self.widget is not None:
            self.widget.shutdown()
            self.widget.deleteLater()
        self.tab.close_calendar()
        self.tab.close()
        self.tab.deleteLater()
        self.pump()
        self.collect_patch.stop()
        self.root_patch.stop()
        self.temp.cleanup()

    def open_tab(self):
        self.tab.resize(950,680)
        self.tab.show()
        self.pump()
        self.assertIsNotNone(self.tab.store)
        self.assertIsNotNone(self.tab.view)
        self.assertTrue((self.path.parent/MARKER).exists())

    def open_widget(self):
        self.widget=DesktopCalendarWidget(self.tab,self.db,lambda:None,today=self.today)
        self.widget.show()
        self.pump()
        self.assertTrue(self.widget.isVisible())
        self.assertIs(self.widget.controller,self.tab)

    def test_actual_controller_collapse(self):
        self.open_widget()
        before=self.collect.call_count
        self.widget.set_collapsed(True);self.pump()
        self.tab.mark_dirty();self.pump()
        self.assertEqual(self.collect.call_count,before)
        self.assertFalse(self.tab._widget_active)
        self.widget.set_collapsed(False);self.pump()
        self.assertEqual(self.collect.call_count,before+1)
        self.assertIn("court:hearing-synthetic",self.widget._items)

    def test_lazy_shared_widget_no_hidden_poll_and_separate_storage(self):
        self.assertIsNone(self.tab.store)
        self.assertFalse((self.path.parent/MARKER).exists())
        self.tab.mark_dirty()
        self.pump()
        self.collect.assert_not_called()
        self.open_tab()
        self.assertEqual(self.collect.call_count,1)
        self.assertEqual(self.path.read_bytes(),self.raw)
        record=self.tab.store.create(PersonalDraft("task","Synthetic local task",due=self.today))
        self.tab.view.refresh()
        self.tab._records_changed()
        self.open_widget()
        self.assertEqual(self.collect.call_count,1)
        self.assertIn("personal:"+record.id,self.widget._items)
        self.assertIn("court:hearing-synthetic",self.widget._items)
        self.tab.hide()
        self.pump()
        self.assertTrue(self.widget.isVisible())
        self.tab.mark_dirty()
        self.tab.mark_dirty()
        self.pump()
        self.assertEqual(self.collect.call_count,2)
        self.widget.hide()
        self.pump()
        self.assertFalse(self.widget.isVisible())
        self.tab.mark_dirty()
        self.pump()
        self.assertEqual(self.collect.call_count,2)
        self.assertEqual(self.path.read_bytes(),self.raw)

    def test_exact_case_routing_and_access_invalidation(self):
        self.open_tab()
        self.open_widget()
        store=self.tab.store
        self.assertTrue(self.tab.open_court_ref("41"))
        self.assertEqual([x[0] for x in self.opened],[41])
        self.db.row["created_at"]="reused row identity"
        self.assertFalse(self.tab.open_court_ref("41"))
        self.assertEqual(len(self.opened),1)
        self.allowed=False
        self.assertFalse(self.tab.recheck_profile())
        self.pump()
        self.assertIsNone(self.tab.store)
        self.assertIsNone(self.tab.view)
        self.assertTrue(store.closed)
        self.assertFalse(self.widget.isVisible())
        self.assertEqual(self.widget._items,{})
        self.assertEqual(self.widget.agenda.count(),0)
        self.assertEqual(self.path.read_bytes(),self.raw)

    def test_profile_switch_closes_store_and_blanks_widget(self):
        self.open_tab()
        self.open_widget()
        store=self.tab.store
        self.db.path=self.make_db("other")
        self.assertFalse(self.tab.recheck_profile())
        self.pump()
        self.assertTrue(store.closed)
        self.assertIsNone(self.tab.store)
        self.assertFalse(self.widget.isVisible())
        self.assertEqual(self.widget._items,{})
        self.assertFalse((self.db.path.parent/MARKER).exists())


if __name__=="__main__":
    unittest.main()
