"""Фирменные значки программы: эмблема «Печать» и набор линейных значков действий.

Все изображения описаны здесь же в виде SVG (у программы нет внешних файлов) и отрисовываются при запуске
в нужных размерах. Значки действий — линейные, 24×24, толщина линии 1,75, скруглённые концы; основной цвет —
«чернила», акцентные детали — «сургуч» и «латунь» (см. палитру в theme.py)."""
import math

INK = "#1F2A44"
WAX = "#9E2B25"
BRASS = "#B08D3C"
PAPER = "#F6F3EC"

# ---------------------------------------------------------------- значки действий (viewBox 0 0 24 24)
# Каждый значок — список фрагментов SVG; {c} — основной цвет линии, {a} — акцентный цвет.
_ICONS = {
    "add": ['<path d="M6 3h8l4 4v14H6z"/>', '<path d="M14 3v4h4"/>', '<path d="M12 11v6M9 14h6" stroke="{a}"/>'],
    "add_many": ['<path d="M8 3h8l4 4v12H8z"/>', '<path d="M16 3v4h4"/>', '<path d="M4.5 7v14h11"/>',
                 '<path d="M14 10v6M11 13h6" stroke="{a}"/>'],
    "edit": ['<path d="M4 20l1-4.2L16 4.8l3.2 3.2L8.2 19z"/>', '<path d="M14 7l3 3"/>', '<path d="M13 20h7" stroke="{a}"/>'],
    "delete": ['<path d="M4 7h16"/>', '<path d="M9 7V4h6v3"/>', '<path d="M6 7l1 13h10l1-13"/>',
               '<path d="M10 11v5.5M14 11v5.5" stroke="{a}"/>'],
    "refresh": ['<path d="M20 12a8 8 0 1 1-2.34-5.66"/>', '<path d="M20 4v5h-5" stroke="{a}"/>'],
    "check_one": ['<circle cx="12" cy="12" r="8.5"/>', '<path d="M8 12.3l2.8 2.8L16.2 9.5" stroke="{a}"/>'],
    "search": ['<circle cx="10.5" cy="10.5" r="6"/>', '<path d="M15 15l5 5" stroke="{a}"/>'],
    "find_card": ['<path d="M13 21H6V3h8l4 4v4"/>', '<path d="M14 3v4h4"/>', '<circle cx="16" cy="16" r="3" stroke="{a}"/>',
                  '<path d="M18.2 18.2l2.3 2.3" stroke="{a}"/>'],
    "ai": ['<path d="M11 3.5l1.9 5.1 5.1 1.9-5.1 1.9L11 17.5l-1.9-5.1L4 10.5l5.1-1.9z"/>',
           '<path d="M18.5 15l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" stroke="{a}"/>'],
    "folder": ['<path d="M3 6.5h6.5l2 2H21V19H3z"/>', '<path d="M3 11h18" stroke="{a}"/>'],
    "web": ['<circle cx="12" cy="12" r="8.5"/>', '<path d="M3.5 12h17"/>',
            '<path d="M12 3.5c2.8 2.9 2.8 14.1 0 17M12 3.5c-2.8 2.9-2.8 14.1 0 17" stroke="{a}"/>'],
    "excel": ['<path d="M4 4h16v16H4z"/>', '<path d="M4 9.5h16M9.5 4v16"/>', '<path d="M13 13l4 4M17 13l-4 4" stroke="{a}"/>'],
    "events": ['<path d="M9 6h11M9 12h11M9 18h7"/>', '<circle cx="4.8" cy="6" r="1.3" stroke="{a}"/>',
               '<circle cx="4.8" cy="12" r="1.3" stroke="{a}"/>', '<circle cx="4.8" cy="18" r="1.3" stroke="{a}"/>'],
    "chain": ['<path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1"/>',
              '<path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1" stroke="{a}"/>'],
    "link": ['<path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1"/>',
             '<path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"/>', '<path d="M19 18v4M17 20h4" stroke="{a}"/>'],
    "unlink": ['<path d="M15.5 12.5l3-3a4 4 0 0 0-5.66-5.66l-1.4 1.4"/>', '<path d="M8.5 11.5l-3 3a4 4 0 0 0 5.66 5.66l1.4-1.4"/>',
               '<path d="M4 4l3 3M17 17l3 3" stroke="{a}"/>'],
    "instances": ['<path d="M12 3.5l8.5 4.5-8.5 4.5L3.5 8z"/>', '<path d="M3.5 12.5l8.5 4.5 8.5-4.5" stroke="{a}"/>',
                  '<path d="M3.5 16.5l8.5 4.5 8.5-4.5"/>'],
    "archive": ['<path d="M3 4h18v4.5H3z"/>', '<path d="M5 8.5V20h14V8.5"/>', '<path d="M10 12.5h4" stroke="{a}"/>'],
    "cases": ['<path d="M3 8h18v11.5H3z"/>', '<path d="M9 8V5h6v3"/>', '<path d="M3 13h18"/>', '<path d="M11 13v2h2v-2" stroke="{a}"/>'],
    "journal": ['<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.8 1.8H4.2z"/>', '<path d="M10 20.5a2 2 0 0 0 4 0" stroke="{a}"/>'],
    "courts": ['<path d="M3 9L12 4l9 5z"/>', '<path d="M6 10.5v7M10 10.5v7M14 10.5v7M18 10.5v7"/>', '<path d="M3 20.5h18" stroke="{a}"/>'],
    "settings": ['<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/>', '<circle cx="15" cy="7" r="2" stroke="{a}"/>',
                 '<circle cx="9" cy="17" r="2" stroke="{a}"/>'],
    "calendar": ['<path d="M4 5.5h16V20H4z"/>', '<path d="M4 10h16M8 3.5v4M16 3.5v4"/>', '<path d="M8 14h3v3H8z" stroke="{a}"/>'],
    "alert": ['<path d="M12 4l9 16H3z"/>', '<path d="M12 10v4.5" stroke="{a}"/>', '<path d="M12 17.3v.2" stroke="{a}"/>'],
    "bell": ['<path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.8 1.8H4.2z"/>', '<path d="M10 20.5a2 2 0 0 0 4 0" stroke="{a}"/>'],
    "exit": ['<path d="M14 4H5v16h9"/>', '<path d="M10 12h10M16.5 8.5L20 12l-3.5 3.5" stroke="{a}"/>'],
    "update": ['<path d="M12 4v11"/>', '<path d="M7.5 10.5L12 15l4.5-4.5" stroke="{a}"/>', '<path d="M4 19.5h16"/>'],
    "open": ['<path d="M4 5h16v14H4z"/>', '<path d="M4 9h16" stroke="{a}"/>'],
}

