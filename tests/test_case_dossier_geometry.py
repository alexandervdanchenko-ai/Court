"""Isolate the dossier/edit pages from the independently sized money/writs pages.

Run each resolution matrix in a separate process with QT_SCALE_FACTOR=1,
1.25, 1.5 or 2 and QT_QPA_PLATFORM=offscreen. All cases/database are synthetic.
"""
import json
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase, QRawFont, QTextDocument, QTextLayout
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPushButton, QScrollArea
from courtmon import chains, db as DB, dossier, maintenance, theme
from courtmon.ui_case_dialog import CaseDialog

ROOT = Path(__file__).resolve().parents[1]


def links(doc):
    values = []
    block = doc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            fmt = it.fragment().charFormat()
            if fmt.isAnchor():
                values.append(fmt.anchorHref())
            it += 1
        block = block.next()
    return values


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setattr(maintenance, "register_db_open", lambda *_: None)
    monkeypatch.setattr(maintenance, "finish_db_open", lambda *_: None)
    monkeypatch.setattr(DB, "seed", lambda: [])
    db = DB.Database(":memory:")
    name = "Арбитражный суд очень длинного наименования региона Российской Федерации " * 3
    court = db.ensure_arb_court(name)
    ids = []
    for i, stage in enumerate(("Первая инстанция", "Апелляция", "Кассация"), 1):
        ids.append(db.save_case(dict(category="Арбитражное дело",
                                    number=f"А00-12345/2026 ({i})", court_id=court["id"],
                                    instance=stage, parties="Истец: Фиктивная организация " * 5,
                                    client="Фиктивный доверитель " * 5, monitored=0,
                                    url="https://example.invalid/" + "abcde" * 150,
                                    notes="Фиктивное примечание " * 9,
                                    result="Синтетическое длинное решение " * 12)))
    chains.link(db, ids)
    for cid in ids:
        db.update_case_fields(cid, site_snapshot=json.dumps(
            {"info": {"Длинная строка": "Текст без внешних данных " * 12,
                      "URL": "https://example.invalid/" + "x" * 400},
             "parties": [["истец", "Фиктивная организация " * 8]]}, ensure_ascii=False))
    try:
        yield db, ids[0]
    finally:
        db.conn.close()


@pytest.mark.parametrize("physical", [(1024, 768), (1366, 768), (1920, 1080)])
def test_dossier_edit_wraps_and_preserves_links(model, monkeypatch, physical):
    app = QApplication.instance() or QApplication([])
    old_font, old_qss = app.font(), app.styleSheet()
    db, cid = model
    sample = "Арбитражное дело № Ёж"
    for style in ("Regular", "Medium", "SemiBold"):
        path = ROOT / "assets" / "fonts" / f"Inter-{style}.ttf"
        raw = QRawFont(str(path), 14)
        assert raw.isValid() and all(raw.glyphIndexesForString(sample))
        assert QFontDatabase.addApplicationFont(str(path)) >= 0
    f = QFont("Inter")
    f.setPixelSize(14)
    app.setFont(f)
    # Use actual modern styles and font; generated icon files are not needed
    # for geometry, and deliberately not written in this synthetic test.
    monkeypatch.setattr(theme, "_current", "modern")
    monkeypatch.setattr(theme, "_P", theme._palette(theme.THEMES["modern"]["pal"], False))
    app.setStyleSheet(re.sub(r"url\(@[A-Z]+@\)", "none", theme.build_qss("modern")))
    layout = QTextLayout(sample, app.font())
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(600)
    layout.endLayout()
    assert layout.glyphRuns() and all(g.rawFont().familyName() == "Inter" for g in layout.glyphRuns())
    d = None
    try:
        data = dossier.collect(db, cid)
        assert len(data["procs"]) == 3
        reference = QTextDocument()
        reference.setHtml(dossier.to_html(data))
        d = CaseDialog(db, db.case(cid))
        assert links(reference) == links(d.browser.document())
        assert reference.toPlainText() == d.browser.document().toPlainText()
        # Independently audited money/writs pages can set a different minimum.
        while d.tabs.count() > 2:
            d.tabs.removeTab(d.tabs.count() - 1)
        scale = float(os.environ.get("QT_SCALE_FACTOR", 1))
        w, h = int(physical[0] / scale) - 24, int(physical[1] / scale) - 56
        d.show()
        app.processEvents()
        d.resize(w, h)
        for tab in range(2):
            d.tabs.setCurrentIndex(tab)
            app.processEvents()
            QTest.qWait(20)
            app.processEvents()
            assert d.width() == w and d.height() == h
            for button in d.findChild(QDialogButtonBox).buttons():
                assert d.rect().contains(button.mapTo(d, button.rect().topLeft()))
                assert d.rect().contains(button.mapTo(d, button.rect().bottomRight()))
            if tab == 0:
                assert d.browser.horizontalScrollBar().maximum() == 0
            else:
                scroll = d.findChild(QScrollArea, "caseContentScroll")
                assert scroll.horizontalScrollBar().maximum() == 0
                for button in scroll.widget().findChildren(QPushButton):
                    if button.isVisibleTo(d):
                        scroll.ensureWidgetVisible(button, 0, 0)
                        app.processEvents()
                        assert scroll.viewport().rect().contains(button.mapTo(scroll.viewport(), button.rect().topLeft()))
                        assert scroll.viewport().rect().contains(button.mapTo(scroll.viewport(), button.rect().bottomRight()))
    finally:
        if d is not None:
            d.close()
            app.processEvents()
        app.setStyleSheet(old_qss)
        app.setFont(old_font)
