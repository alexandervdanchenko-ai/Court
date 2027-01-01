"""B+C visual tokens and native drawing for the calendar only."""
from pathlib import Path
from functools import lru_cache
from PySide6.QtCore import Qt, QLocale, QRect, QSize, QPointF
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetrics, QIcon,
                           QPainter, QPen, QPixmap)
from PySide6.QtWidgets import QHeaderView, QStyledItemDelegate, QStyle, QPushButton

BG, PAPER, INK, SUB = "#F6F8F9", "#FFFFFF", "#212C36", "#4F5C67"
LINE, BRAND, WASH, ALERT = "#D4DDE4", "#38556E", "#E9F0F5", "#805000"
HEADER, FOCUS = "#34495B", "#10558B"
PERSONAL, DEADLINE, CANCEL = "#24616C", "#805000", "#56616D"
TYPES = {"deadline": DEADLINE, "hearing": BRAND, "task": SUB, "note": SUB, "meeting": PERSONAL}
RUS = QLocale(QLocale.Language.Russian, QLocale.Country.Russia)
CELL = int(Qt.ItemDataRole.UserRole) + 11


@lru_cache(maxsize=1)
def family():
    root = Path(__file__).resolve().parents[1] / "assets" / "fonts"
    for face in ("Regular", "Bold"):
        path = root / f"IBMPlexSans-{face}.ttf"
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    fonts = QFontDatabase.families()
    return next((f for f in ("IBM Plex Sans", "Inter", "Segoe UI") if f in fonts), "sans-serif")


def font(px, bold=False):
    f = QFont(family())
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def date_label(day):
    return str(day.day) + " " + RUS.monthName(day.month).lower()


def box(p, r, fill, stroke=None, radius=7, width=1):
    p.setPen(QPen(QColor(stroke), width) if stroke else Qt.PenStyle.NoPen)
    p.setBrush(QColor(fill))
    p.drawRoundedRect(r, radius, radius)


def label(p, r, text, px=15, color=INK, bold=False, right=False, strike=False,
          prefer_full=False):
    f = font(px, bold)
    f.setStrikeOut(strike)
    p.setFont(f)
    p.setPen(QColor(color))
    flags = Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft)
    if r.width() > 0:
        metrics = QFontMetrics(f)
        # Qt can elide at an exact measured advance; keep the date whole when it fits.
        shown = (text if prefer_full and metrics.horizontalAdvance(text) <= r.width()
                 else metrics.elidedText(text, Qt.TextElideMode.ElideRight, r.width()))
        p.drawText(r, flags, shown)


def symbol(kind, color=BRAND):
    image = QPixmap(48, 48)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.scale(2, 2)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    if kind == "hearing":
        p.drawPolyline([QPointF(2,9), QPointF(12,3), QPointF(22,9), QPointF(2,9)])
        for x in (5,10,14,19):
            p.drawLine(x,12,x,18)
        p.drawLine(2,21,22,21)
    elif kind == "meeting":
        p.drawEllipse(8,4,8,8)
        p.drawArc(4,14,16,14,0,180*16)
    elif kind == "deadline":
        p.drawLine(5,3,5,22)
        p.drawPolyline([QPointF(5,3), QPointF(19,3), QPointF(16,8), QPointF(19,13), QPointF(5,13)])
    elif kind == "calendar":
        p.drawRoundedRect(3,5,18,16,2,2)
        p.drawLine(3,10,21,10)
        for x in (7,17):
            p.drawLine(x,3,x,7)
        p.drawLine(8,15,10,15)
        p.drawLine(14,15,16,15)
    elif kind == "filters":
        for y,x in ((7,10),(17,15)):
            p.drawLine(3,y,x-2,y)
            p.drawLine(x+2,y,21,y)
            p.drawRect(x-2,y-3,4,6)
    elif kind == "add":
        p.drawLine(12,4,12,20)
        p.drawLine(4,12,20,12)
    else:
        p.drawRect(4,4,16,16)
        p.drawLine(8,12,11,15)
        p.drawLine(11,15,16,9)
    p.end()
    return QIcon(image)


