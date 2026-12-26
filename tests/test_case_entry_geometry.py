"""Synthetic native window-geometry regression for case entry and bulk add.

Run in separate processes with QT_SCALE_FACTOR=1, 1.25, 1.5, 2 and
QT_QPA_PLATFORM=offscreen. Resolution is simulated by logical resize;
no real court calls or case database.
"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPushButton, QScrollArea
from courtmon.ui_case_dialog import CaseDialog
from courtmon.ui_batch import BatchDialog


class FakeDB:
    def get_setting(self, key, default=None):
        return default

    def courts(self):
        return [dict(id=1, name="Арбитражный суд очень длинного наименования региона Российской Федерации " * 3,
                     platform="kad", level="arbitrazh", region="Тест", url="https://example.invalid", enabled=True)]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("physical", [(1024, 768), (1280, 720), (1366, 768), (1920, 1080)])
@pytest.mark.parametrize("kind", ["case", "batch"])
def test_case_entry_and_bulk_geometry(app, physical, kind):
    scale = float(os.environ.get("QT_SCALE_FACTOR", 1))
    w, h = int(physical[0] / scale) - 24, int(physical[1] / scale) - 56
    dlg = CaseDialog(FakeDB()) if kind == "case" else BatchDialog()
    try:
        if kind == "case":
            dlg.court.setCurrentIndex(1)
            assert dlg.court.currentText() == FakeDB().courts()[0]["name"]
            assert dlg.court.toolTip() == dlg.court.currentText()
            footer = dlg.findChild(QDialogButtonBox).buttons()
        else:
            footer = [dlg.go, dlg.stop_btn, dlg.close_btn]
        dlg.resize(w, h)
        dlg.show()
        app.processEvents()
        assert dlg.width() == w and dlg.height() == h
        scroll = dlg.findChild(QScrollArea, "caseContentScroll" if kind == "case" else "batchContentScroll")
        assert scroll.horizontalScrollBar().maximum() == 0
        for button in footer:
            assert dlg.rect().contains(button.mapTo(dlg, button.rect().topLeft()))
            assert dlg.rect().contains(button.mapTo(dlg, button.rect().bottomRight()))
        for button in scroll.widget().findChildren(QPushButton):
            if button.isVisibleTo(dlg):
                scroll.ensureWidgetVisible(button, 0, 0)
                app.processEvents()
                rect = scroll.viewport().rect()
                assert rect.contains(button.mapTo(scroll.viewport(), button.rect().topLeft()))
                assert rect.contains(button.mapTo(scroll.viewport(), button.rect().bottomRight()))
    finally:
        dlg.close()
        app.processEvents()
