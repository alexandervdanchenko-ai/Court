"""Synthetic compact case tabs and complete HH:mm text at high DPI."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
from datetime import date
from pathlib import Path
from PySide6.QtCore import QTime
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionFrame
from courtmon import theme
from courtmon.ui_case_dialog import CaseDialog
from courtmon.ui_internal_calendar import PersonalEventDialog
from test_case_dossier_geometry import model

ROOT = Path(__file__).resolve().parents[1]

def _style(app):
    font_dir=Path(os.environ.get("COURTMON_TEST_FONT_DIR",str(ROOT / "assets/fonts")))
    for name in ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf"):
        assert QFontDatabase.addApplicationFont(str(font_dir / name)) >= 0
    f=QFont("Inter"); f.setPixelSize(14)
    app.setFont(f)
    app.setStyleSheet(re.sub(r"url\(@[A-Z]+@\)", "none", theme.build_qss("courtmonitor_light")))

def _logical():
    scale=float(os.environ.get("QT_SCALE_FACTOR","1"))
    return int(1024/scale)-24,int(768/scale)-56

def _visible_edit_width(clock):
    line=clock.lineEdit()
    option=QStyleOptionFrame()
    option.initFrom(line)
    option.lineWidth=line.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth,option,line)
    content=line.style().subElementRect(QStyle.SubElement.SE_LineEditContents,option,line)
    margins=line.textMargins()
    return content.width()-margins.left()-margins.right()-4

def test_personal_event_clock_text_not_covered_by_arrows():
    app=QApplication.instance() or QApplication([])
    old_font,old_qss=app.font(),app.styleSheet()
    _style(app)
    d=PersonalEventDialog(None,date(2026,12,23),"Europe/Moscow",hour=9)
    try:
        d.resize(*_logical());d.show();app.processEvents()
        for clock in (d.start_time,d.end_time):
            clock.setTime(QTime(23,59));app.processEvents()
            assert clock.text()=="23:59"
            assert _visible_edit_width(clock)>=clock.lineEdit().fontMetrics().horizontalAdvance(clock.text()), (
                clock.width(),_visible_edit_width(clock),clock.lineEdit().fontMetrics().horizontalAdvance(clock.text()))
    finally:
        d.close();app.processEvents();app.setFont(old_font);app.setStyleSheet(old_qss)

def test_all_case_tabs_visible_and_full_titles_remain_in_hints(model):
    app=QApplication.instance() or QApplication([])
    old_font,old_qss=app.font(),app.styleSheet()
    _style(app)
    db,cid=model
    d=CaseDialog(db,db.case(cid))
    try:
        d.resize(*_logical());d.show();app.processEvents()
        assert d.tabs.count()==4
        bar=d.tabs.tabBar()
        for selected in range(4):
            d.tabs.setCurrentIndex(selected);app.processEvents()
            for i in range(4):
                rect=bar.tabRect(i)
                assert bar.rect().contains(rect),(selected,i,bar.rect(),rect)
        assert [d.tabs.tabText(i) for i in range(4)]==["Производства (3)","Карточка","Суммы","Исп. листы"]
        for i,full in enumerate(("Все производства (3)","Карточка (редактирование)","Суммы","Исполнительные листы")):
            assert d.tabs.tabToolTip(i).startswith(full+" (")
    finally:
        d.close();app.processEvents();app.setFont(old_font);app.setStyleSheet(old_qss)
