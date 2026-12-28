"""Commercial native workspace. The original tab widgets own data, actions and selection."""
from html import escape
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QEvent, QTimer, QSignalBlocker, QSize, QRect
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontDatabase, QShortcut
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QBoxLayout, QPushButton, QLabel, QMenu,
    QListWidget, QListWidgetItem, QTextBrowser, QStyledItemDelegate, QStyle,
    QSizePolicy, QHeaderView, QAbstractItemView, QComboBox,
)
from . import icons, theme
from .ui_control_style import site_font_family

INK, MUTED, ACCENT = "#212c36", "#4f5c67", "#38556E"
CHECKS = {"ok": ("✓ Проверено", "#1B674D"), "partial": ("△ Частично", "#824C09"),
          "error": ("× Сбой", "#A32B36")}
CSS = """
QPushButton, QToolButton, QLineEdit, QComboBox {
 background:white; color:#212c36; border:1px solid #68747F; border-radius:7px;
 min-height:24px; padding:5px 9px; font-size:14px; }
QPushButton:hover,QToolButton:hover {background:#edf1f4;border-color:#637684}
QPushButton:checked,QListWidget::item:selected {color:#38556E;background:#E9F0F8;font-weight:bold}
QPushButton#deskPrimary {background:#38556E;color:white;font-weight:bold}
QPushButton#deskPrimary:hover {background:#293E59}
QPushButton:disabled,QToolButton:disabled {background:#e6ebef;color:#53616c}
QPushButton:focus,QToolButton:focus,QComboBox:focus,QLineEdit:focus,QListWidget:focus {
 border:3px solid #1165ac; padding:3px 7px }
QLabel {color:#4f5c67;font-size:13px;background:transparent}
QLabel#deskHeading {color:#212c36;font-size:23px;font-weight:bold}
QTableWidget,QListWidget,QTextBrowser {background:white;color:#212c36;border:1px solid #d4dce2;
 border-radius:7px;selection-background-color:#E9F0F8;selection-color:#212c36}
QHeaderView::section {background:#303e4b;color:white;padding:7px 5px;
 border:none;font-size:13px;font-weight:bold}
QListWidget::item {padding:9px 6px;border-bottom:1px solid #d4dce2}
QWidget#deskRail {background:white;border:1px solid #d4dce2;border-radius:7px}
QWidget#deskRail QPushButton {border-color:transparent;text-align:left}
QWidget#deskRail QPushButton:focus {border-color:#1165ac}
"""


def button(parent, label, slot, icon="", primary=False):
    b = QPushButton(label, parent)
    b.setAutoDefault(False)
    b.setAccessibleName(label)
    b.setToolTip(label)
    b.setFocusPolicy(Qt.StrongFocus)
    b.clicked.connect(lambda checked=False: slot())
    if primary:
        b.setObjectName("deskPrimary")
    if icon:
        b.setProperty("desktopIcon", icon)
        b.setIcon(icons.icon(icon))
        b.setIconSize(QSize(17, 17))
    return b


def bar(parent):
    widget = QWidget(parent)
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(7)
    return widget, layout


def pair(index, col):
    return index.siblingAtColumn(col).data() or ""


