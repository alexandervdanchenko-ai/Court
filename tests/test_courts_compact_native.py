"""Synthetic native regression for responsive CourtsTab controls."""
import os
from unittest.mock import Mock
import pytest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QPushButton

@pytest.mark.skipif(os.name != "nt", reason="Native Windows Qt geometry")
def test_courts_toolbar_and_region_controls_fit_compact_widths():
    from courtmon import theme
    from courtmon.ui_main import CourtsTab
    app = QApplication.instance() or QApplication([])
    previous = theme.current()
    theme.apply(app, "courtmonitor_light")
    db = Mock()
    db.courts.return_value = [dict(id=1, name="Synthetic court", platform="sudrf", level="district", region="Synthetic region", url="https://court.example.invalid", enabled=1)]
    db.conn.execute.return_value = []
    window = None
    try:
        window = CourtsTab(db, last_phonebook="Synthetic status")
        window.region.setCurrentIndex(window.region.count()-1)
        assert window.region.toolTip() == window.region.currentText()
        assert window.region.itemData(window.region.currentIndex(), Qt.ToolTipRole) == window.region.currentText()
        window.sites_state.setText("Synthetic status of the address update; no external request.")
        for width, height in ((490, 392), (832, 648), (1334, 648)):
            window.resize(width, height)
            window.show()
            for _ in range(3): app.processEvents()
            assert window.width() <= width and window.height() <= height
            buttons = [x for x in window.findChildren(QPushButton) if x.isVisibleTo(window)]
            assert len(buttons) == 8
            for button in buttons:
                pos = button.mapTo(window, QPoint())
                assert pos.x() >= 0 and pos.y() >= 0
                assert pos.x() + button.width() <= width and pos.y() + button.height() <= height
                assert button.width() >= button.minimumSizeHint().width()
            assert window.tree.isVisibleTo(window) and window.tree.height() >= 40
            assert window.region.isVisibleTo(window) and window.sites_state.isVisibleTo(window)
            assert window.sites_state.height() >= window.sites_state.heightForWidth(window.sites_state.width())
        db.add_court.assert_not_called()
        db.delete_court.assert_not_called()
    finally:
        if window is not None: window.close()
        theme.apply(app, previous)
