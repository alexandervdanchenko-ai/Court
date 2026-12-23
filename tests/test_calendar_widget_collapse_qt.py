"""Native Qt collapsed-calendar widget, only synthetic data and controller."""
from datetime import date
from pathlib import Path
import json
import os
import sqlite3
import unittest
from PySide6.QtCore import QObject,Qt,Signal,QRect
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtTest import QTest
from courtmon.internal_calendar import PersonalCalendar,PersonalDraft,project_calendar
from courtmon.ui_calendar_widget import DesktopCalendarWidget,COLLAPSED_KEY,GEOMETRY_KEY,TOP_KEY,clamp_geometry
from courtmon.ui_internal_calendar import ROLE

DAY=date(2026,12,23)

class Settings:
    def __init__(self):self.values={}
    def get_setting(self,k,default=""):return self.values.get(k,default)
    def set_setting(self,k,v):self.values[k]=v

class Controller(QObject):
    snapshotChanged=Signal()
    statusChanged=Signal(str)
    accessInvalidated=Signal()
    def __init__(self):
        super().__init__()
        self.active=False;self.requests=0
        self.conn=sqlite3.connect(":memory:")
        self.store=PersonalCalendar(self.conn,"collapse-fixture")
        self.store.initialize()
        self.store.create(PersonalDraft("task","Учебная задача",due=DAY))
        self.events=[dict(uid="fixture-hearing",kind="hearing",procedural_type="preliminary",
             summary="Предварительное заседание: Учебное дело",all_day=DAY,case_ref="1")]
    def set_widget_active(self,on):
        changed=self.active!=on;self.active=on
        if on and changed:self.snapshotChanged.emit()
    def widget_projection(self,first,last,today):
        self.requests+=1
        assert self.active
        return project_calendar(self.store,self.events,first=first,last=last,today=today)
    def snapshot_status(self):return "Только синтетические данные"
    def open_court_ref(self,ref):return ref=="1"

class CollapseWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
    def setUp(self):
        self.db=Settings();self.controller=Controller()
        self.main=QWidget();self.main.show()
        self.widget=DesktopCalendarWidget(self.controller,self.db,lambda:None,today=DAY)
        self.widget.show();self.app.processEvents()
    def tearDown(self):
        self.widget.shutdown();self.main.close();self.app.processEvents()
        self.controller.conn.close()
    def click(self):
        QTest.mouseClick(self.widget.collapse,Qt.MouseButton.LeftButton);self.app.processEvents()
    def test_compact_header_stays_visible_and_no_polling_or_pin(self):
        w=self.widget
        self.assertTrue(w.isVisible())
        self.assertEqual(w.agenda.count(),2)
        self.assertFalse(w.pin.isChecked())
        self.assertFalse(w.windowFlags()&Qt.WindowType.WindowStaysOnTopHint)
        old_height=w.height(); before=self.controller.requests
        self.main.hide();self.app.processEvents()
        self.assertTrue(w.isVisible())
        self.click()
        self.assertTrue(w.isVisible())
        self.assertLess(w.height(),old_height/2)
        self.assertTrue(w.grid.isHidden())
        self.assertTrue(w.agenda.isHidden())
        self.assertFalse(self.controller.active)
        self.assertEqual(w.agenda.count(),0)
        self.assertNotIn("Учебное",w.period.text())
        self.assertEqual(w.collapse.text(),"Развернуть")
        self.assertEqual(self.db.values[COLLAPSED_KEY],"1")
        self.controller.snapshotChanged.emit();self.app.processEvents()
        self.assertEqual(self.controller.requests,before)
        path=os.environ.get("COURTMON_WIDGET_VISUAL")
        if path:
            self.assertTrue(w.grab().save(str(Path(path)/("collapsed-"+os.environ.get("QT_SCALE_FACTOR","1")+".png"))))
        self.click()
        self.assertTrue(self.controller.active)
        self.assertEqual(w.agenda.count(),2)
        self.assertGreaterEqual(w.height(),old_height*.8)
        self.assertEqual(self.db.values[COLLAPSED_KEY],"0")
        self.assertTrue(any("Предварительное заседание" in w.agenda.item(i).text() for i in range(w.agenda.count())))
        if path:
            self.assertTrue(w.grab().save(str(Path(path)/("expanded-"+os.environ.get("QT_SCALE_FACTOR","1")+".png"))))
    def test_persist_only_expanded_geometry_and_user_chosen_collapse(self):
        w=self.widget
        size=w.size()
        self.click()
        self.assertTrue(w._collapsed)
        w.hide();self.app.processEvents()
        x,y,width,height=json.loads(self.db.values[GEOMETRY_KEY])
        self.assertEqual((width,height),(size.width(),size.height()))
        self.assertEqual(self.db.values[COLLAPSED_KEY],"1")
        before=self.controller.requests
        another=DesktopCalendarWidget(self.controller,self.db,lambda:None,today=DAY)
        try:
            another.show();self.app.processEvents()
            self.assertTrue(another._collapsed)
            self.assertLess(another.height(),size.height()/2)
            self.assertEqual(self.controller.requests,before)
            self.assertFalse(another.pin.isChecked())
        finally:another.shutdown()
    def test_invalidation_while_collapsed_clears_and_hides(self):
        self.click()
        self.controller.accessInvalidated.emit();self.app.processEvents()
        self.assertFalse(self.widget.isVisible())
        self.assertFalse(self.controller.active)
        self.assertFalse(self.widget._items)
        self.assertEqual(self.widget.agenda.count(),0)
    def test_compact_clamp_on_secondary_and_small_screen(self):
        a=QRect(-300,0,300,220)
        g=clamp_geometry(QRect(-100,10,290,60),[a],minimum=(280,60),fallback=(300,60))
        self.assertTrue(a.contains(g));self.assertLess(g.height(),100)
