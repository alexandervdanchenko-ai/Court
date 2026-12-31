"""Actual CourtMonitor calendar component; fixture-only, no profile or DB."""
import os
import sqlite3
import socket
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

TODAY = date(2027, 1, 1)
EVENTS = (
    {"uid": "hearing-synthetic-time", "kind": "hearing",
     "summary": "Синтетическое заседание",
     "start": datetime(2027, 1, 1, 9, 15, tzinfo=timezone.utc),
     "end": datetime(2027, 1, 1, 9, 45, tzinfo=timezone.utc)},
    {"uid": "deadline-synthetic-day", "kind": "deadline",
     "summary": "Синтетический срок", "all_day": TODAY},
)
ALLOWED_PRODUCT_MODULES = {
    "courtmon", "courtmon.internal_calendar", "courtmon.theme",
    "courtmon.ui_control_style", "courtmon.ui_internal_calendar",
}


class SyntheticReadOnlyStore:
    """No DB, persistence, real cases, network, or mutable record interface."""
    def __init__(self):
        self.calls = []

    def for_projection(self, first, last, today):
        assert isinstance(first, date) and isinstance(last, date)
        assert today == TODAY and 0 <= (last - first).days <= 41
        self.calls.append((first, last, today))
        return ()


def assert_product_closure(test):
    actual = {k for k in sys.modules if k == "courtmon" or k.startswith("courtmon.")}
    test.assertTrue(actual <= ALLOWED_PRODUCT_MODULES)


class CalendarProjectionFixtureTests(unittest.TestCase):
    def test_projection_pure_synthetic_not_db(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("DB not allowed")), \
             patch.object(socket, "socket", side_effect=AssertionError("network not allowed")):
            from courtmon.internal_calendar import project_calendar
            store = SyntheticReadOnlyStore()
            result = project_calendar(store, EVENTS, first=TODAY, last=TODAY,
                                      today=TODAY, view_timezone="Europe/Moscow")
            self.assertEqual(len(result.scheduled), 2)
            self.assertEqual(result.overdue, ())
            self.assertEqual(result.undated, ())
            self.assertEqual(store.calls, [(TODAY,TODAY,TODAY)])
            self.assertTrue(all(x.case_ref is None for x in result.scheduled))
            assert_product_closure(self)


class NativeCalendarFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform != "darwin" or os.uname().machine != "arm64":
            raise unittest.SkipTest("native ARM64 macOS fixture required")
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise AssertionError("explicit offscreen platform required")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["SyntheticCalendarFixture"])
        assert cls.app.platformName() == "offscreen"

    def setUp(self):
        self.db = patch.object(sqlite3, "connect", side_effect=AssertionError("DB not allowed"))
        self.net = patch.object(socket, "socket", side_effect=AssertionError("network not allowed"))
        self.db.start()
        self.addCleanup(self.db.stop)
        self.net.start()
        self.addCleanup(self.net.stop)
        from courtmon.ui_internal_calendar import InternalCalendarView, ROLE
        self.role = ROLE
        self.store = SyntheticReadOnlyStore()
        self.view = InternalCalendarView(self.store, court_events=EVENTS,
                                       today=TODAY, view_timezone="Europe/Moscow")
        self.addCleanup(self.app.processEvents)
        self.addCleanup(self.view.close)
        self.view.resize(1200, 900)
        self.view.show()
        self.app.processEvents()
        self.assertTrue(self.view.isVisible())
        assert_product_closure(self)

    def geometry(self, rows, columns):
        self.assertEqual((self.view.grid.rowCount(), self.view.grid.columnCount()), (rows,columns))
        for r in range(rows):
            for c in range(columns):
                self.assertIsNotNone(self.view.grid.item(r,c))
        self.assertGreater(self.view.grid.viewport().width(),0)
        self.assertGreater(self.view.grid.viewport().height(),0)

    def switch(self, mode):
        self.view.mode.setCurrentIndex(self.view.mode.findData(mode))
        self.app.processEvents()
        self.assertEqual(self.view.mode.currentData(), mode)

    def test_month_grid_cross_year_and_snapshot(self):
        self.geometry(6,7)
        self.assertEqual(self.view.grid.item(0,0).data(self.role),"2026-12-28")
        self.assertEqual(self.view.grid.item(5,6).data(self.role),"2027-02-07")
        self.assertEqual(self.view.grid.item(0,4).data(self.role),TODAY.isoformat())
        self.assertEqual(self.view.period.text(),"Январь 2027")
        self.assertEqual(self.view.lists["day"].count(),2)
        self.assertIn("Синтетический срок", self.view.grid.item(0,4).toolTip())
        self.assertIn("Синтетическое заседание", self.view.grid.item(0,4).toolTip())
        self.assertEqual(self.view._range(),(date(2026,12,28),date(2027,2,7)))
        self.view.next.click()
        self.app.processEvents()
        self.assertEqual(self.view.period.text(),"Февраль 2027")
        self.view.now.click()
        self.app.processEvents()
        self.assertEqual(self.view.period.text(),"Январь 2027")

    def test_week_day_hour_slots_and_case_actions_denied(self):
        self.switch("week")
        self.geometry(25,7)
        self.assertEqual(self.view.grid.item(0,0).data(self.role),"2026-12-28")
        self.assertEqual(self.view.grid.item(0,6).data(self.role),"2027-01-03")
        self.assertIn("Синтетический срок",self.view.grid.item(0,4).text())
        self.assertIn("Синтетическое заседание",self.view.grid.item(13,4).text())
        self.assertNotIn("Синтетическое заседание",self.view.grid.item(12,4).text())
        self.switch("day")
        self.geometry(25,1)
        self.assertEqual(self.view.grid.item(0,0).data(self.role),TODAY.isoformat())
        self.assertIn("Синтетический срок",self.view.grid.item(0,0).text())
        self.assertIn("Синтетическое заседание",self.view.grid.item(13,0).text())
        self.view.lists["day"].setCurrentRow(0)
        self.app.processEvents()
        self.assertFalse(self.view.case.isEnabled())
        self.assertFalse(self.view.edit.isEnabled())
        self.assertFalse(self.view.done.isEnabled())
        self.assertFalse(self.view.remove.isEnabled())
        self.assertTrue(self.store.calls)
        assert_product_closure(self)

    def test_invalid_snapshot_preserves_last_good(self):
        before = self.view._projection
        self.assertFalse(self.view.set_court_events(({"uid":"synthetic-invalid"},)))
        self.assertIs(self.view._projection,before)
        self.assertEqual(self.view.lists["day"].count(),2)
        self.assertIn("не обновлены",self.view.status.text())


if __name__ == "__main__":
    unittest.main()
