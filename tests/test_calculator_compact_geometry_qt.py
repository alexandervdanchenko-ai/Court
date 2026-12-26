"""Offline regression for compact monetary calculators at small desktop sizes."""
from datetime import date

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QStyle, QStyleOptionFrame

from courtmon import theme
from courtmon.ui_money import CalculatorsWindow


def test_calculators_fit_and_keep_full_dates():
    class MemorySettings:
        def __init__(self):
            self.values = {}

        def get_setting(self, key, default=""):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value

    app = QApplication.instance() or QApplication([])
    theme.apply(app, "courtmonitor_light")
    d = CalculatorsWindow(MemorySettings())
    try:
        # 1024x768 at 150%, allowing desktop chrome margins.
        target = (658, 456)

        def settle():
            d.resize(*target)
            d.show()
            for _ in range(8):
                app.processEvents()
            assert (d.width(), d.height()) == target
            for box in d.findChildren(QDialogButtonBox):
                for button in box.buttons():
                    assert d.rect().contains(QRect(button.mapTo(d, button.rect().topLeft()), button.size()))

        def readable(field):
            option = QStyleOptionFrame()
            option.initFrom(field)
            option.lineWidth = field.style().pixelMetric(QStyle.PM_DefaultFrameWidth, option, field)
            area = field.style().subElementRect(QStyle.SE_LineEditContents, option, field)
            margins = field.textMargins()
            assert area.width() - margins.left() - margins.right() >= field.fontMetrics().horizontalAdvance(field.text())

        b = d.calc236
        b.sum.setText("100000")
        b.d1.setText("01.01.2026"); b.d2.setText("01.03.2026")
        b.due.setText("01.01.2026"); b.to.setText("01.04.2026")
        for index, code in enumerate(("once", "monthly", "half")):
            b.mode.setCurrentIndex(index)
            settle()
            assert b.mode.currentData() == code and b.rows
            assert b.due.isVisible() == (code == "once")
            assert b.pay.isVisible() == (code != "once")
            assert b.adv.isVisible() == (code == "half")
            for field in (b.d1, b.d2, b.due, b.to):
                if field.isVisible():
                    readable(field)
            assert b.table.viewport().height() >= b.table.rowHeight(0)
        d.tabs.setCurrentIndex(1)
        w = d.workdays
        w.a.setText("01.01.2026"); w.b.setText("31.03.2026")
        settle()
        readable(w.a); readable(w.b)
        assert "55" in w.res.text() and w.res.wordWrap()
    finally:
        d.close()
        app.processEvents()
