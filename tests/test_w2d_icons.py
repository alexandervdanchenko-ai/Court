"""OPT-W2D-01 (Н10): кеш значков ограничен, вид значков не изменился.

Эталон - прежняя отрисовка (icons.py до OPT-W2D-01), перенесённая сюда дословно: значки нового кода сравниваются
с ней попиксельно на размерах, которые запрашивают виджеты, и при плотности экрана 1, 1,25, 1,5 и 2."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SIZES = (16, 18, 20, 24, 32, 40)
DPRS = (1.0, 1.25, 1.5, 2.0)
COLORS = ("#5F6B7C", "#FFFFFF", "#C9A45C")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _old_pixmap(svg, size):
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied); img.fill(Qt.transparent)
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
    r.render(p, QRectF(0, 0, size, size)); p.end()
    return QPixmap.fromImage(img)


def _old_icon(name, color, icon_set):
    """Прежняя icons.icon без кеша."""
    from PySide6.QtGui import QIcon
    from courtmon.cm_icons import ICONS as CM, svg as cm_svg
    from courtmon.bp_icons import ICONS
    from courtmon.icons import icon_svg

    def icon_from(svg):
        ic = QIcon()
        for sz in (16, 20, 24, 32, 40):
            ic.addPixmap(_old_pixmap(svg, sz))
        return ic
    if icon_set == "cm" and name in CM:
        return icon_from(cm_svg(name, color))
    if icon_set == "phosphor":
        from courtmon.ph_icons import ICONS as PH
        if name in PH:
            return icon_from(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="{color}">{PH[name][1]}</svg>')
        return QIcon()
    if name in ICONS:
        ic = QIcon()
        for sz in (16, 20, 24, 32, 40):
            ic.addPixmap(_old_pixmap(icon_svg(name, color, 16 if sz < 20 else 20), sz))
        return ic
    return QIcon()


def _old_app_icon(badge):
    from PySide6.QtGui import QIcon
    from courtmon.icons import logo_svg
    ic = QIcon()
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(_old_pixmap(logo_svg(badge=badge, small=sz <= 32), sz))
    return ic


def _same(a, b, sizes=SIZES):
    """Попиксельное сравнение двух QIcon на всех размерах и плотностях; возвращает список расхождений."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImage
    bad = []
    if a.isNull() or b.isNull():
        return [] if a.isNull() == b.isNull() else ["пустой значок"]
    for s in sizes:
        for dpr in DPRS:
            ia = a.pixmap(QSize(s, s), dpr).toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            ib = b.pixmap(QSize(s, s), dpr).toImage().convertToFormat(QImage.Format_ARGB32_Premultiplied)
            if ia.size() != ib.size() or ia.devicePixelRatio() != ib.devicePixelRatio() or ia != ib:
                bad.append((s, dpr))
    return bad


def _set_icons(monkeypatch, icon_set):
    from courtmon import theme
    monkeypatch.setattr(theme, "icon_set", lambda: icon_set)


@pytest.mark.parametrize("icon_set", ["cm", "blueprint", "phosphor"])
def test_icons_pixel_identical_to_previous_rendering(app, monkeypatch, icon_set):
    from courtmon import icons
    _set_icons(monkeypatch, icon_set)
    monkeypatch.setattr(icons, "_cache", type(icons._cache)())
    diff = {}
    for name in icons.NAMES + ("нет такого",):
        for color in COLORS:
            bad = _same(icons.icon(name, color), _old_icon(name, color, icon_set))
            if bad:
                diff[(name, color)] = bad
    assert not diff, diff


def test_app_icon_pixel_identical(app, monkeypatch):
    from courtmon import icons
    monkeypatch.setattr(icons, "_cache", type(icons._cache)())
    for badge in (None, 3):
        assert not _same(icons.app_icon(badge), _old_app_icon(badge), sizes=SIZES + (48, 64, 128, 256))


def test_cache_bounded_lru_and_eviction_keeps_look(app, monkeypatch):
    from courtmon import icons
    _set_icons(monkeypatch, "cm")
    monkeypatch.setattr(icons, "_cache", type(icons._cache)())
    monkeypatch.setattr(icons, "CACHE_MAX", 8)
    held = icons.icon("refresh", "#112233")            # значок у «виджета»
    snapshot = _old_icon("refresh", "#112233", "cm")
    assert icons.icon("refresh", "#112233") is held   # повторный запрос - тот же объект
    hot = icons.icon("open", "#5F6B7C")
    for i in range(40):                                  # 40 новых цветов: кеш не растёт сверх предела
        icons.icon("open", f"#0000{i:02X}")
        assert icons.icon("open", "#5F6B7C") is hot      # часто запрашиваемый значок не вытесняется
        assert len(icons._cache) <= 8
    assert ("i", "refresh", "#112233", "cm") not in icons._cache   # давний значок вытеснен
    assert not _same(held, snapshot)                     # но у держателя он прежний
    again = icons.icon("refresh", "#112233")             # и при новом запросе рисуется так же
    assert again is not held and not _same(again, snapshot)


def test_default_cache_limit_covers_normal_window():
    """Предел выше рабочего набора окна (около 35 записей по замеру), чтобы не перерисовывать значки по кругу."""
    from courtmon import icons
    assert icons.CACHE_MAX >= 4 * 35


def test_commercial_icon_uses_exact_ico_and_preserves_unread_badge(app, monkeypatch):
    from PySide6.QtGui import QIcon
    from courtmon import icons, product_scope
    monkeypatch.setattr(icons, "_cache", type(icons._cache)())
    monkeypatch.setattr(product_scope, "commercial", lambda: True)
    source = icons._commercial_icon_path()
    assert source.name == "app_commercial.ico" and source.is_file()
    expected = QIcon(str(source))
    actual = icons.app_icon()
    assert not expected.isNull() and not actual.isNull()
    assert not _same(actual, expected, sizes=(16, 24, 32, 48, 64, 128, 256))
    assert not icons.logo_pixmap(64).isNull()
    assert _same(icons.app_icon(3), expected, sizes=(32, 64, 256))
    assert icons.app_icon() is actual
    # Personal remains the previous SVG even when the commercial asset is cached.
    monkeypatch.setattr(product_scope, "commercial", lambda: False)
    assert not _same(icons.app_icon(), _old_app_icon(None), sizes=(16, 32, 256))
    assert _same(icons.app_icon(), expected, sizes=(32, 64))


def test_commercial_icon_missing_asset_never_falls_back_to_personal(app, monkeypatch, tmp_path):
    from courtmon import icons, product_scope
    monkeypatch.setattr(icons, "_cache", type(icons._cache)())
    monkeypatch.setattr(product_scope, "commercial", lambda: True)
    monkeypatch.setattr(icons, "_commercial_icon_path", lambda: tmp_path / "asset-does-not-exist.ico")
    with pytest.raises(RuntimeError, match="app_commercial.ico"):
        icons.app_icon()
    monkeypatch.setattr(product_scope, "commercial", lambda: False)
    assert not icons.app_icon().isNull()
