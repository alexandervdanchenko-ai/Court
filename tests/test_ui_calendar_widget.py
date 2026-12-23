"""Synthetic Qt tests: independent widget, shared calendar controller, no polling."""
from datetime import date, datetime, timedelta
import sqlite3
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from courtmon.internal_calendar import PersonalCalendar, PersonalDraft
from courtmon.ui_calendar_tab import CalendarTab
from courtmon.ui_calendar_widget import DesktopCalendarWidget, clamp_geometry, GEOMETRY_KEY, TOP_KEY
from courtmon.ui_internal_calendar import ROLE
from courtmon import license as LIC

TODAY=date(2026,12,23)


class DB:
    def __init__(self):
        self.settings={}
        self.row=dict(id=14,created_at="2026-01-01 09:00",court_id=1,
                      uid="u",url="https://court.example/14",number="14")
    def get_setting(self,key,default=""):
        return self.settings.get(key,default)
    def set_setting(self,key,value):
        self.settings[key]=value
    def cases(self):
        return [self.row]
    def case(self,cid):
        return self.row if cid==self.row["id"] else None


class WidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.db=DB()
        self.conn=sqlite3.connect(":memory:")
        self.store=PersonalCalendar(self.conn,"local")
        self.store.initialize()
        self.store.require=Mock()
        self.store.close=Mock()
        self.store.create(PersonalDraft("task","Задача",due=TODAY))
        self.store.create(PersonalDraft("task","Старый срок",due=TODAY-timedelta(days=40)))
        self.events=[dict(uid="hearing-1",kind="hearing",summary="Без часа",all_day=TODAY,case_ref="14")]
        self.open_case=Mock()
        self.open_calendar=Mock()
        self.main=QWidget()
        self.tab=CalendarTab(self.db,self.open_case,parent=self.main)
        self.widget=DesktopCalendarWidget(self.tab,self.db,self.open_calendar,today=TODAY)
        self.patches=[
            patch.object(LIC,"ui_allowed",return_value=True),
            patch.object(LIC,"COMMERCIAL_BUILD",False),
            patch("courtmon.ui_calendar_tab.ProfileCalendar.open",return_value=self.store),
            patch("courtmon.calendar_sync.collect_internal",create=True,return_value=self.events),
        ]
        self.allowed,self.commercial,self.store_open,self.collect=[p.start() for p in self.patches]

    def tearDown(self):
        self.tab.close_calendar()
        self.widget.shutdown()
        self.main.close();self.app.processEvents()
        for p in reversed(self.patches):p.stop()
        self.conn.close()

    def show_widget(self):
        self.widget.show()
        self.app.processEvents()

    def test_actual_controller_collapse(self):
        self.show_widget()
        before=self.collect.call_count
        self.widget.set_collapsed(True);self.app.processEvents()
        self.tab.mark_dirty();self.app.processEvents()
        self.assertEqual(self.collect.call_count,before)
        self.assertFalse(self.tab._widget_active)
        self.widget.set_collapsed(False);self.app.processEvents()
        self.assertEqual(self.collect.call_count,before+1)
        self.assertIn("court:hearing-1",self.widget._items)

    def test_widget_only_lazy_shared_no_second_monitor(self):
        self.assertIsNone(self.tab.store)
        self.assertIsNone(self.tab.view)
        self.collect.assert_not_called()
        self.show_widget()
        self.assertIs(self.tab.store,self.store)
        self.assertIsNone(self.tab.view)
        self.assertEqual(self.collect.call_count,1)
        self.assertEqual(self.store_open.call_count,1)
        self.assertEqual(self.widget.agenda.count(),3)
        self.main.show();self.app.processEvents()
        self.assertIsNotNone(self.tab.view)
        self.assertIs(self.tab.view.store,self.store)
        self.assertEqual(self.store_open.call_count,1)
        # One coalesced scheduler event fan-out to both views.
        before=self.collect.call_count
        self.tab.mark_dirty();self.tab.mark_dirty()
        self.app.processEvents()
        self.assertEqual(self.collect.call_count,before+1)
        self.main.hide();self.app.processEvents()
        self.assertTrue(self.widget.isVisible())
        # Hidden main tab stays stale while widget receives the same snapshot.
        self.tab.mark_dirty();self.app.processEvents()
        self.assertTrue(self.tab._view_stale)
        self.widget.hide();self.app.processEvents()
        before=self.collect.call_count
        self.tab.mark_dirty();self.tab.mark_dirty();self.app.processEvents()
        self.assertEqual(self.collect.call_count,before)
        self.show_widget();self.assertEqual(self.collect.call_count,before+1)

    def test_records_update_widget_without_court_rescan_and_case_signal(self):
        self.show_widget()
        before=self.collect.call_count
        self.store.create(PersonalDraft("task","Новая задача",due=TODAY))
        self.tab.snapshotChanged.emit();self.app.processEvents()
        self.assertEqual(self.collect.call_count,before)
        self.assertTrue(any("Новая задача" in self.widget.agenda.item(i).text()
                            for i in range(self.widget.agenda.count())))
        for i in range(self.widget.agenda.count()):
            if self.widget.agenda.item(i).data(ROLE)=="court:hearing-1":
                self.widget.agenda.setCurrentRow(i)
                break
        self.assertTrue(self.widget.case.isEnabled())
        QTest.mouseClick(self.widget.case,Qt.MouseButton.LeftButton)
        self.assertEqual(self.open_case.call_args.args[0],14)
        self.open_case.reset_mock()
        self.db.row["created_at"]="2026-02-02"
        QTest.mouseClick(self.widget.case,Qt.MouseButton.LeftButton)
        self.open_case.assert_not_called()
        QTest.mouseClick(self.widget.open,Qt.MouseButton.LeftButton)
        self.open_calendar.assert_called_once()

    def test_minimize_hide_pin_geometry_and_lock(self):
        self.show_widget()
        self.assertFalse(self.widget.pin.isChecked())
        self.widget.pin.setChecked(True);self.app.processEvents()
        self.assertEqual(self.db.settings[TOP_KEY],"1")
        self.assertTrue(bool(self.widget.windowFlags()&Qt.WindowType.WindowStaysOnTopHint))
        self.widget.showMinimized();self.app.processEvents()
        self.assertFalse(self.tab._widget_active)
        before=self.collect.call_count
        self.tab.mark_dirty();self.app.processEvents()
        self.assertEqual(self.collect.call_count,before)
        self.widget.showNormal();self.app.processEvents()
        self.assertTrue(self.tab._widget_active)
        self.assertEqual(self.collect.call_count,before+1)
        self.widget.hide();self.app.processEvents()
        self.assertIn(GEOMETRY_KEY,self.db.settings)
        self.show_widget()
        self.tab.recheck_access(True)
        self.assertFalse(self.widget.isVisible())
        self.assertEqual(self.widget.agenda.count(),0)
        self.assertIsNone(self.widget.grid.item(0,0))
        self.assertEqual(self.widget._items,{})
        self.assertIsNone(self.tab.store)
        self.store.close.assert_called_once()

    def test_account_switch_drops_widget_immediately(self):
        self.show_widget()
        with patch("courtmon.ui_calendar_tab.unlocked_owner",return_value="other"):
            self.tab.recheck_access(False)
        self.assertFalse(self.widget.isVisible())
        self.assertFalse(self.widget._items)
        self.assertIsNone(self.tab.store)

    def test_main_menu_off_and_blocked_do_not_build(self):
        from courtmon.ui_main import MainWindow
        fake=Mock()
        fake._calendar_widget=None;fake._commercial_switch=None
        fake.db=self.db
        MainWindow._toggle_calendar_widget(fake,False)
        fake._lazy_tab.assert_not_called()
        self.allowed.return_value=False
        MainWindow._toggle_calendar_widget(fake,True)
        fake._lazy_tab.assert_not_called()
        self.allowed.return_value=True
        fake._lazy_tab.return_value=self.tab
        with patch("courtmon.ui_calendar_widget.DesktopCalendarWidget",return_value=self.widget) as maker:
            MainWindow._toggle_calendar_widget(fake,True)
            self.app.processEvents()
            MainWindow._toggle_calendar_widget(fake,True)
            self.app.processEvents()
            maker.assert_called_once()
        fake._lazy_tab.assert_called_once_with("calendar")
        self.assertIs(fake._calendar_widget,self.widget)
        self.store_open.assert_called_once()
        MainWindow._toggle_calendar_widget(fake,False)
        self.assertFalse(self.widget.isVisible())

    def test_clamp_negative_screen_and_missing_monitor(self):
        primary=QRect(0,0,1200,800)
        left=QRect(-1000,0,1000,700)
        rect=clamp_geometry(QRect(-950,20,390,470),[primary,left])
        self.assertTrue(left.contains(rect))
        self.assertLess(rect.x(),0)
        removed=clamp_geometry(QRect(-950,20,390,470),[primary])
        self.assertTrue(primary.contains(removed))
        huge=clamp_geometry(QRect(2000,2000,9999,9999),[QRect(0,0,480,400)])
        self.assertTrue(QRect(0,0,480,400).contains(huge))


if __name__=="__main__":
    unittest.main()
