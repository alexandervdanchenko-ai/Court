"""Synthetic native Qt regressions for registry summary and compact calendar."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from PySide6.QtWidgets import QApplication, QToolButton
import test_responsive_filters_qt as registry_fixture
import test_ui_internal_calendar as calendar_fixture


class CompactMainGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        registry_fixture.ResponsiveRegistryTests.app = cls.app
        calendar_fixture.CalendarViewTests.app = cls.app

    def pump(self):
        for _ in range(10):
            self.app.processEvents()

    def test_summary_is_opt_in_and_reclaims_registry_space(self):
        from courtmon.ui_main import CasesTab
        fixture = registry_fixture.ResponsiveRegistryTests(
            "test_real_mainwindow_at_1200_and_narrow_filter_rows")
        fixture.setUp()
        try:
            widget = fixture.reg
            fixture.win.resize(910, 512)
            self.pump()
            action = widget.money_summary_action
            self.assertTrue(widget.money_bar.isHidden())
            self.assertFalse(action.isChecked())
            self.assertIn(action, widget.more_actions.menu().actions())
            hidden_height = widget.table.height()
            action.trigger()
            self.pump()
            self.assertTrue(widget.money_bar.isVisible())
            self.assertEqual(fixture.db.get_setting("registry_money_summary_visible"), "1")
            self.assertLess(widget.table.height(), hidden_height)
            reopened = CasesTab(fixture.db, fixture.win.svc)
            self.assertTrue(reopened.money_summary_action.isChecked())
            self.assertFalse(reopened.money_bar.isHidden())
            reopened.deleteLater()
            action.trigger()
            self.pump()
            self.assertTrue(widget.money_bar.isHidden())
            self.assertEqual(widget.table.height(), hidden_height)
            reopened = CasesTab(fixture.db, fixture.win.svc)
            self.assertFalse(reopened.money_summary_action.isChecked())
            self.assertTrue(reopened.money_bar.isHidden())
            reopened.deleteLater()
            self.assertEqual(fixture.db.get_setting("registry_money_summary_visible"), "0")
            for button in widget.tb.findChildren(QToolButton):
                if button.isVisible() and button.text():
                    self.assertGreaterEqual(button.height(), button.fontMetrics().height())
                    self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
            self.assertGreaterEqual(widget.sort_f.width(),
                                    widget.sort_f.fontMetrics().horizontalAdvance(widget.sort_f.currentText()))
        finally:
            fixture.tearDown()
            fixture.doCleanups()

    def test_small_logical_calendar_keeps_controls_reachable(self):
        fixture = calendar_fixture.CalendarViewTests(
            "test_month_week_day_navigation_and_hour_overlap")
        fixture.setUp()
        try:
            view = fixture.view
            for mode in ("month", "week", "day"):
                view.mode.setCurrentIndex(view.mode.findData(mode))
                view.resize(640, 360)
                self.pump()
                self.assertEqual((view.width(), view.height()), (640, 360))
                for control in (view.prev, view.next, view.now, view.new, view.edit,
                                view.done, view.remove, view.case, view.details):
                    self.assertTrue(control.isVisible())
                    self.assertTrue(control.parentWidget().rect().contains(control.geometry()))
        finally:
            fixture.tearDown()


if __name__ == "__main__":
    unittest.main()
