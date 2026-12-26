"""Offline visual geometry regressions for calendar month and batch footer."""
from unittest.mock import Mock, patch

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QScrollArea

from courtmon import theme
from courtmon.ui_batch import BatchDialog
from courtmon.ui_calendar_widget import DesktopCalendarWidget, GEOMETRY_KEY
from test_calendar_widget_collapse_qt import Controller, Settings, DAY


def _pump(app):
    for _ in range(8):
        app.processEvents()


def test_calendar_month_is_readable_at_compact_size():
    app = QApplication.instance() or QApplication([])
    theme.apply(app, "courtmonitor_light")
    db, controller = Settings(), Controller()
    screen = QRect(0, 0, 682, 480)
    db.set_setting(GEOMETRY_KEY, "[10,40,310,340]")
    with patch("courtmon.ui_calendar_widget._screen_areas", return_value=[screen]):
        widget = DesktopCalendarWidget(controller, db, Mock(), today=DAY)
        try:
            widget.show()
            _pump(app)
            assert screen.contains(widget.geometry())
            grid = widget.grid
            assert grid.horizontalScrollBar().maximum() == 0
            assert grid.verticalScrollBar().maximum() == 0
            assert sum(grid.rowHeight(i) for i in range(6)) <= grid.viewport().height()
            assert all(grid.rowHeight(i) >= grid.fontMetrics().height() for i in range(6))
            assert sum(grid.columnWidth(i) for i in range(7)) <= grid.viewport().width()
            widget.set_collapsed(True)
            _pump(app)
            assert not grid.isVisible()
            widget.set_collapsed(False)
            _pump(app)
            assert grid.verticalScrollBar().maximum() == grid.horizontalScrollBar().maximum() == 0
        finally:
            widget.shutdown()
            controller.conn.close()
            _pump(app)


def test_batch_progress_and_summary_visible_without_scrolling():
    app = QApplication.instance() or QApplication([])
    theme.apply(app, "courtmonitor_light")
    d = BatchDialog()
    try:
        d.resize(658, 456)
        d.show()
        d.text.setPlainText("https://example.invalid/a\nhttps://example.invalid/b")
        with patch.object(d.worker, "start", return_value=None) as start:
            d.run()
            assert start.call_count == 1
            d._progress(1, 2, "https://example.invalid/" + "x" * 100)
            _pump(app)
            scroll = d.findChild(QScrollArea, "batchContentScroll")
            assert scroll is not None
            for control in (d.bar, d.state, d.stop_btn):
                assert control.isVisible()
                assert not scroll.isAncestorOf(control)
                rect = QRect(control.mapTo(d, control.rect().topLeft()), control.size())
                assert d.rect().contains(rect)
            assert d.stop_btn.isEnabled() and not d.close_btn.isEnabled()
            d._done([("https://example.invalid/a", "fixture", "Synthetic", "1", None)])
            _pump(app)
            assert d.state.isVisible() and not scroll.isAncestorOf(d.state)
            assert d.close_btn.isEnabled() and not d.stop_btn.isEnabled()
            assert d.table.rowCount() == 1 and scroll.isAncestorOf(d.table)
    finally:
        d.close()
        _pump(app)
