"""Общие элементы интерфейса: размеры окон по экрану, перечень судов с группировкой."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator

PLATFORM_TITLE = {"mos-gorsud": "mos-gorsud.ru", "sudrf": "sudrf.ru"}


def fit_to_screen(w, width=1100, height=720, frac_w=0.92, frac_h=0.88):
    """Окно не больше видимой области экрана; все надписи переносятся по словам."""
    for lbl in w.findChildren(QLabel):
        if lbl.property("nowrap"):
            continue
        if lbl.pixmap() is None or lbl.pixmap().isNull():
            lbl.setWordWrap(True)
    screen = (w.screen() if hasattr(w, "screen") and w.screen() else QGuiApplication.primaryScreen())
    if screen is None:
        w.resize(width, height)
        return
    g = screen.availableGeometry()
    ww, hh = min(width, int(g.width() * frac_w)), min(height, int(g.height() * frac_h))
    w.setMaximumSize(g.width(), g.height())
    w.resize(ww, hh)
    w.move(g.x() + (g.width() - ww) // 2, g.y() + max(0, (g.height() - hh) // 2))


def court_groups(courts):
    """Группы судов: кассационные, суды субъектов (апелляция), затем районные/городские по регионам."""
    groups = [("Высшие суды", [c for c in courts if c["level"] in ("supreme", "constitutional")]),
              ("Кассационные суды общей юрисдикции", sorted([c for c in courts if c["level"] == "cassation"],
                                                         key=lambda c: c["url"] or c["name"])),
              ("Суды субъектов РФ (апелляционная инстанция)", [c for c in courts if c["level"] == "regional"])]
    regions = []
    for c in courts:
        if c["level"] == "district" and c["region"] not in regions:
            regions.append(c["region"])
    order = {"г. Москва": 0, "Московская область": 1}
    for reg in sorted(regions, key=lambda r: (order.get(r, 2), r or "")):
        title = {"г. Москва": "г. Москва — районные суды",
                 "Московская область": "Московская область — городские и районные суды"}.get(reg, f"{reg or 'Прочие'} — суды")
        groups.append((title, sorted([c for c in courts if c["level"] == "district" and c["region"] == reg],
                                     key=lambda c: c["name"])))
    return [(t, cs) for t, cs in groups if cs]


class CourtTree(QTreeWidget):
    """Перечень судов по группам с галочками (у группы — «выбрать все в группе»).
    mode="select" — выбор судов для поиска; mode="edit" — справочник (галочки и правка сохраняются в базе)."""

    def __init__(self, db, mode="select", available=None, parent=None):
        super().__init__(parent)
        self.db, self.mode = db, mode
        self.available = available or (lambda c: True)
        self._loading = False
        cols = ["Суд", "Платформа", "Адрес сайта"] if mode == "edit" else ["Суд"]
        self.setColumnCount(len(cols)); self.setHeaderLabels(cols)
        if mode == "edit":
            self.setColumnWidth(0, 420); self.setColumnWidth(1, 120)
        self.itemChanged.connect(self._changed)
        self.reload()

    def reload(self):
        self._loading = True
        self.clear()
        for title, courts in court_groups(self.db.courts()):
            g = QTreeWidgetItem(self, [f"{title} ({len(courts)})"])
            g.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
            f = g.font(0); f.setBold(True); g.setFont(0, f)
            for c in courts:
                ok = self.available(c)
                label = c["name"] + ("" if ok or self.mode == "edit" else "  — недоступен для поиска (нет адреса сайта или сайт не sudrf.ru)")
                vals = [label, PLATFORM_TITLE.get(c["platform"], c["platform"] or ""), c["url"] or ""] if self.mode == "edit" else [label]
                it = QTreeWidgetItem(g, vals)
                it.setData(0, Qt.UserRole, c["id"])
                flags = Qt.ItemIsUserCheckable | Qt.ItemIsSelectable
                if ok or self.mode == "edit":
                    flags |= Qt.ItemIsEnabled
                if self.mode == "edit":
                    flags |= Qt.ItemIsEditable
                it.setFlags(flags)
                it.setCheckState(0, Qt.Checked if (c["enabled"] and ok) else Qt.Unchecked)
            g.setExpanded(title.startswith(("Кассац", "Суды субъектов")))
        self._loading = False

    def court_items(self):
        it = QTreeWidgetItemIterator(self)
        while it.value():
            item = it.value()
            if item.data(0, Qt.UserRole) is not None:
                yield item
            it += 1

    def checked_ids(self):
        return [i.data(0, Qt.UserRole) for i in self.court_items()
                if i.checkState(0) == Qt.Checked and i.flags() & Qt.ItemIsEnabled]

    def set_all(self, on: bool):
        for i in range(self.topLevelItemCount()):
            self.topLevelItem(i).setCheckState(0, Qt.Checked if on else Qt.Unchecked)

    def _changed(self, item, col):
        if self._loading or self.mode != "edit":
            return
        cid = item.data(0, Qt.UserRole)
        if cid is None:
            return
        if col == 0:
            name = item.text(0).split("  — ")[0].strip()
            court = self.db.court(cid)
            if name and name != court["name"]:
                self.db.update_court(cid, name=name)
            self.db.update_court(cid, enabled=1 if item.checkState(0) == Qt.Checked else 0)
        elif col == 2:
            url = item.text(2).strip()
            self.db.update_court(cid, url=url, platform="sudrf" if "sudrf.ru" in url else "mos-gorsud" if "mos-gorsud" in url else self.db.court(cid)["platform"])


class TaskPane:
    """Панель действий слева: группы со ссылками-действиями и блок «Подробно».
    В оформлении XP — «панель задач» проводника; в фирменном — тёмная боковая панель со значками."""

    def __init__(self, width=None):
        from . import theme
        self.seal = theme.is_branded()
        width = width or (262 if self.seal else 215)
        from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget
        self.frame = QFrame(); self.frame.setObjectName("taskpane"); self.frame.setFixedWidth(width)
        inner = QWidget()
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(*((10, 14, 10, 12) if self.seal else (10, 10, 10, 10)))
        self.lay.setSpacing(16 if self.seal else 12)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(inner)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer = QVBoxLayout(self.frame); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(scroll)
        self._end = None

    def _group(self, title, main=False):
        from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget
        box = QWidget(); v = QVBoxLayout(box); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(0)
        head = QLabel(title)
        head.setProperty("class", "tpHeaderMain" if main else "tpHeader")
        body = QFrame(); body.setProperty("class", "tpBodyMain" if main else "tpBody")
        bl = QVBoxLayout(body); bl.setContentsMargins(*((0, 2, 0, 2) if self.seal else (8, 6, 8, 8))); bl.setSpacing(1)
        v.addWidget(head); v.addWidget(body)
        self.lay.addWidget(box)
        return bl

    def add_group(self, title, links, main=False):
        from PySide6.QtWidgets import QPushButton
        from PySide6.QtCore import QSize
        bl = self._group(title, main)
        for text, slot, *ic in links:
            b = QPushButton(text); b.setProperty("class", "tpLink"); b.setCursor(Qt.PointingHandCursor)
            if self.seal and ic and ic[0]:
                from . import icons
                b.setIcon(icons.icon(ic[0])); b.setIconSize(QSize(16, 16))
            b.setFlat(True); b.clicked.connect(slot)
            bl.addWidget(b)

    def add_details(self, title="Подробно"):
        bl = self._group(title)
        self.details = QLabel("Выберите дело в списке."); self.details.setProperty("class", "tpText")
        self.details.setWordWrap(True); self.details.setTextFormat(Qt.RichText)
        bl.addWidget(self.details)
        return self.details

    def finish(self):
        self.lay.addStretch()


class EmptyState:
    """Пустое состояние списка по образцу Blueprint NonIdealState: крупный значок, заголовок и подсказка,
    что делать дальше (вместо пустой белой таблицы)."""

    def __init__(self, view, icon="empty"):
        from PySide6.QtCore import QObject
        from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
        self.view, self.icon_name = view, icon
        self.box = QWidget(view.viewport()); self.box.setObjectName("emptyStateBox")
        self.box.setAttribute(Qt.WA_TransparentForMouseEvents)
        v = QVBoxLayout(self.box); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(10)
        self.pic = QLabel(); self.pic.setAlignment(Qt.AlignCenter)
        self.label = QLabel(); self.label.setObjectName("emptyState")
        self.label.setAlignment(Qt.AlignCenter); self.label.setWordWrap(True); self.label.setProperty("nowrap", True)
        self.label.setTextFormat(Qt.RichText)
        v.addWidget(self.pic); v.addWidget(self.label)
        self.box.hide()

        class _F(QObject):
            def eventFilter(_s, obj, ev):
                from PySide6.QtCore import QEvent
                if ev.type() == QEvent.Resize:
                    self._place()
                return False
        self._f = _F(view)
        view.viewport().installEventFilter(self._f)

    def _place(self):
        vp = self.view.viewport()
        w = min(460, vp.width() - 40)
        self.box.setGeometry((vp.width() - w) // 2, max(24, vp.height() // 3 - 60), w, 150)

    def show_text(self, text):
        """Первая строка — заголовок, остальное — подсказка."""
        from html import escape
        from . import icons, theme
        title, _, rest = text.partition("\n")
        ic = icons.icon(self.icon_name, theme.color("subtle", "#8F99A8"))
        self.pic.setPixmap(ic.pixmap(40, 40))
        self.label.setText(f"<div style='font-size:16px; font-weight:600; color:{theme.color('text', '#1C2127')}'>"
                           f"{escape(title)}</div><div style='margin-top:6px'>{escape(rest).replace(chr(10), '<br>')}</div>")
        self._place(); self.box.show()

    def hide(self):
        self.box.hide()