class Rows(QStyledItemDelegate):
    """Presentation only. Sort keys, row IDs and context targets remain unchanged."""
    def __init__(self, desktop, journal=False):
        super().__init__(desktop)
        self.desk, self.journal = desktop, journal
        self.fonts = []
        for size, weight in [(14, True), (13, False)]:
            f = QFont(desktop.family)
            f.setPixelSize(size)
            f.setBold(weight)
            self.fonts.append(f)
        self.metrics = [QFontMetrics(f) for f in self.fonts]

    def lines(self, idx):
        c = idx.column()
        get = lambda n: pair(idx, n)
        if self.journal:
            return {0: (get(0).replace(" ", "\n", 1), "", MUTED),
                    4: (get(4), get(5), INK), 2: (get(2), get(3), ACCENT)}.get(c, (get(c), "", INK))
        if c == 0:
            first, _, second = get(0).partition(" ")
            return first or "Нет даты", second, INK
        if c == 1:
            if self.desk.by_client:
                return get(11) or get(2) or "Стороны не указаны", get(6), INK
            return get(1) or "Доверитель не указан", get(11) or get(2), INK
        if c == 5:
            return get(5) or "Без номера", get(4), ACCENT
        if c == 9:
            category = get(7)
            if "(" in category and category.endswith(")"):
                category = category.rsplit("(", 1)[1][:-1]
            detail = " · ".join(filter(None, [get(8), category]))
            if self.desk.ct.table.isColumnHidden(19):
                deadline = idx.data(Qt.ItemDataRole.AccessibleDescriptionRole)
                if deadline:
                    detail = "\n".join(filter(None, [deadline, detail]))
            return get(9) or "Не указано", detail, INK
        if c == 19:
            from . import deadlines as DL
            due = self.desk._near.get(idx.data(Qt.UserRole))
            n = DL.days_left(due["due_date"]) if due else None
            text = get(19).split(" ")[0] or "Нет срока"
            if n is not None and n < 0:
                return text, "! Просрочено", "#A32B36"
            if n is not None and n <= 3:
                return text, "△ Скоро", "#824C09"
            return text, "", MUTED
        key = getattr(self.desk.ct.table.item(idx.row(), c), "key", "")
        label, color = CHECKS.get(key, ("○ Нет данных", MUTED))
        if get(c) not in ("", "частично", "сбой", "✓", "⚠ частично", "✗ сбой"):
            label, color = get(c), "#824C09"
        return label, get(13), color

    @staticmethod
    def flags(metrics, text, width):
        return (Qt.TextWrapAnywhere if any(metrics.horizontalAdvance(word) > width
                                          for word in text.split()) else Qt.TextWordWrap)

    def height(self, idx, width):
        if idx.data(Qt.UserRole) is None and not self.journal:
            return 42
        return max(52, 14 + sum(m.boundingRect(QRect(0, 0, max(10, width-20), 100000),
                self.flags(m, s, width-20), s).height()+2
                for m, s in zip(self.metrics, self.lines(idx)[:2]) if s))

    def paint(self, p, opt, idx):
        if idx.data(Qt.UserRole) is None and not self.journal:
            return super().paint(p, opt, idx)
        p.save()
        r = opt.rect
        p.setClipRect(r)
        selected = bool(opt.state & QStyle.State_Selected)
        colors = self.desk.colors
        def tone(key):
            return QColor(colors.get(key, key))
        p.fillRect(r, tone("#E9F0F8" if selected else "#edf1f4" if opt.state & QStyle.State_MouseOver else "#ffffff"))
        if selected and idx.column() == 0:
            p.fillRect(r.left(), r.top(), 4, r.height(), tone(ACCENT))
        p.setPen(tone("#d4dce2"))
        p.drawLine(r.bottomLeft(), r.bottomRight())
        if opt.state & QStyle.State_HasFocus:
            p.setPen(tone("#1165ac"))
            p.drawRect(r.adjusted(1, 1, -2, -2))
        one, two, color = self.lines(idx)
        y = r.top()+6
        for i, s in enumerate((one, two)):
            if not s:
                continue
            p.setFont(self.fonts[i])
            ink = tone(MUTED if i and idx.column() != 19 else color)
            if selected and colors:
                ink = QColor(theme.color("selText", opt.palette.highlightedText().color().name()))
            p.setPen(ink)
            rect = QRect(r.left()+9, y, max(10, r.width()-20), 100000)
            flags = self.flags(self.metrics[i], s, rect.width())
            p.drawText(rect, flags, s)
            y += self.metrics[i].boundingRect(rect, flags, s).height()+2
        p.restore()


