"""Presentation of a local CalendarProjection. No store, network or profile access."""
from . import ui_calendar_visual as V
from collections import Counter
from datetime import timedelta, timezone
from html import escape

from PySide6.QtCore import Qt, Signal, QSignalBlocker, QSize, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QTextDocument, QFontMetrics
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QStyledItemDelegate, QStyle,
    QFrame, QScrollArea,
)

KEY = Qt.ItemDataRole.UserRole
DAY = KEY + 1
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def simultaneous(items):
    """Compare actual starts by instant, not projected end times or visible rows."""
    starts = {e.id: e.start.astimezone(timezone.utc).replace(second=0, microsecond=0)
              for e in items if e.start and not e.time_unknown and e.status != "cancelled"}
    counts = Counter(starts.values())
    return {key for key, instant in starts.items() if counts[instant] > 1}


def place(e):
    fields = [e.source_court, e.source_room] if e.source == "court" else []
    if e.location:
        fields.append(e.location)
    return " · ".join(dict.fromkeys(str(x) for x in fields if x))


def when(e, day):
    if e.time_unknown:
        return "Время не указано"
    if e.start:
        if e.start.date() < day:
            return "С " + e.start.strftime("%d.%m %H:%M")
        return e.start.strftime("%H:%M")
    if e.kind == "deadline" or e.id.endswith(":due"):
        return "Срок"
    return "Весь день"


CARD = KEY + 2


class WeekCard(QStyledItemDelegate):
    """Use the same width and font for measuring and painting wrapped text."""
    def _document(self, index, width):
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(self.parent().font())
        doc.setHtml(index.data(CARD))
        doc.setTextWidth(max(52, width - 24))
        return doc

    def sizeHint(self, option, index):
        if not index.data(CARD):
            return super().sizeHint(option, index)
        width = self.parent().columnWidth(index.column())
        return QSize(width, int(self._document(index, width).size().height()) + 24)

    def paint(self, painter, option, index):
        if not index.data(CARD):
            if not index.data() and not index.data(DAY):
                return
            painter.save()
            if index.data(CARD+2):
                r=option.rect.adjusted(0,0,0,46-option.rect.height())
                V.draw_day(painter, r, index.data())
            else:
                from PySide6.QtWidgets import QStyleOptionViewItem
                opt = QStyleOptionViewItem(option)
                opt.rect.adjust(9,0,0,0)
                painter.fillRect(option.rect,index.data(Qt.ItemDataRole.BackgroundRole) or QColor(V.BG))
                super().paint(painter, opt, index)
                if index.data(CARD+3) and index.column()==0:
                    painter.fillRect(option.rect.adjusted(0,0,4-option.rect.width(),0),QColor(V.ALERT))
                if option.state & QStyle.StateFlag.State_Selected:
                    painter.setPen(QPen(QColor(V.FOCUS),2))
                    painter.drawLine(option.rect.topLeft(),option.rect.topRight())
                painter.setPen(QColor(V.LINE))
                painter.drawLine(option.rect.bottomLeft(),option.rect.bottomRight())
            painter.restore()
            return
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus))
        frame, fill, focus = index.data(CARD + 1)
        painter.setBrush(QColor(fill))
        painter.setPen(QPen(QColor(focus if selected else frame), 3 if selected else 1))
        painter.drawRoundedRect(option.rect.adjusted(3, 3, -3, -3), 7, 7)
        painter.translate(option.rect.left() + 12, option.rect.top() + 10)
        self._document(index, option.rect.width()).drawContents(painter)
        painter.restore()


def _date_button_minimum_size(text):
    """Reserve measured weekday/date space; the optional count still follows DateButton."""
    parts = text.split()
    if len(parts) < 2:
        parts = ("Пн", "31", "0")
    # Match the custom DateButton paint fonts, gap (6) and maximum padding (8 each).
    metrics = [QFontMetrics(V.font(px, bold)) for px, bold in
               ((15, False), (18, True), (14, False))]
    weekday, date = (max(1, metric.horizontalAdvance(part))
                     for metric, part in zip(metrics, parts[:2]))
    return QSize(max(46, weekday + 6 + date + 16),
                 max(46, max(metric.height() for metric in metrics) + 12))


