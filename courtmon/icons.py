"""Эмблема программы и значки действий.

Значки действий: собственное семейство CourtMonitor (cm_icons.py) во всех оформлениях; если значка в нём
нет, берётся значок Blueprint. Прежние семейства:
Blueprint Icons (Palantir, Apache-2.0), одно семейство на всю программу. У Blueprint два набора,
нарисованных под свою сетку: 16 px (панели, меню, таблицы) и 20 px (крупные размеры); здесь для каждого размера
берётся свой набор. Контуры хранятся в bp_icons.py и перекрашиваются под оформление (у программы нет внешних файлов).
Оформление «Современное» использует линейные значки Phosphor Icons (MIT, ph_icons.py) — по своему референсу (Attio);
в каждом оформлении действует одно семейство значков.

Эмблема: «Da» на графитовой плитке с бордовой полосой (с версии 0.66.0; до неё - монограмма «М» с галочкой)."""
from collections import OrderedDict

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


# Эмблема «Da» (вариант 4-C, палитра 4, утверждена 05.11.2026): графитовая плитка, буквы Alice Blue,
# бордовая полоса внизу. Буквы - контуры Inter ExtraBold (SIL OFL), как в значке языка Дан.
LOGO_TILE, LOGO_MARK, LOGO_BAND = "#39404B", "#ECF4F7", "#910029"
_LOGO_D = "M664 0C1117 0 1397 280 1397 745C1397 1210 1117 1490 664 1490H116V0ZM469 302V1188H644C905 1188 1044 1068 1044 745C1044 422 905 302 649 302Z"
_LOGO_A = "M428 -20C583 -20 691 42 752 157H761V0H1089V759C1089 999 870 1132 592 1132C312 1132 136 1001 92 810L408 769C427 839 492 884 589 884C684 884 741 840 741 763V759C741 690 665 676 476 660C250 641 60 558 60 310C60 89 213 -20 428 -20ZM534 211C450 211 390 251 390 326C390 400 448 444 551 459C616 469 704 484 744 505V398C744 288 651 211 534 211Z"


def _mix(a, b, t):
    a, b = a.lstrip("#"), b.lstrip("#")
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) + (int(b[i:i + 2], 16) - int(a[i:i + 2], 16)) * t):02X}" for i in (0, 2, 4))


def logo_svg(badge=None, tile=LOGO_TILE, mark=LOGO_MARK, band=LOGO_BAND, small=False, square=False):
    """Эмблема «Da». small - упрощённый рисунок для 32 px и меньше (буквы крупнее, без блика);
    square - на весь квадрат без скругления (значок iPhone и аватар бота: углы скругляет система);
    badge - число непросмотренных изменений."""
    k = 0.07517 if small else 0.06711
    xd, xa = (28.21, 137.22) if small else (38.90, 136.23)
    base = 172 if small else 160
    top, bot = _mix(tile, "#FFFFFF", .10), _mix(tile, "#000000", .12)
    if square:
        plate = '<rect x="0" y="0" width="256" height="256" fill="url(#bg)"/>'
        stripe = f'<rect x="0" y="192" width="256" height="64" fill="{band}"/>'
        edge = ""
    else:
        plate = '<rect x="8" y="8" width="240" height="240" rx="56" fill="url(#bg)"/>'
        stripe = f'<path d="M8 192 H248 a56 56 0 0 1 -56 56 H64 a56 56 0 0 1 -56 -56 Z" fill="{band}"/>'
        edge = (f'<rect x="9" y="9" width="238" height="238" rx="56" fill="none" stroke="{_mix(tile, "#000000", .35)}" '
                f'stroke-opacity=".45" stroke-width="{4 if small else 2}"/>')
    s = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256"><defs>'
         f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{top}"/>'
         f'<stop offset=".5" stop-color="{tile}"/><stop offset="1" stop-color="{bot}"/></linearGradient></defs>',
         plate, stripe, edge,
         f'<path transform="translate({xd} {base}) scale({k} -{k})" d="{_LOGO_D}" fill="{mark}"/>',
         f'<path transform="translate({xa} {base}) scale({k} -{k})" d="{_LOGO_A}" fill="{mark}"/>']
    if badge:
        txt = "99+" if badge > 99 else str(badge)
        fs = 68 if len(txt) == 1 else 54 if len(txt) == 2 else 42
        s += [f'<circle cx="188" cy="68" r="60" fill="{DANGER}" stroke="#FFFFFF" stroke-width="12"/>',
              f'<text x="188" y="{68 + fs * 0.36:.1f}" font-family="Segoe UI, Arial, sans-serif" font-weight="700" '
              f'font-size="{fs}" text-anchor="middle" fill="#FFFFFF">{txt}</text>']
    s.append("</svg>")
    return "".join(s)


