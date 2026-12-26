"""Synthetic native regression for full-width compact party list/editor navigation."""
import os
from unittest.mock import Mock, patch
import pytest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

@pytest.mark.skipif(os.name != "nt", reason="Native Windows Qt geometry")
def test_parties_compact_navigation_preserves_selection_and_accessible_controls():
    from courtmon import theme
    from courtmon.ui_case_parties import PartiesWindow, P, AP
    app = QApplication.instance() or QApplication([])
    previous = theme.current()
    theme.apply(app, "courtmonitor_light")
    db = Mock()
    db.case.return_value = {"number":"SYNTH-01", "uid":"", "court_name":"Synthetic court", "parties":"", "category":""}
    data = []
    for i in range(1,3):
        row = dict.fromkeys(P.COLUMNS, "")
        row.update(id=i, case_id=1, role=P.ROLES[i-1], kind="person", is_client=0, last_name="Synthetic local participant" ,first_name="Name", source="synthetic", inn="invalid")
        data.append(row)
    window = None
    try:
        with patch.object(P,"items",return_value=data), patch.object(P,"get",side_effect=lambda _,pid:next(x for x in data if x["id"]==pid)), patch.object(P,"site_rows",return_value=[(P.ROLES[0],"Synthetic published participant","")]), patch.object(AP,"snapshot_note",return_value="Synthetic status"), patch.object(P,"save",side_effect=AssertionError("unexpected save")):
            window=PartiesWindow(db,1)
            window.resize(627,450);window.show()
            for _ in range(3):app.processEvents()
            assert window._compact_mode and window._compact_tabs.isVisibleTo(window) and not window._parts_split.isVisibleTo(window)
            assert window.list.isVisibleTo(window) and window.search.width() >= 120
            window.list.setCurrentRow(1)
            selected=window.current
            bar=window._compact_tabs.tabBar();bar.setFocus();QTest.keyClick(bar,Qt.Key_Right)
            for _ in range(3):app.processEvents()
            assert window._compact_tabs.currentIndex()==1 and window.current==selected
            assert window._form_scroll.viewport().height()>=80 and window._validation_scroll.viewport().height()>=40
            assert window._form_scroll.horizontalScrollBar().maximum()==0 and window._validation_scroll.horizontalScrollBar().maximum()==0
            for key in ("passport_issued", "driver_license", "vehicle_cert"):
                label = window.form.labelForField(window.edits[key])
                assert label.toolTip()==P.FIELD_LABEL[key] and window.edits[key].accessibleName()==P.FIELD_LABEL[key]
                assert label.height() + 2 >= label.heightForWidth(label.width())
            for button in window.findChildren(QPushButton):
                if button.isVisibleTo(window):
                    p=button.mapTo(window,QPoint())
                    assert p.y()+button.height()<=window.height()+1
            window.resize(1200,680);
            for _ in range(3):app.processEvents()
            assert not window._compact_mode and window._parts_split.isVisibleTo(window) and window.current==selected
            assert window.list.isVisibleTo(window) and window._form_scroll.isVisibleTo(window) and window._validation_scroll.isVisibleTo(window)
            assert window._parts_split.count()==2 and window._form_scroll.horizontalScrollBar().maximum()==0
            window.resize(627,450)
            for _ in range(3):app.processEvents()
            assert window._compact_mode and window._compact_tabs.currentIndex()==1 and window.current==selected
            QTest.mouseClick(bar,Qt.LeftButton,pos=bar.tabRect(0).center())
            for _ in range(3):app.processEvents()
            assert window._compact_tabs.currentIndex()==0 and window.list.isVisibleTo(window)
            window._participants_tabs.setCurrentWidget(window.site)
            assert window.site.model.rowCount()==1
    finally:
        if window is not None:window.close()
        theme.apply(app,previous)
