"""Эмблема программы и значки действий.

Значки действий: собственное семейство CourtMonitor (cm_icons.py) во всех оформлениях; если значка в нём
нет, берётся значок Blueprint. Прежние семейства:
Blueprint Icons (Palantir, Apache-2.0), одно семейство на всю программу. У Blueprint два набора,
нарисованных под свою сетку: 16 px (панели, меню, таблицы) и 20 px (крупные размеры); здесь для каждого размера
берётся свой набор. Контуры хранятся в bp_icons.py и перекрашиваются под оформление (у программы нет внешних файлов).
Оформление «Современное» использует линейные значки Phosphor Icons (MIT, ph_icons.py) — по своему референсу (Attio);
в каждом оформлении действует одно семейство значков.

Эмблема: монограмма «М», у которой средняя часть образована галочкой. Буква означает мониторинг,
галочка означает проверенное дело. Плитка залита единственным акцентным цветом программы."""
from .bp_icons import ICONS
from .cm_icons import ICONS as CM, svg as cm_svg

ACCENT = "#2D72D2"      # Blueprint Blue3: основной цвет (intent primary)
INK = "#16181D"
ICON = "#5F6B7C"        # Blueprint Gray1: цвет значков ($pt-icon-color)
DANGER = "#CD4246"
WARNING = "#C87619"

NAMES = tuple(dict.fromkeys(list(CM) + list(ICONS)))


def icon_svg(name, color=ICON, grid=16):
    """SVG значка Blueprint: grid=16 — набор 16 px, grid=20 — набор 20 px."""
    paths = ICONS[name][1 if grid == 16 else 2]
    body = "".join(f'<path fill-rule="evenodd" d="{d}"/>' for d in paths)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {grid} {grid}" fill="{color}">{body}</svg>'


def logo_svg(badge=None, tile=ACCENT, mark="#FFFFFF"):
    """Эмблема: скруглённая плитка и монограмма «М» с галочкой. badge — число непросмотренных изменений."""
    s = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">',
         f'<rect x="3" y="3" width="58" height="58" rx="14" fill="{tile}"/>',
         # левая стойка и галочка (короткое плечо вниз, длинное вверх и за пределы правой стойки)
         f'<path d="M17 46V19l12.5 16.5L47.5 13" fill="none" stroke="{mark}" stroke-width="6.2" '
         'stroke-linecap="round" stroke-linejoin="round"/>',
         # правая стойка
         f'<path d="M45.5 28.5V46" fill="none" stroke="{mark}" stroke-width="6.2" stroke-linecap="round"/>']
    if badge:
        txt = "99+" if badge > 99 else str(badge)
        fs = 17 if len(txt) == 1 else 13.5 if len(txt) == 2 else 10.5
        s += [f'<circle cx="47" cy="17" r="15" fill="{DANGER}" stroke="#FFFFFF" stroke-width="3"/>',
              f'<text x="47" y="{17 + fs * 0.36:.1f}" font-family="Segoe UI, Arial, sans-serif" font-weight="700" '
              f'font-size="{fs}" text-anchor="middle" fill="#FFFFFF">{txt}</text>']
    s.append("</svg>")
    return "".join(s)


# ---------------------------------------------------------------- отрисовка в Qt
_cache = {}


def _pixmap(svg, size):
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied); img.fill(Qt.transparent)
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
    r.render(p, QRectF(0, 0, size, size)); p.end()
    return QPixmap.fromImage(img)


def _icon_from(svg, sizes=(16, 20, 24, 32, 40)):
    from PySide6.QtGui import QIcon
    ic = QIcon()
    for sz in sizes:
        ic.addPixmap(_pixmap(svg, sz))
    return ic


def icon(name, color=None, *_ignored):
    """Значок действия (QIcon) в цвете текущего оформления. Неизвестное имя — пустой значок, а не ошибка."""
    if not color:
        from . import theme
        color = theme.color("icon", ICON)
    from . import theme
    icon_set = theme.icon_set()
    key = ("i", name, color, icon_set)
    if key not in _cache:
        from PySide6.QtGui import QIcon
        if icon_set == "cm" and name in CM:
            _cache[key] = _icon_from(cm_svg(name, color), sizes=(16, 20, 24, 32, 40))
        elif icon_set == "phosphor":
            from .ph_icons import ICONS as PH
            if name in PH:
                svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="{color}">{PH[name][1]}</svg>'
                _cache[key] = _icon_from(svg, sizes=(16, 20, 24, 32, 40))
            else:
                _cache[key] = QIcon()
        elif name in ICONS:
            ic = QIcon()
            for sz in (16, 20, 24, 32, 40):
                ic.addPixmap(_pixmap(icon_svg(name, color, 16 if sz < 20 else 20), sz))
            _cache[key] = ic
        else:
            _cache[key] = QIcon()
    return _cache[key]


def app_icon(badge=None):
    key = ("logo", badge)
    if key not in _cache:
        _cache[key] = _icon_from(logo_svg(badge=badge), sizes=(16, 20, 24, 32, 48, 64, 128, 256))
    return _cache[key]


def logo_pixmap(size=32):
    """Эмблема в цветах текущего оформления (плитка — акцент, знак — цвет текста на акценте)."""
    from . import theme
    return _pixmap(logo_svg(tile=theme.color("accent", ACCENT), mark=theme.color("onAccent", "#FFFFFF")), size)


def save_png(svg, path, size):
    _pixmap(svg, size).save(str(path))
