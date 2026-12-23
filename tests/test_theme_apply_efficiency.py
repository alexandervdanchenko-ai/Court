"""Avoid redundant Qt global repolish without losing real theme changes."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def app(monkeypatch):
    from PySide6.QtWidgets import QApplication, QStyle, QStyleFactory
    from courtmon import theme
    app = QApplication.instance() or QApplication([])
    old_style = app.style()
    old_name = old_style.objectName()
    if not old_name:
        bases = [c.objectName() for c in old_style.children() if isinstance(c, QStyle)]
        old_name = bases[0] if len(bases) == 1 else ""
    old_font, old_css = app.font(), app.styleSheet()
    old_current, old_palette = theme._current, theme._P

    def missing_images(*args, **kwargs):
        raise OSError("synthetic: don't write image files")

    # Use real QSS and font/style changes; avoid filesystem writes and font
    # installation effects in this performance regression test.
    monkeypatch.setattr(theme, "_brand_images", missing_images)
    monkeypatch.setattr(theme, "_images", missing_images)
    monkeypatch.setattr(theme, "_load_fonts", lambda _: None)
    yield app
    # Restore app state even when earlier tests have already created Qt.
    app.setStyleSheet("")
    for key in QStyleFactory.keys():
        if key.casefold() == old_name.casefold():
            app.setStyle(key)
            break
    app.setFont(old_font)
    app.setStyleSheet(old_css)
    theme._current, theme._P = old_current, old_palette


def test_fusion_switch_reuses_base_but_applies_new_qss(app, monkeypatch):
    from PySide6.QtWidgets import QLabel, QStyle
    from courtmon import theme

    app.setStyleSheet("")
    app.setStyle("Fusion")
    plain = app.style()
    known_plain = (plain.metaObject().className() == "QFusionStyle" and plain.objectName().casefold() == "fusion")
    label = QLabel("Тест оформления")
    label.show()
    calls = []
    orig_style, orig_font, orig_css = app.setStyle, app.setFont, app.setStyleSheet

    def log_style(value):
        calls.append("style")
        return orig_style(value)

    def log_font(value):
        calls.append("font")
        return orig_font(value)

    def log_css(value):
        calls.append("css")
        return orig_css(value)

    monkeypatch.setattr(app, "setStyle", log_style)
    monkeypatch.setattr(app, "setFont", log_font)
    monkeypatch.setattr(app, "setStyleSheet", log_css)
    try:
        theme.apply(app, "burgundy")
        if known_plain:
            assert "style" not in calls
        assert calls.count("css") == 1
        first = app.styleSheet()
        assert first
        wrapped = app.style()
        bases = [c for c in wrapped.children() if isinstance(c, QStyle)]
        # Unknown Qt wrappers deliberately fall back to the old setStyle.
        # Don't impose a private-wrapper implementation on another Qt build.
        known_wrapper = (wrapped.metaObject().className() == "QStyleSheetStyle"
                         and len(bases) == 1
                         and bases[0].metaObject().className() == "QFusionStyle"
                         and bases[0].objectName().casefold() == "fusion")
        calls.clear()
        theme.apply(app, "navy")
        app.processEvents()
        assert theme.current() == "navy"
        assert app.styleSheet() and app.styleSheet() != first
        assert calls.count("css") == 1
        if known_wrapper:
            assert "style" not in calls
        calls.clear()
        theme.apply(app, "navy")
        assert calls.count("css") == 1   # keep deliberate dynamic QSS reapplication
        if known_wrapper:
            assert "font" not in calls
    finally:
        label.close()
        label.deleteLater()


def test_non_fusion_external_style_is_replaced(app):
    from PySide6.QtWidgets import QStyle, QStyleFactory
    from courtmon import theme

    key = next((k for k in QStyleFactory.keys() if k.casefold() != "fusion"), None)
    if not key:
        pytest.skip("Only Fusion is installed")
    app.setStyleSheet("")
    app.setStyle(key)
    theme.apply(app, "standard")
    assert app.style().objectName().casefold() == key.casefold()
    app.setStyleSheet("QLabel { color: red; }")
    theme.apply(app, "xp")
    style = app.style()
    bases = [c.objectName().casefold() for c in style.children() if isinstance(c, QStyle)]
    assert style.objectName().casefold() == "fusion" or "fusion" in bases
    assert theme.current() == "xp"
    assert app.styleSheet()