class CalendarSchedule(QWidget):
    selected = Signal(object, str)
    activated = Signal()
    dayRequested = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        self.narrow = self.single = False
        self.numbers = {}
        self.counts = {}
        self.strip = QWidget()
        band = QHBoxLayout(self.strip)
        band.setContentsMargins(0, 0, 0, 0)
        band.setSpacing(6)
        self.days = []
        for i in range(7):
            button = V.DateButton()
            button.setSizePolicy(button.sizePolicy().Policy.Expanding, button.sizePolicy().Policy.Fixed)
            button.setCheckable(True)
            button.setObjectName("scheduleDate")
            button.clicked.connect(lambda _, j=i: self.dayRequested.emit(self.monday + timedelta(days=j)))
            band.addWidget(button, 1)
            self.days.append(button)
        self.date_scroll = QScrollArea()
        self.date_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.date_scroll.setWidgetResizable(True)
        self.date_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.date_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.date_scroll.setAccessibleName("Выбор дня недели")
        self.date_scroll.setWidget(self.strip)
        root.addWidget(self.date_scroll)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        self.table = QTableWidget()
        table = self.table
        table.setHorizontalHeader(V.Heading(table))
        table.horizontalHeader().setStyleSheet("QHeaderView{background:#F6F8F9;border:none;}")
        table.verticalHeader().hide()
        table.setItemDelegate(WeekCard(table))
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setTabKeyNavigation(False)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setWordWrap(True)
        table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        table.setAlternatingRowColors(True)
        table.setCornerButtonEnabled(False)
        table.horizontalHeader().setMinimumSectionSize(30)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().sectionClicked.connect(self._header)
        table.currentCellChanged.connect(self._select)
        table.cellActivated.connect(self._activate)
        root.addWidget(table, 1)
        self.monday = None
        self.columns = []
        self._layout_key = None
        self._fit_date_strip()

    def _fit_date_strip(self):
        minima = [_date_button_minimum_size(button.text()) for button in self.days]
        if not minima:
            return
        height = max(hint.height() for hint in minima)
        band = self.strip.layout()
        width = sum(hint.width() for hint in minima) + max(0, band.spacing()) * (len(minima) - 1)
        for button, hint in zip(self.days, minima):
            button.setMinimumWidth(hint.width())
            button.setFixedHeight(height)
        self.strip.setMinimumWidth(width)
        self.strip.setFixedHeight(height)
        # Reserve scrollbar height even before layout settles, so no button is
        # vertically clipped when a narrow viewport starts scrolling.
        scrollbar = self.date_scroll.horizontalScrollBar()
        extent = max(0, scrollbar.sizeHint().height(),
                     self.date_scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent))
        self.date_scroll.setFixedHeight(height + extent)
        band.activate()

    def _header(self, col):
        if 0 <= col < len(self.columns):
            self.dayRequested.emit(self.columns[col])

    def _select(self, row, col, *_):
        cell = self.table.item(row, col)
        if cell and cell.data(DAY):
            self.selected.emit(cell.data(DAY), cell.data(KEY) or "")

    def _activate(self, row, col):
        cell = self.table.item(row, col)
        if not cell or not cell.data(DAY):
            return
        if cell.data(KEY):
            self._select(row, col)
            self.activated.emit()
        else:
            self.dayRequested.emit(cell.data(DAY))

    def _put(self, row, col, day, text, entry=None, *, color=None, bold=False, tip=""):
        cell = QTableWidgetItem(text)
        cell.setData(DAY, day)
        if entry:
            cell.setData(KEY, entry.id)
            if entry.status == "cancelled" and col == 2:
                font = cell.font()
                font.setStrikeOut(True)
                cell.setFont(font)
        if bold:
            font = cell.font()
            font.setBold(True)
            cell.setFont(font)
        if color:
            cell.setForeground(QColor(color))
        if tip:
            cell.setToolTip("<qt>" + escape(tip[:1400]).replace("\n", "<br>") + "</qt>")
            cell.setData(Qt.ItemDataRole.AccessibleTextRole, tip)
        cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setItem(row, col, cell)

    def display(self, mode, anchor, items, conflicts, describe, accent, danger, selected_id):
        self.monday = anchor - timedelta(days=anchor.weekday())
        days = [self.monday + timedelta(days=i) for i in range(7)]
        for b, day in zip(self.days, days):
            b.setText(f"{WEEKDAYS[day.weekday()]} {day.day} {self.counts.get(day, len(items.get(day,())))}")
            b.setChecked(day == anchor)
            b.setAccessibleName(day.strftime("%d.%m.%Y"))
        self._fit_date_strip()
        strip_visible = mode == "day" or (mode == "week" and self.single)
        self.date_scroll.setVisible(strip_visible)
        if strip_visible:
            for button in self.days:
                if button.isChecked():
                    self.date_scroll.ensureWidgetVisible(button, 0, 0)
                    break
        self.listing = mode == "list"
        self.panorama = mode == "week"
        days = [anchor] if mode == "day" else days
        # Sort only the presentation copy. Preserve the original order in the
        # legacy agenda, and keep undated/unknown starts distinct from 00:00.
        items = {day: sorted(items.get(day, ()), key=lambda e: e.start is None or e.time_unknown)
                 for day in days}
        entries = [(day, e) for day in days for e in items[day]]
        clash = {e.id for _, e in entries if e.id in conflicts}
        total = len({e.id for _, e in entries})
        judicial = len({e.id for _, e in entries if e.source == "court"})
        caption = f"Записей: {total}     Судебных: {judicial}     Личных: {total-judicial}"
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        warning = "<b style='color:#805000'>! Совпадение начала</b>" if clash else ""
        self.summary.setToolTip("Совпадения учитывают скрытые фильтром события" if clash else "")
        self.summary.setStyleSheet("QLabel{background:transparent;border:0;padding:7px 0;}")
        starts = sorted({e.start.strftime("%H:%M") for _,e in entries if e.id in conflicts})
        detail = "Совпадение в "+starts[0] if len(starts)==1 else "Совпадений по времени: "+str(len(starts))
        if not self.narrow:
            caption = f"<b>Всего {total}</b> &nbsp; Судебных {judicial} &nbsp; Личных {total-judicial}"
            warning = (f"<td bgcolor='#FFF5DD' align='center'><b style='color:#805000'>! {detail}</b></td>"
                       if starts else "")
            content = f"<table width='100%' cellspacing='0' cellpadding='5'><tr><td width='77%'>{caption}</td>{warning}</tr></table>"
        else:
            content = f"<b>{caption}</b> &nbsp; {warning}"
        self.summary.setText(content if entries else "Нет записей. Проверьте фильтр или добавьте личную запись.")
        self.summary.setVisible(mode == "day" or not entries)
        table = self.table
        table.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(table):
                table.clearSpans()
                table.clear()
                head = table.horizontalHeader()
                head.week = self.panorama
                head.setVisible(not (self.panorama and self.single))
                head.setFixedHeight(46 if self.panorama else 38)
                table.setRowCount(0)
                self.columns = []
                table.setShowGrid(False)
                table.setAlternatingRowColors(False)
                self._layout_key = None
                if mode == "week":
                    self._week(days, items, conflicts, describe, accent, danger, anchor)
                else:
                    self._register(entries, conflicts, describe, accent, danger, mode == "list")
                self.fit()
                table.setCurrentCell(-1, -1)
                if selected_id:
                    for row in range(table.rowCount()):
                        for col in range(table.columnCount()):
                            c = table.item(row, col)
                            if c and c.data(KEY) == selected_id and c.data(DAY) == anchor:
                                table.setCurrentCell(row, col)
                                table.scrollToItem(c)
                                return
                table.scrollToTop()
        finally:
            table.setUpdatesEnabled(True)

    def _register(self, entries, conflicts, describe, accent, danger, listing):
        t = self.table
        t.setAccessibleName("Расписание недели" if listing else "Реестр дня")
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        cols = 2 if self.narrow else 6
        t.setColumnCount(cols)
        t.setHorizontalHeaderLabels(["Время", "Событие"] if self.narrow else
                                    ["Время", "Вид", "Суд / зал", "№ дела", "Событие", "Статус"])
        t.horizontalHeader().setSectionsClickable(False)
        t.setRowCount(len(entries) + (len({d for d, _ in entries}) if listing else 0))
        prev = None
        row = 0
        for day, e in entries:
            if listing and day != prev:
                t.setSpan(row,0,1,cols)
                self._put(row,0,day,V.RUS.dayName(day.isoweekday()).capitalize()+", "+V.date_label(day),color=V.BRAND,bold=True)
                t.item(row,0).setBackground(QColor(V.WASH))
                row += 1
                prev = day
            kind, title, status = describe(e)
            stamp = when(e,day)
            number = self.numbers.get(str(e.case_ref), "")
            if e.id in conflicts:
                status += "\n! Совпадение"
            if number and e.source=="court":
                title=title.removeprefix(number+" · ")
            fields = (stamp,kind,place(e),number,title,status)
            tip = "\n".join(x for x in fields if x)
            if self.narrow:
                fields = (stamp, " · ".join(x for x in (kind,title) if x) + "\n" +
                          " · ".join(x for x in (place(e),number,status) if x))
            for col, value in enumerate(fields):
                alert = e.id in conflicts or e.status=="unconfirmed"
                color = V.ALERT if col == cols-1 and alert else V.SUB if e.status=="cancelled" or e.time_unknown else V.INK
                if col == 1 and not self.narrow and e.status!="cancelled" and not e.time_unknown:
                    color = V.TYPES.get(e.kind,V.SUB)
                self._put(row,col,day,value,e,color=color,tip=tip)
                cell = t.item(row,col)
                cell.setData(CARD+3,e.id in conflicts)
                f = V.font((16 if listing else 18) if col == 0 and len(value)==5 else
                           13 if col in (1,5) and not self.narrow else 16 if col==4 else 15, col in (0,1,4,5))
                f.setStrikeOut(e.status=="cancelled" and col == (1 if self.narrow else 4))
                cell.setFont(f)
                cell.setBackground(QColor(V.PAPER))
                if col == 1 and not self.narrow and e.status!="cancelled" and not e.time_unknown:
                    cell.setIcon(V.symbol(e.kind,color))
            row += 1

    def _week(self, days, items, conflicts, describe, accent, danger, anchor):
        t = self.table
        t.setAccessibleName("Панорама недели")
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        if self.single:
            days = [anchor]
        self.columns = days[:5]
        t.setColumnCount(len(self.columns))
        t.setHorizontalHeaderLabels([f"{WEEKDAYS[d.weekday()]} {d.day} · {len(items.get(d,()))}" for d in self.columns])
        t.horizontalHeader().setSectionsClickable(True)
        weekend = 0 if self.single else max(1, len(items.get(days[3], ())), len(items.get(days[4], ())))
        rows = max(max(len(items.get(d, ())) for d in days[:3]),
                   weekend + 1 + max([1]+[len(items.get(d, ())) for d in days[5:]]))
        t.setRowCount(max(1,len(items[anchor])) if self.single else rows)
        for i, day in enumerate(days):
            col = i if i < 5 else i - 2
            start = 0 if i < 5 else weekend + 1
            daily = items.get(day, ())
            if i >= 5:
                self._put(weekend, col, day, f"{WEEKDAYS[i]} {day.day} · {len(daily)}",
                          color=accent, bold=True)
                t.item(weekend,col).setData(CARD+2,True)
            elif day == anchor:
                header = t.horizontalHeaderItem(col)
                header.setText("• " + header.text())
            if not daily:
                self._put(start, col, day, "Нет записей")
            for offset, e in enumerate(daily):
                row = start + offset
                kind, title, status = describe(e)
                if e.id in conflicts:
                    status += " · ! Совпадение"
                number=self.numbers.get(str(e.case_ref),"")
                if number and e.source=="court":
                    title=title.removeprefix(number+" · ")
                location = " · ".join(x for x in (place(e),number) if x)
                parts = (when(e, day), kind, title, location, status)
                text = "\n".join(x for x in parts if x)
                self._put(row, col, day, text, e, tip=text)
                cell = t.item(row, col)
                alert = e.id in conflicts or e.status=="unconfirmed"
                tint = V.PAPER if e.id in conflicts else "#FFFBF2" if e.kind=="deadline" else "#F4F8F9" if e.source=="personal" else V.PAPER
                stamp = escape(when(e, day))
                if stamp == kind:
                    stamp = ""
                subject = escape(title[:130]) + ("…" if len(title) > 130 else "")
                where = escape(location[:90]) + ("…" if len(location) > 90 else "")
                if e.status == "cancelled":
                    subject = "<s>" + subject + "</s>"
                prefix = f"<b style='font-size:18px'>{stamp}</b> · " if stamp else ""
                lines = [prefix + f"<span style='color:{V.SUB if e.status=='cancelled' or e.time_unknown else V.TYPES.get(e.kind,V.SUB)};font-size:13px'><b>{escape(kind)}</b></span>",
                         f"<b>{subject}</b>", where, f"<span style='color:{danger if alert else V.SUB}'>{escape(status)}</span>"]
                cell.setData(CARD, "<div style='color:#212C36'>" + "<br>".join(x for x in lines if x) + "</div>")
                cell.setData(CARD + 1, ["#AB7624" if alert else V.LINE, tint, accent])
        for row in range(t.rowCount()):
            for col in range(len(self.columns)):
                if not t.item(row, col):
                    blank = QTableWidgetItem()
                    blank.setFlags(Qt.ItemFlag.NoItemFlags)
                    t.setItem(row, col, blank)

    def fit(self):
        self._fit_date_strip()
        t = self.table
        width = t.viewport().width()
        key = (width, t.fontMetrics().height())
        if self._layout_key == key or width <= 0:
            return
        self._layout_key = key
        header = t.horizontalHeader()
        if self.columns:
            header.setMinimumSectionSize(36)
            header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        else:
            header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
            sizes = [115] if self.narrow else [max(86,int(width*.09)),max(120,int(width*.11)),
                    int(width*.21),int(width*.12),0,max(140,int(width*.16))]
            if self.narrow:
                sizes.append(width-115)
            else:
                sizes[4] = width-sum(sizes)
            for i, size in enumerate(sizes):
                t.setColumnWidth(i,size)
        t.resizeRowsToContents()
        for i in range(t.rowCount()):
            t.setRowHeight(i, max(39 if self.listing else 56, t.rowHeight(i) + (0 if self.columns else 6)))

    def changeEvent(self, event):
        super().changeEvent(event)
        if (hasattr(self, "date_scroll") and event.type() in
                (QEvent.Type.FontChange, QEvent.Type.ApplicationFontChange, QEvent.Type.StyleChange)):
            self._fit_date_strip()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()