# ---------------------------------------------------------------- отрисовка в Qt
# Кеш готовых QIcon с ограничением по числу записей (вытесняется давно не запрошенная). Обычная работа окна -
# около 35 записей (замер OPT-W2D-01); без ограничения кеш рос бы при каждой смене цвета или оформления.
# Вытеснение не меняет вид: значок, уже отданный виджету, остаётся у виджета (QIcon - общий объект с подсчётом
# ссылок), а при повторном запросе рисуется заново тем же способом.
CACHE_MAX = 160
_cache = OrderedDict()


def _cached(key, make):
    """Значок из кеша или make(); давно не запрошенные записи сверх CACHE_MAX удаляются.

    Только поток окна (как и всё рисование Qt): кеш без блокировки, move_to_end и popitem из разных потоков
    одновременно не безопасны (рецензия волн 1-2, E1). Фоновые потоки значки не создают."""
    ic = _cache.get(key)
    if ic is not None:
        _cache.move_to_end(key)
        return ic
    ic = make()
    _cache[key] = ic
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)
    return ic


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
    return _cached(("i", name, color, icon_set), lambda: _make_icon(name, color, icon_set))


def _make_icon(name, color, icon_set):
    from PySide6.QtGui import QIcon
    if icon_set == "cm" and name in CM:
        return _icon_from(cm_svg(name, color), sizes=(16, 20, 24, 32, 40))
    if icon_set == "phosphor":
        from .ph_icons import ICONS as PH
        if name in PH:
            svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="{color}">{PH[name][1]}</svg>'
            return _icon_from(svg, sizes=(16, 20, 24, 32, 40))
        return QIcon()
    if name in ICONS:
        ic = QIcon()
        for sz in (16, 20, 24, 32, 40):
            ic.addPixmap(_pixmap(icon_svg(name, color, 16 if sz < 20 else 20), sz))
        return ic
    return QIcon()


def _commercial_icon_path():
    # PyInstaller --add-data places the ICO in _internal/assets next to
    # courtmon; the same relative path works from source without cwd guessing.
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / "assets" / "app_commercial.ico"


def _commercial_base_icon():
    from PySide6.QtGui import QIcon
    path = _commercial_icon_path()
    if not path.is_file():
        raise RuntimeError("Отсутствует значок коммерческой версии: app_commercial.ico")
    icon = QIcon(str(path))
    if icon.isNull() or icon.pixmap(32, 32).isNull():
        raise RuntimeError("Не удалось загрузить значок коммерческой версии: app_commercial.ico")
    return icon


def _commercial_icon(badge):
    base = _cached(("commercial-logo-source",), _commercial_base_icon)
    if not badge:
        return base
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
    icon = QIcon()
    text = "99+" if badge > 99 else str(badge)
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        canvas = QPixmap(sz, sz)
        canvas.fill(Qt.transparent)
        p = QPainter(canvas)
        try:
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(0, 0, sz, sz, base.pixmap(sz, sz))
            rect = QRectF(sz * .50, sz * .035, sz * .46, sz * .46)
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidthF(max(1.0, sz * .045))
            p.setPen(pen)
            p.setBrush(QColor(DANGER))
            p.drawEllipse(rect)
            p.setPen(QColor("#FFFFFF"))
            font = QFont("Segoe UI")
            font.setBold(True)
            font.setPixelSize(max(4, round(sz * (.27 if len(text) == 1 else .21 if len(text) == 2 else .16))))
            p.setFont(font)
            p.drawText(rect, Qt.AlignCenter, text)
        finally:
            p.end()
        icon.addPixmap(canvas)
    return icon


def app_icon(badge=None):
    from .product_scope import commercial
    # Cache commercial and personal independently (also useful in source tests).
    if commercial():
        return _cached(("commercial-logo", badge), lambda: _commercial_icon(badge))
    return _cached(("logo", badge), lambda: _make_app_icon(badge))


def _make_app_icon(badge):
    from PySide6.QtGui import QIcon
    ic = QIcon()
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(_pixmap(logo_svg(badge=badge, small=sz <= 32), sz))
    return ic


def logo_pixmap(size=32):
    """Эмблема «Da» - одна во всех оформлениях (фирменный знак). Пиксельный размер size; при показе с
    плотностью 2 (как в полосе и окне «О программе») до 64 px берётся упрощённый рисунок."""
    from .product_scope import commercial
    if commercial():
        return app_icon().pixmap(size, size)
    return _pixmap(logo_svg(small=size <= 64), size)


def save_png(svg, path, size):
    _pixmap(svg, size).save(str(path))