class Desktop(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.ct, self.jt = ct, jt = window.cases_tab, window.changes_tab
        self.nav, self.tabs = nav, tabs = window.navigation, window.tabs
        if "IBM Plex Sans" not in QFontDatabase.families():
            for name in ("IBMPlexSans_400Regular.ttf", "IBMPlexSans_700Bold.ttf"):
                file = Path(__file__).parent / "desk_fonts" / name
                if file.is_file():
                    QFontDatabase.addApplicationFont(str(file))
        self.family = ("IBM Plex Sans" if "IBM Plex Sans" in QFontDatabase.families()
                       else site_font_family())
        self.colors = {}
        self._near = {}
        self.by_client = False
        self.client = None
        self.expanded = False
        self.pending = QTimer(self)
        self.pending.setSingleShot(True)
        self.pending.timeout.connect(self.fit)
        self.original = []
        self.delegates = [Rows(self), Rows(self, True)]
        for tab in (ct, jt):
            t = tab.table
            self.original.append((t.itemDelegate(), t.horizontalHeader().saveState(),
                                  [t.horizontalHeaderItem(i).text() for i in range(t.columnCount())]))
            t.viewport().installEventFilter(self)
            t.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            t.model().layoutChanged.connect(self.queue)
        header = nav.button.parentWidget()
        self.modes = []
        nav.title.hide()
        for i, text in enumerate(("Реестр", "Изменения", "Доверители")):
            b = button(header, text, lambda i=i: self.mode(i))
            b.setCheckable(True)
            self.modes.append(b)
            header.layout().insertWidget(i+1, b)
        self.shell, body = bar(nav)
        nav.layout().removeWidget(tabs)
        nav.layout().addWidget(self.shell, 1)
        body.addWidget(tabs, 1)
        self.rail = QWidget(self.shell)
        self.rail.setObjectName("deskRail")
        self.rail_layout = QVBoxLayout(self.rail)
        self.rail_layout.setContentsMargins(5, 5, 5, 5)
        self.rail_layout.setSpacing(4)
        self.rail_items = []
        self.toggle = button(self.rail, "Панель", self.toggle_rail, "pane_show")
        self.rail_layout.addWidget(self.toggle)
        for i in range(tabs.count()):
            page = tabs.widget(i)
            title = tabs.tabText(i)
            b = button(self.rail, title, lambda page=page: nav._select(page))
            b.setIcon(tabs.tabIcon(i))
            self.rail_layout.addWidget(b)
            self.rail_items.append((page, b, title))
        self.rail_layout.addStretch()
        body.addWidget(self.rail)
        self.esc = QShortcut(Qt.Key_Escape, self.rail)
        self.esc.setContext(Qt.WidgetWithChildrenShortcut)
        self.esc.activated.connect(self.collapse)
        self.shell.installEventFilter(self)
        self.build_registry()
        self.build_journal()
        ct._desktop = jt._desktop = self
        self.apply_theme()
        self.standard(False)
        tabs.currentChanged.connect(self.sync)
        self.sync()
        ct.refresh()
        self.journal_updated()

    def apply_theme(self):
        """Use the approved light layout or inherit the current application's colors."""
        light = theme.current() == "courtmonitor_light"
        from PySide6.QtWidgets import QApplication
        palette = QApplication.palette()
        self.colors = {} if light else {
            INK: theme.color("text", palette.text().color().name()),
            MUTED: theme.color("muted", palette.text().color().name()),
            ACCENT: theme.color("accentText", palette.text().color().name()),
            "#ffffff": theme.color("surface", palette.base().color().name()),
            "#edf1f4": theme.color("paneHover", palette.alternateBase().color().name()),
            "#E9F0F8": theme.color("sel", palette.highlight().color().name()),
            "#d4dce2": theme.color("line", palette.mid().color().name()),
            "#1165ac": theme.color("focus", palette.highlight().color().name()),
            "#1B674D": theme.color("okText", "#1B674D"),
            "#824C09": theme.color("warningText", "#824C09"),
            "#A32B36": theme.color("danger", "#A32B36"),
        }
        self.css = ('* {font-family:"' + self.family + '";}\n' + CSS) if light else ""
        for widget in (self.ct, self.jt, self.nav.button.parentWidget(), self.rail):
            widget.setStyleSheet(self.css)
        for key, chip in getattr(self.w, "_chips", {}).items():
            fg = "#A32B36" if key == "failed" else ACCENT
            chip.setStyleSheet(("QPushButton {background:#f4f6f8;color:"+fg+
                               ";border:1px solid #d4dce2;border-radius:6px;padding:4px 8px}"
                               "QPushButton:hover {background:#E9F0F8}"
                               "QPushButton:focus {border:2px solid #1165ac}") if light else "")
        self.info.setStyleSheet("QTextBrowser {padding:8px; color:#212c36; font-size:14px}" if light else "")
        for panel in (self.ct, self.jt):
            for b in panel.findChildren(QPushButton):
                icon = b.property("desktopIcon")
                if icon:
                    color = ("#ffffff" if b is self.add else INK) if light else theme.color("icon", "")
                    b.setIcon(icons.icon(icon, color))
        for delegate in self.delegates:
            for f in delegate.fonts:
                f.setFamily(self.family if light else self.ct.font().family())
            delegate.metrics = [QFontMetrics(f) for f in delegate.fonts]
        self.describe()
        self.queue()

    def build_registry(self):
        ct = self.ct
        panel = ct.table.parentWidget()
        lay = panel.layout()
        lay.setContentsMargins(12, 7, 8, 6)
        lay.setSpacing(6)
        self.top, top = bar(panel)
        self.title = QLabel("Дела")
        self.title.setObjectName("deskHeading")
        top.addWidget(self.title, 1)
        self.top.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.title.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.count = QLabel()
        top.addWidget(self.count)
        top.addStretch()
        self.actions = {}
        for tb in (ct.tb, ct.secondary_toolbar):
            for a in tb.actions():
                if a.text() and a.isVisible():
                    self.actions.setdefault(a.text(), a)
        def direct(layout, name, text, icon, primary=False):
            a = self.actions[name]
            b = button(panel, text, a.trigger, icon, primary)
            b.setToolTip(a.toolTip())
            def sync():
                b.setEnabled(a.isEnabled())
                b.setVisible(a.isVisible())
            a.changed.connect(sync)
            sync()
            layout.addWidget(b)
            return b
        self.cal = button(panel, "Календарь", self.calendar, "calendar")
        top.addWidget(self.cal)
        self.all = direct(top, "Проверить все", "Проверить все", "refresh")
        self.batch = direct(top, "Добавить несколько…", "Пакетом", "add_many")
        self.link = button(panel, "По ссылке", lambda: ct.add_case(focus_link=True), "link")
        top.addWidget(self.link)
        self.add = direct(top, "Добавить дело", "Добавить дело", "add", True)
        lay.insertWidget(0, self.top)
        self.bottom, bottom = bar(panel)
        self.card = direct(bottom, "Изменить", "Карточка", "edit")
        self.folder = direct(bottom, "Папка дела", "Папка дела", "folder")
        self.one = direct(bottom, "Проверить выбранное", "Проверить дело", "check_one")
        self.more = QPushButton("Ещё")
        menu = QMenu(self.more)
        self.full = menu.addAction("Все столбцы и панели")
        self.full.setCheckable(True)
        self.full.toggled.connect(self.standard)
        menu.addSeparator()
        if hasattr(ct, "more_actions"):
            menu.addActions(ct.more_actions.menu().actions())
        else:
            menu.addActions(list(self.actions.values()))
        for a in ct.tb.actions():
            if a.toolTip() == "Показать или скрыть боковую панель действий":
                menu.addAction("Панель задач", a.trigger)
        self.more.setMenu(menu)
        bottom.addWidget(self.more)
        bottom.addStretch()
        lay.addWidget(self.bottom)
        self.center, middle = bar(panel)
        lay.removeWidget(ct.table)
        lay.insertWidget(lay.indexOf(self.bottom), self.center, 1)
        self.clients = QListWidget()
        self.clients.setAccessibleName("Доверители по точному значению поля")
        self.clients.setWordWrap(True)
        self.clients.setTextElideMode(Qt.ElideNone)
        self.clients.setResizeMode(QListWidget.Adjust)
        self.clients.setUniformItemSizes(False)
        self.clients.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.clients.setFixedWidth(268)
        self.clients.hide()
        self.clients.currentItemChanged.connect(self.pick)
        middle.addWidget(self.clients)
        middle.addWidget(ct.table, 1)
        self.select = QComboBox()
        self.select.setAccessibleName("Доверитель")
        self.select.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.select.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.select.currentIndexChanged.connect(self.pick_small)
        self.select.hide()
        lay.insertWidget(lay.indexOf(self.center), self.select)
        for group in ct.responsive_filters.groups:
            group.layout().setDirection(QBoxLayout.TopToBottom)
            group.layout().setSpacing(2)
        ct.sort_f.setMinimumWidth(246)
        ct.filter.setPlaceholderText("Номер, УИД, суд…")
        ct.tb.hide()
        ct.secondary_toolbar.hide()
        if hasattr(ct, "_pane_layout"):
            ct._pane_layout.removeWidget(ct.pane.frame)
            ct._pane_layout.addWidget(ct.pane.frame)
            ct.pane.frame.hide()

    def build_journal(self):
        jt = self.jt
        box, layout = bar(jt)
        jt.layout().removeWidget(jt.table)
        jt.layout().addWidget(box, 1)
        layout.addWidget(jt.table, 3)
        self.summary = QWidget()
        side = QVBoxLayout(self.summary)
        side.setContentsMargins(0, 0, 0, 0)
        self.info = QTextBrowser()
        self.info.setAccessibleName("Сведения о деле")
        self.info.setOpenLinks(False)
        side.addWidget(self.info)
        self.jbuttons = []
        for name, key, icon in (("Карточка", "card", "edit"), ("Папка дела", "folder", "folder"),
                                ("Показать в реестре", "list", "cases")):
            b = button(self.summary, name, lambda key=key: jt._go(key), icon)
            self.jbuttons.append(b)
            side.addWidget(b)
        check = button(self.summary, "Проверить дело", self.check_journal, "check_one")
        self.jbuttons.append(check)
        side.addWidget(check)
        layout.addWidget(self.summary, 2)
        self.journal_box = box
        self.jtitle = QLabel("Журнал изменений")
        self.jtitle.setObjectName("deskHeading")
        jt.layout().insertWidget(0, self.jtitle)
        self.jtitle.hide()
        self.jfull = QPushButton("Все столбцы")
        self.jfull.setCheckable(True)
        self.jfull.toggled.connect(self.standard)
        filters = jt.layout().itemAt(1)
        (filters.layout() or filters.widget().layout()).addWidget(self.jfull)
        jt.table.itemSelectionChanged.connect(self.describe)
        self.enter = QShortcut(Qt.Key_Return, jt.table)
        self.enter.setContext(Qt.WidgetShortcut)
        self.enter.activated.connect(lambda: jt._go("card"))

    def check_journal(self):
        from . import license as LIC
        cid = self.jt.current_case()
        if cid is None or not LIC.ui_allowed(self.ct.db) or not self.ct.db.case(cid):
            self.w.statusBar().showMessage("Дело недоступно. Проверка не запущена.")
            return
        self.mode(0)
        if (not self.ct.select_case(cid) or self.ct.current_id() != cid
                or not LIC.ui_allowed(self.ct.db) or not self.ct.db.case(cid)):
            self.w.statusBar().showMessage("Не удалось точно выбрать дело. Проверка не запущена.")
            return
        self.actions["Проверить выбранное"].trigger()

    def describe(self):
        cid = self.jt.current_case()
        c = self.ct.db.case(cid) if cid is not None else None
        for b in self.jbuttons:
            b.setEnabled(bool(c))
        if not c:
            self.info.setPlainText("Карточка недоступна" if self.jt.table.currentRow() >= 0
                                   else "Выберите запись журнала")
            return
        def value(k):
            return escape(str(c[k] or "Не указано"))
        label, color = CHECKS.get(c["check_status"], ("○ Нет данных", MUTED))
        from . import deadlines as DL
        from .hearing_slots import display
        nearest = self._near.get(cid)
        due = escape(DL.fmt(DL.parse_date(nearest["due_date"]))) if nearest else "Нет срока"
        when = escape(display(c["next_hearing"]) or "Нет даты")
        ink = self.colors.get(INK, INK)
        muted = self.colors.get(MUTED, MUTED)
        surface = self.colors.get("#edf1f4", "#edf2f6")
        color = self.colors.get(color, color)
        html = f'<h2>{value("number")}</h2><b>{value("client")}</b><p>{value("parties")}</p>'
        html += (f'<table width="100%" bgcolor="{surface}" cellpadding="6"><tr>'
                 f'<td>Заседание<br><b>{when}</b></td><td>Срок<br><b>{due}</b></td></tr></table>')
        html += '<table width="100%" cellpadding="3">'
        html += ''.join(f'<tr><td style="color:{muted}">{title}</td><td>{value(k)}</td></tr>'
                        for title, k in (("Суд", "court_name"), ("УИД", "uid"), ("Вид", "category"),
                                         ("Статус", "status"), ("Состояние", "state")))
        html += f'</table><p style="color:{color}"><b>{label}</b> · {value("last_checked")}</p>'
        if c["check_status"] in ("error", "partial"):
            html += "<p>Сведения могут быть неактуальны. Последняя полная проверка: "+value("last_ok")+"</p>"
        self.info.setHtml(html)
        self.info.verticalScrollBar().setValue(0)

    def calendar(self):
        for page, _, text in self.rail_items:
            if text == "Календарь":
                self.nav._select(page)

    def toggle_rail(self):
        self.expanded = not self.expanded
        self.layout_rail()

    def collapse(self):
        self.expanded = False
        self.layout_rail()

    def layout_rail(self):
        wide = self.expanded and self.shell.width() >= 1100
        self.rail.setFixedWidth(196 if wide else 52)
        self.toggle.setText("Свернуть" if wide else "")
        self.toggle.setIcon(icons.icon("pane_hide" if wide else "pane_show"))
        self.toggle.setAccessibleName("Свернуть панель" if wide else "Развернуть панель")
        self.toggle.setToolTip(self.toggle.accessibleName())
        for page, b, title in self.rail_items:
            i = self.tabs.indexOf(page)
            b.setVisible(i >= 0 and self.tabs.isTabVisible(i))
            b.setEnabled(i >= 0 and self.tabs.isTabEnabled(i))
            b.setText(title if wide else "")
        if self.expanded and not wide:
            self.expanded = False
            self.nav.populate()
            self.nav.menu.popup(self.toggle.mapToGlobal(self.toggle.rect().bottomLeft()))

    def mode(self, index):
        page = self.jt if index == 1 else self.ct
        if index != 1 and self.by_client != (index == 2):
            self.by_client = index == 2
            selected = self.ct.current_id()
            record = self.ct.db.case(selected) if selected is not None else None
            self.client = str(record["client"] or "").strip() if record else None
            self.ct.refresh()
        self.nav._select(page)
        self.sync()
        page.table.setFocus()

    def sync(self, *_):
        current = self.tabs.currentWidget()
        active = current in (self.ct, self.jt)
        if current is self.jt:
            if self.top.parentWidget() is not self.jt:
                self.jt.layout().insertWidget(0, self.top)
            self.title.setText("Журнал изменений")
            self.count.setText("Записей: "+str(self.jt.table.rowCount()))
        elif current is self.ct:
            if self.top.parentWidget() is self.jt:
                self.center.parentWidget().layout().insertWidget(0, self.top)
            self.title.setText("По доверителям" if self.by_client else "Дела")
        self.top.setVisible(not self.full.isChecked())
        self.rail.setVisible(active)
        self.nav.title.setVisible(not active)
        for i, b in enumerate(self.modes):
            b.setVisible(active)
            b.setChecked(active and i == (1 if current == self.jt else 2 if self.by_client else 0))
        self.layout_rail()
        self.queue()

    def filter_clients(self, rows, total, near):
        self._near = near
        self.count.setText(f"{len(rows)} из {total}")
        if not self.by_client:
            return rows
        # Exact values only. Never infer identity from initials, parties or a shared surname.
        key = lambda c: str(c["client"] or "").strip()
        counts = Counter(key(c) for c in rows)
        keys = sorted(counts, key=lambda k: (not bool(k), k.casefold()))
        if self.client not in counts:
            self.client = keys[0] if keys else None
        with QSignalBlocker(self.clients), QSignalBlocker(self.select):
            self.clients.clear()
            self.select.clear()
            for k in keys:
                label = f"{k or 'Доверитель не указан'}   ·   {counts[k]}"
                item = QListWidgetItem(label)
                item.setToolTip(label)
                fm = self.clients.fontMetrics()
                rect = fm.boundingRect(QRect(0, 0, 221, 100000), Rows.flags(fm, label, 221), label)
                item.setSizeHint(QSize(221, max(39, rect.height()+21)))
                item.setData(Qt.UserRole, k)
                self.clients.addItem(item)
                self.select.addItem(label, k)
            if keys:
                self.clients.setCurrentRow(keys.index(self.client))
                self.select.setCurrentIndex(keys.index(self.client))
        filtered = [c for c in rows if key(c) == self.client]
        self.count.setText(f"{len(filtered)} из {len(rows)}")
        return filtered

    def pick(self, item, *_):
        if item and self.by_client:
            self.client = item.data(Qt.UserRole)
            self.ct.refresh()

    def pick_small(self, i):
        if i >= 0 and self.by_client:
            self.client = self.select.itemData(i)
            self.ct.refresh()

    def updated(self):
        if self.tabs.currentWidget() is self.jt:
            self.title.setText("Журнал изменений")
            self.count.setText("Записей: "+str(self.jt.table.rowCount()))
            self.describe()
        else:
            self.title.setText("По доверителям" if self.by_client else "Дела")
        self.queue()

    def journal_updated(self):
        if self.tabs.currentWidget() is self.jt:
            self.count.setText("Записей: "+str(self.jt.table.rowCount()))
        self.describe()
        self.queue()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            if obj is self.shell:
                if self.shell.width() < 1100:
                    self.expanded = False
                self.layout_rail()
            self.queue()
        return False

    def queue(self, *_):
        self.pending.start(20)

    def standard(self, full):
        ct = self.ct
        if self.full.isChecked() != full:
            self.full.setChecked(full)
            return
        if not full and ct._header_timer.isActive():
            ct._header_timer.stop()
            ct._save_header_now()
        ct._desk_compact = not full
        ct.tb.setVisible(full)
        ct.secondary_toolbar.setVisible(full and not hasattr(ct, "pane"))
        self.summary.setVisible(not full)
        with QSignalBlocker(self.jfull):
            self.jfull.setChecked(full)
            self.jfull.setText("Компактно" if full else "Все столбцы")
        self.jtitle.setVisible(full)
        self.top.setVisible(not full)
        for i, tab in enumerate((ct, self.jt)):
            t = tab.table
            header = t.horizontalHeader()
            old, state, labels = self.original[i]
            order = (header.sortIndicatorSection(), header.sortIndicatorOrder())
            with QSignalBlocker(header):
                if full:
                    header.restoreState(state)
                    header.setSortIndicator(*order)
                    t.setHorizontalHeaderLabels(labels)
                    t.setItemDelegate(old)
                    t.verticalHeader().setDefaultSectionSize(22 if i else 32)
                    for r in range(t.rowCount()):
                        t.setRowHeight(r, 22 if i else 32)
                else:
                    self.original[i] = old, header.saveState(), labels
                    header.setSectionsMovable(False)
                    header.setStretchLastSection(False)
                    header.setSectionResizeMode(QHeaderView.Fixed)
                    t.setItemDelegate(self.delegates[i])
                t.setShowGrid(full)
        self.queue()

    def fit(self):
        narrow = self.ct.width() < 1050
        if self.tabs.currentWidget() is self.ct and self.by_client and not self.full.isChecked():
            self.title.setText("Доверители" if narrow else "По доверителям")
        self.clients.setVisible(self.by_client and not narrow)
        self.select.setVisible(self.by_client and narrow)
        width = self.tabs.width()
        self.title.setVisible(width >= (875 if self.by_client else 835))
        if width < 1010 and self.tabs.currentWidget() is self.jt:
            self.title.setText("Журнал")
            self.title.setVisible(width >= 835)
        elif self.tabs.currentWidget() is self.jt:
            self.title.setText("Журнал изменений")
        self.count.setVisible(width >= 805)
        for b in (self.cal, self.all, self.batch, self.link, self.folder, self.one):
            b.setText("" if width < 805 else b.accessibleName())
        if not self.ct._desk_compact:
            return
        self.journal_box.layout().setDirection(QBoxLayout.TopToBottom if self.jt.width() < 690 else QBoxLayout.LeftToRight)
        for i, tab in enumerate((self.ct, self.jt)):
            if self.tabs.currentWidget() is not tab:
                continue
            t = tab.table
            w = max(1, t.viewport().width())
            if i:
                cols = [(0, "Выявлено", 116), (4, "Изменение", max(138, w-251)), (2, "Дело", 130)]
            else:
                budget = max(0, w-5)
                cols = [(0, "Заседание", 112), (1, "Доверитель и стороны", 0),
                        (5, "Номер и суд", 0), (9, "Состояние", 150)]
                if w >= 1150:
                    cols.append((19, "Срок", 130))
                cols.append((18, "Проверка", 132))
                if self.by_client and w >= 780:
                    cols = [(0, "Заседание", 112), (1, "Стороны", 0),
                            (5, "Дело и суд", 0), (9, "Состояние", 150), (18, "Проверка", 132)]
                space = max(265, budget-sum(x[2] for x in cols))
                cols[1] = (1, "Стороны" if self.by_client or space < 320 else "Доверитель и стороны", round(space*.58))
                cols[2] = (5, "Номер и суд", space-round(space*.58))
            h = t.horizontalHeader()
            with QSignalBlocker(h):
                for c in range(t.columnCount()):
                    hidden = c not in {k for k, _, _ in cols}
                    if t.isColumnHidden(c) != hidden:
                        t.setColumnHidden(c, hidden)
                for pos, (c, label, size) in enumerate(cols):
                    if h.visualIndex(c) != pos:
                        h.moveSection(h.visualIndex(c), pos)
                    if t.horizontalHeaderItem(c).text() != label:
                        t.horizontalHeaderItem(c).setText(label)
                    if t.columnWidth(c) != size:
                        t.setColumnWidth(c, size)
            t.updateGeometries()
            for r in range(t.rowCount()):
                height = max(self.delegates[i].height(t.model().index(r, c), size) for c, _, size in cols)
                if t.rowHeight(r) != height:
                    t.setRowHeight(r, height)