NAMES = tuple(_ICONS)


def icon_svg(name, color=INK, accent=WAX, stroke=1.75):
    parts = "".join(p.replace("{c}", color).replace("{a}", accent) for p in _ICONS[name])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{parts}</svg>')


# ---------------------------------------------------------------- эмблема «Печать»
def _seal_edge(cx=32, cy=33, r=27.0, lobes=14, depth=1.5, steps=168):
    """Край сургучной печати: окружность с мягкими «наплывами» воска."""
    pts = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        rr = r + depth * math.cos(lobes * t) + 0.5 * math.cos(3 * t + 0.7)
        pts.append(f"{cx + rr * math.cos(t):.2f},{cy + rr * math.sin(t):.2f}")
    return "M" + " L".join(pts) + " Z"


def logo_svg(signal=True, badge=None):
    """Эмблема программы: сургучная печать с портиком суда и латунным «сигналом» мониторинга.
    badge — число непрочитанных изменений (для значка в трее), None — без счётчика."""
    s = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">',
        '<defs>',
        '<radialGradient id="w" cx="0.38" cy="0.32" r="0.8">'
        '<stop offset="0" stop-color="#C4463C"/><stop offset="0.55" stop-color="#9E2B25"/>'
        '<stop offset="1" stop-color="#6E1814"/></radialGradient>',
        '<linearGradient id="b" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#E3C77E"/><stop offset="1" stop-color="#A88230"/></linearGradient>',
        '</defs>',
        f'<path d="{_seal_edge()}" fill="url(#w)"/>',
        '<circle cx="32" cy="33" r="21" fill="none" stroke="#F3D9D5" stroke-opacity="0.45" stroke-width="1.3"/>',
        # портик: фронтон, антаблемент, три колонны, основание
        f'<path d="M17.5 27.5 L32 18.5 L46.5 27.5 Z" fill="{PAPER}"/>',
        f'<rect x="18.5" y="28.8" width="27" height="2.6" rx="0.6" fill="{PAPER}"/>',
        f'<rect x="21" y="32.6" width="4.4" height="10.6" rx="0.8" fill="{PAPER}"/>',
        f'<rect x="29.8" y="32.6" width="4.4" height="10.6" rx="0.8" fill="{PAPER}"/>',
        f'<rect x="38.6" y="32.6" width="4.4" height="10.6" rx="0.8" fill="{PAPER}"/>',
        f'<rect x="17" y="44.4" width="30" height="3.2" rx="0.8" fill="{PAPER}"/>',
    ]
    if signal and badge is None:
        s += ['<circle cx="51.5" cy="12.5" r="8.2" fill="none" stroke="url(#b)" stroke-width="1.6" stroke-opacity="0.55"/>',
              f'<circle cx="51.5" cy="12.5" r="5.4" fill="url(#b)" stroke="{INK}" stroke-width="1.4"/>']
    if badge:
        txt = "99+" if badge > 99 else str(badge)
        fs = 15 if len(txt) == 1 else 12 if len(txt) == 2 else 9.5
        s += [f'<circle cx="48" cy="16" r="14" fill="url(#b)" stroke="{INK}" stroke-width="2"/>',
              f'<text x="48" y="{16 + fs * 0.36:.1f}" font-family="Segoe UI, Arial, sans-serif" font-weight="700" '
              f'font-size="{fs}" text-anchor="middle" fill="{INK}">{txt}</text>']
    s.append('</svg>')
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


def _icon_from(svg, sizes=(16, 20, 24, 32, 48)):
    from PySide6.QtGui import QIcon
    ic = QIcon()
    for sz in sizes:
        ic.addPixmap(_pixmap(svg, sz))
    return ic


def icon(name, color=INK, accent=WAX):
    """Значок действия (QIcon). Неизвестное имя — пустой значок, а не ошибка."""
    key = ("i", name, color, accent)
    if key not in _cache:
        from PySide6.QtGui import QIcon
        _cache[key] = _icon_from(icon_svg(name, color, accent)) if name in _ICONS else QIcon()
    return _cache[key]


def app_icon(badge=None):
    key = ("logo", badge)
    if key not in _cache:
        _cache[key] = _icon_from(logo_svg(badge=badge), sizes=(16, 20, 24, 32, 48, 64, 128, 256))
    return _cache[key]


def logo_pixmap(size=32):
    return _pixmap(logo_svg(), size)


def save_png(svg, path, size):
    _pixmap(svg, size).save(str(path))