def _date_button_spans(width, weekday_width, date_width, count_width=None,
                       device_pixel_ratio=1.0):
    """Allocate disjoint logical-pixel spans, preserving the date first."""
    if width <= 0:
        return []
    gap = 6
    padding = min(8, max(0, (width - date_width) // 2))
    available = width - 2 * padding
    if weekday_width + gap + date_width > available:
        spans = [(1, padding, available)]
    else:
        day_x = padding + weekday_width + gap
        spans = [(0, padding, weekday_width), (1, day_x, date_width)]
        count_x = day_x + date_width + gap
        remaining = width - padding - count_x
        if width >= 93 and count_width is not None and count_width <= remaining:
            spans.append((2, count_x, remaining))

    # Align DATE only to the widget-local physical pixel grid at exact common
    # quarter-ratio DPRs. Integral/other DPRs keep the original geometry.
    if not 0 < device_pixel_ratio <= 8:
        return spans
    grid = next((step for step in (1, 2, 4)
                 if device_pixel_ratio * step == round(device_pixel_ratio * step)), 1)
    if grid == 1:
        return spans
    at = next(i for i, (index, _, _) in enumerate(spans) if index == 1)
    _, left, span = spans[at]
    if span < date_width or (left % grid == 0 and span % grid == 0):
        return spans

    # Preserve the previously allocated fitting width, rounded UP, not merely
    # the advance. Keep both neighbouring spans unchanged and leave a gap.
    lower = max(3, spans[at - 1][1] + spans[at - 1][2] + 1 if at else 3)
    upper = min(width - 3, spans[at + 1][1] - 1 if at + 1 < len(spans) else width - 3)
    lo = ((lower + grid - 1) // grid) * grid
    hi = (upper // grid) * grid
    required = ((span + grid - 1) // grid) * grid
    if hi - lo < required:
        return spans
    aligned_left = min(max(((left + grid - 1) // grid) * grid, lo), hi - required)
    # Prefer extra right-side breathing room when the existing corridor permits.
    aligned_right = min(hi, max(((left + span + grid - 1) // grid) * grid,
                                aligned_left + required + grid))
    spans[at] = (1, aligned_left, aligned_right - aligned_left)
    return spans


class DateButton(QPushButton):
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        chosen = self.isChecked()
        fill = BRAND if chosen else WASH if self.underMouse() else PAPER
        edge = FOCUS if self.hasFocus() else BRAND if chosen else LINE
        box(p, rect.adjusted(1,1,-1,-1), fill, edge, 5, 2 if self.hasFocus() else 1)
        parts = self.text().split()
        if len(parts) >= 2:
            sizes = [(15, False), (18, True), (14, False)]
            widths = [max(1, QFontMetrics(font(px, bold)).horizontalAdvance(text))
                      for text, (px, bold) in zip(parts, sizes)]
            for index, x, width in _date_button_spans(
                    rect.width(), widths[0], widths[1], widths[2] if len(widths) > 2 else None,
                    self.devicePixelRatioF()):
                px, bold = sizes[index]
                color = PAPER if chosen else SUB if index == 2 else INK
                label(p, QRect(rect.left() + x, rect.top(), width, rect.height()),
                      parts[index], px, color, bold, index == 2, False, index == 1)
        p.end()


class Heading(QHeaderView):
    def __init__(self, table):
        super().__init__(Qt.Orientation.Horizontal, table)
        self.table = table
        self.week = False

    def paintSection(self, p, rect, index):
        item = self.table.horizontalHeaderItem(index)
        if not item:
            return
        p.save()
        p.setClipRect(rect)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.week:
            draw_day(p, rect, item.text())
        else:
            p.fillRect(rect, HEADER_COLOR)
            label(p, rect.adjusted(12,0,-2,0), item.text(), 14, PAPER, True)
        p.restore()


HEADER_COLOR = HEADER


def draw_day(p, rect, text):
    selected = text.startswith("•")
    name, _, count = text.lstrip("• ").partition(" · ")
    r = rect.adjusted(4,0,-4,-1)
    box(p, r, BRAND if selected else PAPER, BRAND if selected else LINE)
    label(p, r.adjusted(12,0,-34,0), name, 18, PAPER if selected else INK, True)
    label(p, r.adjusted(4,0,-12,0), count, 14, PAPER if selected else SUB, True, True)


def month_lines(entries, height):
    """Reserve a line for overflow and never show more than two events."""
    slots = max(0, min(3, (height - 28) // 19))
    if not slots:
        return []
    visible = min(2, slots, len(entries))
    if len(entries) > visible:
        visible = min(visible, slots - 1)
        return list(entries[:visible]) + [(f"Ещё {len(entries) - visible}", SUB)]
    return list(entries[:visible])


class MonthCell(QStyledItemDelegate):
    def paint(self, p, opt, index):
        info = index.data(CELL)
        if not info:
            return super().paint(p,opt,index)
        number, entries, outside, today, conflict = info
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        p.save()
        r = opt.rect
        p.setClipRect(r)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(r, WASH if selected else BG if outside else PAPER)
        if selected:
            p.setPen(QPen(QColor(BRAND),1))
            p.drawRect(r.adjusted(0,0,-1,-1))
        if selected or today:
            box(p,QRect(r.x()+5,r.y()+3,30,23),BRAND if selected else WASH,None,6)
        label(p,r.adjusted(11,2,-3,0).adjusted(0,0,0,25-r.height()),str(number),15,
              PAPER if selected else SUB if outside else INK,True)
        if conflict:
            label(p,QRect(r.right()-20,r.top()+2,15,22),"!",15,ALERT,True)
        lines = month_lines(entries, r.height())
        if not lines and entries:
            label(p,QRect(r.left()+39,r.top()+2,r.width()-62,22),str(len(entries)),14,BRAND,True)
        for i, (text, color) in enumerate(lines):
            label(p,QRect(r.left()+6,r.top()+27+19*i,r.width()-10,19),text,14,color,selected)
        p.restore()



def visual_style():
    return """
    QWidget#internalCalendar, QWidget#internalCalendar QLabel, QWidget#internalCalendar QPushButton,
    QWidget#internalCalendar QComboBox, QWidget#internalCalendar QLineEdit,
    QWidget#internalCalendar QCheckBox, QWidget#internalCalendar QDateEdit,
    QWidget#internalCalendar QTableWidget, QWidget#internalCalendar QListWidget {
        font-family:'@font';font-size:15px;color:#212C36;
    }
    QWidget#internalCalendar {background:#F6F8F9;}
    QWidget#internalCalendar QLabel#periodTitle {font-size:24px;font-weight:700;}
    QWidget#internalCalendar QLabel#calendarStatus {font-size:13px;color:#4F5C67;}
    QWidget#internalCalendar QLineEdit, QWidget#internalCalendar QComboBox, QWidget#internalCalendar QDateEdit,
    QWidget#internalCalendar QPushButton {background:#FFFFFF;border:1px solid #D4DDE4;
        padding:3px 10px;min-height:28px;border-radius:7px;}
    QWidget#internalCalendar QPushButton:hover {border-color:#38556E;}
    QWidget#internalCalendar QPushButton:disabled {color:#606B76;background:#F6F8F9;}
    QWidget#internalCalendar QPushButton#newRecord {background:#38556E;color:#FFFFFF;
        border:1px solid #38556E;font-weight:700;padding:3px 15px;}
    QWidget#internalCalendar QPushButton#scheduleDate {background:transparent;border:1px solid transparent;}
    QWidget#internalCalendar QPushButton#scheduleDate:checked {background:#FFFFFF;color:#38556E;font-weight:700;}
    QWidget#internalCalendar QWidget#switches {background:#DFE7ED;border-radius:10px;}
    QWidget#internalCalendar QPushButton#filterPanel:checked {background:#E9F0F5;color:#38556E;}
    QWidget#internalCalendar QTableWidget {border:0;background:#F6F8F9;gridline-color:#D4DDE4;
        selection-background-color:#E9F0F5;selection-color:#212C36;}
    QWidget#internalCalendar QTableWidget#scheduleTable {background:#F6F8F9;outline:0;border:0;}
    QWidget#internalCalendar QHeaderView::section {background:#F6F8F9;color:#4F5C67;
        font-family:'@font';font-size:15px;font-weight:400;border:0;padding:5px;}
    QWidget#internalCalendar QPushButton:focus, QWidget#internalCalendar QLineEdit:focus,
    QWidget#internalCalendar QDateEdit:focus, QWidget#internalCalendar QComboBox:focus,
    QWidget#internalCalendar QPushButton#newRecord:focus, QWidget#internalCalendar QPushButton#scheduleDate:focus
    {border:2px solid #10558B;}
    """.replace("@font",family())
