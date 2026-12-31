"""Read-only synthetic two-component shell; not a CourtMonitor application."""
import contextlib
import os
import sqlite3
import socket
import sys
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

TODAY = date(2027, 1, 1)
INITIAL = (
    {"uid": "hearing-shell-fixture", "kind": "hearing", "summary": "Условное заседание",
     "start": datetime(2027, 1, 1, 9, 15, tzinfo=timezone.utc),
     "end": datetime(2027, 1, 1, 9, 45, tzinfo=timezone.utc)},
    {"uid": "deadline-shell-fixture", "kind": "deadline",
     "summary": "Условный срок", "all_day": TODAY},
)
REPLACEMENT = (
    {"uid": "deadline-shell-replacement", "kind": "deadline",
     "summary": "Новая условная запись", "all_day": TODAY},
)
PRODUCT_MODULES = {
    "courtmon", "courtmon.constants", "courtmon.display",
    "courtmon.ui_responsive_filters", "courtmon.internal_calendar",
    "courtmon.theme", "courtmon.ui_control_style", "courtmon.ui_internal_calendar",
}


def deny(*args, **kwargs):
    raise AssertionError("fixture forbidden operation")


class ReadOnlyProjectionStore:
    """No connection, persistence, real cases or record mutation interface."""
    def __init__(self):
        self.calls = []

    def for_projection(self, first, last, today):
        assert isinstance(first, date) and isinstance(last, date)
        assert today == TODAY and 0 <= (last - first).days <= 41
        self.calls.append((first, last, today))
        return ()


def assert_closure(test, *, complete=False):
    found = {name for name in sys.modules if name == "courtmon" or name.startswith("courtmon.")}
    test.assertTrue(found <= PRODUCT_MODULES)
    if complete:
        test.assertEqual(found, PRODUCT_MODULES)


class PureShellInputsTests(unittest.TestCase):
    def test_exact_pure_display_and_projection_no_db(self):
        with patch.object(sqlite3,"connect",side_effect=deny), patch.object(socket,"socket",side_effect=deny):
            from courtmon.constants import CATEGORIES
            from courtmon.display import short_category, natural_key
            from courtmon.internal_calendar import project_calendar
            self.assertEqual(short_category(CATEGORIES[0]),"ГПК")
            self.assertEqual(sorted(["10","2"],key=natural_key),["2","10"])
            store=ReadOnlyProjectionStore()
            result=project_calendar(store,INITIAL,first=TODAY,last=TODAY,today=TODAY)
            self.assertEqual(len(result.scheduled),2)
            self.assertTrue(all(x.case_ref is None for x in result.scheduled))
            self.assertEqual(store.calls,[(TODAY,TODAY,TODAY)])
            assert_closure(self)


class NativeComponentsShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin" or os.uname().machine != "arm64":
            raise unittest.SkipTest("native ARM64 macOS fixture required")
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise AssertionError("explicit offscreen platform required")
        from PySide6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication(["SyntheticComponentsShell"])
        assert cls.app.platformName()=="offscreen"

    def setUp(self):
        self.guard=contextlib.ExitStack()
        self.addCleanup(self.guard.close)
        self.guard.enter_context(patch.object(sqlite3,"connect",side_effect=deny))
        self.guard.enter_context(patch.object(socket,"socket",side_effect=deny))
        from PySide6.QtWidgets import QWidget,QVBoxLayout,QTabWidget,QComboBox
        from courtmon.constants import CATEGORIES,PLATFORMS
        from courtmon.display import short_category
        from courtmon.ui_responsive_filters import ResponsiveFilterBar
        from courtmon import theme
        from courtmon.internal_calendar import PersonalCalendar
        from courtmon.ui_internal_calendar import InternalCalendarView,ROLE
        self.assertEqual(short_category(CATEGORIES[0]),"ГПК")
        # No product write/refresh/bootstrap entry point is callable here.
        for name in ("__init__","initialize","create","get","update","delete","for_projection"):
            self.guard.enter_context(patch.object(PersonalCalendar,name,deny))
        for name in ("apply","_brand_images","_images","_save_wide","_starfield","_load_fonts"):
            self.guard.enter_context(patch.object(theme,name,deny))
        for name in ("refresh_court","create_record","edit_record","complete_record","delete_record"):
            self.guard.enter_context(patch.object(InternalCalendarView,name,deny))
        self.role=ROLE
        self.store=ReadOnlyProjectionStore()
        self.shell=QWidget()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(self.shell.close)
        self.shell.setObjectName("syntheticReadOnlyComponentsShell")
        root=QVBoxLayout(self.shell)
        self.tabs=QTabWidget()
        root.addWidget(self.tabs)
        self.filter_page=QWidget()
        panel=QVBoxLayout(self.filter_page)
        self.category=QComboBox()
        self.category.addItems(CATEGORIES)
        self.platform=QComboBox()
        self.platform.addItems(list(PLATFORMS.values()))
        self.bar=ResponsiveFilterBar((("Категория:",self.category),("Платформа:",self.platform)))
        panel.addWidget(self.bar)
        panel.addStretch(1)
        self.tabs.addTab(self.filter_page,"Условные фильтры")
        self.calendar=InternalCalendarView(self.store,court_events=INITIAL,today=TODAY,
                                           view_timezone="Europe/Moscow")
        self.tabs.addTab(self.calendar,"Условный календарь")
        self.shell.resize(1200,900)
        self.shell.show()
        self.app.processEvents()
        self.assertTrue(self.shell.isVisible())
        self.assertEqual(self.tabs.count(),2)
        assert_closure(self,complete=True)

    def switch(self,index):
        self.tabs.setCurrentIndex(index)
        self.app.processEvents()
        self.assertEqual(self.tabs.currentIndex(),index)
        self.assertTrue(self.tabs.currentWidget().isVisible())

    def mode(self,value):
        self.calendar.mode.setCurrentIndex(self.calendar.mode.findData(value))
        self.app.processEvents()
        self.assertEqual(self.calendar.mode.currentData(),value)

    def test_tab_switch_preserves_filter_values_and_calendar_state(self):
        self.switch(0)
        self.assertTrue(self.bar.isVisible())
        self.assertTrue(self.category.isVisible() and self.platform.isVisible())
        self.assertEqual(self.bar.objectName(),"responsiveCaseFilters")
        self.assertGreater(self.bar.width(),0)
        self.category.setCurrentIndex(1)
        self.platform.setCurrentIndex(1)
        self.assertEqual(self.category.accessibleName(),"Категория")
        self.assertEqual(self.platform.accessibleName(),"Платформа")
        group_ids=[id(g) for g in self.bar.groups]
        self.switch(1)
        self.assertFalse(self.filter_page.isVisible())
        self.assertEqual((self.calendar.grid.rowCount(),self.calendar.grid.columnCount()),(6,7))
        self.mode("week")
        self.assertEqual((self.calendar.grid.rowCount(),self.calendar.grid.columnCount()),(25,7))
        self.assertIn("Условное заседание",self.calendar.grid.item(13,4).text())
        self.mode("day")
        self.assertEqual((self.calendar.grid.rowCount(),self.calendar.grid.columnCount()),(25,1))
        self.assertEqual(self.calendar.grid.item(0,0).data(self.role),TODAY.isoformat())
        self.assertIn("Условный срок",self.calendar.grid.item(0,0).text())
        self.calendar.next.click()
        self.app.processEvents()
        self.assertEqual(self.calendar.anchor,date(2027,1,2))
        self.switch(0)
        self.assertEqual([id(g) for g in self.bar.groups],group_ids)
        self.assertEqual(self.category.currentIndex(),1)
        self.assertEqual(self.platform.currentIndex(),1)
        self.category.setCurrentIndex(0)
        self.switch(1)
        self.assertEqual(self.calendar.mode.currentData(),"day")
        self.assertEqual(self.calendar.anchor,date(2027,1,2))
        self.calendar.now.click()
        self.app.processEvents()
        self.assertEqual(self.calendar.anchor,TODAY)
        self.switch(0)
        self.assertEqual(self.category.currentIndex(),0)
        self.assertEqual(self.platform.currentIndex(),1)
        self.assertTrue(self.store.calls)
        assert_closure(self,complete=True)

    def test_hidden_calendar_refresh_is_local_and_preserves_filters(self):
        self.switch(1)
        self.mode("day")
        self.assertEqual(self.calendar.lists["day"].count(),2)
        self.switch(0)
        self.category.setCurrentIndex(1)
        self.assertFalse(self.calendar.isVisible())
        self.assertTrue(self.calendar.set_court_events(REPLACEMENT))
        self.assertTrue(self.calendar._pending_projection)
        self.switch(1)
        self.assertIsNone(self.calendar._pending_projection)
        self.assertEqual(self.calendar.lists["day"].count(),1)
        self.assertIn("Новая условная запись",self.calendar.grid.item(0,0).text())
        self.assertNotIn("Условное заседание",self.calendar.grid.item(13,0).text())
        before=self.calendar._projection
        self.assertFalse(self.calendar.set_court_events(({"uid":"shell-invalid"},)))
        self.assertIs(self.calendar._projection,before)
        self.calendar.lists["day"].setCurrentRow(0)
        self.app.processEvents()
        self.assertFalse(self.calendar.case.isEnabled())
        self.assertFalse(self.calendar.edit.isEnabled())
        self.assertFalse(self.calendar.remove.isEnabled())
        self.assertFalse(self.calendar.done.isEnabled())
        self.switch(0)
        self.assertEqual(self.category.currentIndex(),1)
        self.assertTrue(self.bar.isVisible())
        assert_closure(self,complete=True)


if __name__=="__main__":
    unittest.main()
