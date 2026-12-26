"""Отдельное окно «Телефонный справочник судов»: контакты, подразделения, судьи, помощники и секретари
судов, в которых есть дела (сведения с сайтов судов, см. phonebook.py)."""
import html
import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QHeaderView, QMenu, QMessageBox, QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from . import phonebook as PB

COLS = ["Суд", "Раздел", "ФИО", "Должность", "Телефон", "Кабинет", "Примечание", "Страница сайта"]
ALL = -1


def _h(s):
    return html.escape(str(s or ""))


class PhonebookWindow(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent, Qt.Window)
        self.db, self.svc = db, service
        self.setWindowTitle("Телефонный справочник судов")
        self.resize(1300, 820)
        self.courts = QListWidget()
        self.courts.setWordWrap(True)
        self.courts.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.courts.currentItemChanged.connect(lambda *_: self.show_court())
        self.header = QTextBrowser(); self.header.setOpenLinks(False)
        self.header.anchorClicked.connect(lambda u: __import__("courtmon.browser", fromlist=["x"]).open_link(u, self.db, allow_local=False))
        self.header.setMinimumHeight(48)
        self.header.setMaximumHeight(120)
        self.find = QLineEdit(); self.find.setPlaceholderText("ФИО, должность, отдел, телефон, кабинет… (поиск по всем судам — «Все суды»)")
        self.find.textChanged.connect(self.show_court)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for i, label in enumerate(COLS):
            self.table.horizontalHeaderItem(i).setToolTip(label)
        self.table.setWordWrap(True)
        self.table.doubleClicked.connect(self.copy_row)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        QShortcut(QKeySequence.Copy, self.table, activated=self.copy_row)
        self.state = QLabel(""); self.state.setWordWrap(True)
        self.state.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        btns = QHBoxLayout()
        self.b_one = QPushButton("Обновить выбранный суд"); self.b_one.clicked.connect(self.update_one)
        self.b_all = QPushButton("Обновить все суды"); self.b_all.clicked.connect(self.update_all)
        b_site = QPushButton("Открыть сайт суда"); b_site.clicked.connect(self.open_site)
        b_xls = QPushButton("В Excel…"); b_xls.clicked.connect(self.export_excel)
        for b in (self.b_one, self.b_all, b_site, b_xls):
            btns.addWidget(b)
        btns.addStretch()
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.header); rl.addWidget(self.find); rl.addWidget(self.table)
        self.split = QSplitter(Qt.Horizontal); self.split.addWidget(self.courts); self.split.addWidget(right); self.split.setSizes([330, 970]); self.split.setChildrenCollapsible(False)
        lay = QVBoxLayout(self)
        note = QLabel("Сведения берутся с официальных сайтов судов (sudrf.ru; суды г. Москвы — портал mos-gorsud.ru: "
                      "контакты, судьи, аппараты судей — помощники и секретари) в окне браузера программы (том же, что "
                      "и для ГАС «Правосудие») и обновляются автоматически раз в неделю, пока это окно браузера открыто. "
                      "Двойной щелчок по строке — скопировать её. Судьи, у которых есть наши дела, выделены.")
        full_note = note.text()
        note.setText("Справочник официальных сайтов судов. Обновление раз в неделю при открытом браузере. "
                     "Двойной щелчок копирует строку; судьи с нашими делами выделены.")
        note.setToolTip(full_note); note.setAccessibleDescription(full_note)
        note.setWordWrap(True)
        lay.addWidget(note); lay.addLayout(btns); lay.addWidget(self.state); lay.addWidget(self.split, 1)
        self.svc.phonebook_status.connect(self.state.setText)
        self.svc.phonebook_done.connect(self.reload)
        self.reload()
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 1300, 820)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "split"):
            return
        narrow = self.width() < 850
        orientation = Qt.Vertical if narrow else Qt.Horizontal
        if self.split.orientation() != orientation:
            self.split.setOrientation(orientation)
            self.header.setMaximumHeight(80 if narrow else 120)
            self.split.setSizes([55, 400] if narrow else [330, 970])

    # ---------- данные ----------
    def _judges(self):
        """{court_id: {ключ судьи: [номера дел]}} по делам в реестре."""
        out = {}
        for r in self.db.conn.execute("SELECT court_id, judge, number FROM cases WHERE COALESCE(judge, '') != ''"):
            k = PB.judge_key(r["judge"])
            if k:
                out.setdefault(r["court_id"], {}).setdefault(k, []).append(r["number"] or "")
        return out

    def reload(self, *_):
        cur = self.current()
        self.courts.blockSignals(True)
        self.courts.clear()
        it = QListWidgetItem("Все суды — поиск по справочнику"); it.setData(Qt.UserRole, ALL)
        it.setToolTip(it.text()); self.courts.addItem(it)
        self.rows = {}
        for cid, name, url, n in PB.courts_with_cases(self.db):
            r = PB.load(self.db, cid)
            self.rows[cid] = (name, url, n, r)
            count = len(PB.all_entries(r["data"])) if r and r.get("data") else 0
            it = QListWidgetItem(f"{name}\n   " + (f"дел: {n}; " if n else "дел нет; ")
                                 + (f"записей: {count}, обновлено {r['updated_at']}" if r and r.get("updated_at")
                                    else "сведения ещё не загружены"))
            it.setData(Qt.UserRole, cid)
            if not r or not r.get("updated_at"):
                it.setForeground(QBrush(QColor("#888888")))
            if r and r.get("error"):
                it.setToolTip("Последнее обновление не удалось: " + r["error"])
            it.setToolTip(it.toolTip() or it.text()); self.courts.addItem(it)
        self.courts.blockSignals(False)
        for i in range(self.courts.count()):
            if self.courts.item(i).data(Qt.UserRole) == cur:
                self.courts.setCurrentRow(i); break
        else:
            self.courts.setCurrentRow(1 if self.courts.count() > 1 else 0)
        last = self.db.get_setting("phonebook_last", "")
        if last and not self.state.text():
            self.state.setText(f"Последнее обновление справочника: {last}.")
        self.show_court()

    def current(self):
        it = self.courts.currentItem()
        return it.data(Qt.UserRole) if it else None

    def select_court(self, court_id):
        for i in range(self.courts.count()):
            if self.courts.item(i).data(Qt.UserRole) == court_id:
                self.courts.setCurrentRow(i); return True
        return False

    def show_court(self, *_):
        cid = self.current()
        if cid is None:
            return
        q = self.find.text().strip().lower()
        qd = re.sub(r"\D", "", q)
        judges = self._judges()
        ids = list(self.rows) if cid == ALL else [cid]
        self.table.setColumnHidden(0, cid != ALL)
        self.header.setHtml(self._header_html(cid))
        rows = []
        for c in ids:
            name, url, n, r = self.rows.get(c, ("", "", 0, None))
            for e in PB.all_entries((r or {}).get("data") or {}):
                text = " ".join(str(e.get(k, "")) for k in ("section", "name", "position", "phone", "room", "note", "page")).lower()
                if q and q not in text and not (len(qd) >= 3 and qd in re.sub(r"\D", "", e.get("phone", ""))):
                    continue
                if cid == ALL and not q:
                    continue            # «Все суды» — только результаты поиска
                rows.append((c, name, e, judges.get(c, {}).get(PB.judge_key(e.get("name", "")))))
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        bold = QFont(); bold.setBold(True)
        for i, (c, court, e, cases) in enumerate(rows):
            vals = [court, e.get("section"), e.get("name"), e.get("position"), e.get("phone"), e.get("room"),
                    e.get("note"), e.get("page")]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(str(v or ""))
                item.setToolTip(str(v or ""))
                if j == 7:
                    item.setData(Qt.UserRole, e.get("url"))
                    item.setToolTip(e.get("url") or "")
                if cases:
                    item.setBackground(QBrush(QColor("#FFF3C4")))
                    item.setToolTip((item.toolTip() + "\n" if item.toolTip() else "") +
                                    "Наши дела у этого судьи: " + ", ".join(cases))
                    if j == 2:
                        item.setFont(bold)
                self.table.setItem(i, j, item)

    def _header_html(self, cid):
        if cid == ALL:
            total = sum(len(PB.all_entries((r or {}).get("data") or {})) for _n, _u, _c, r in self.rows.values())
            return (f"<b>Все суды</b>: {len(self.rows)}, записей в справочнике: {total}.<br>"
                    "Введите ФИО, должность, отдел или номер телефона — будут показаны совпадения во всех судах.")
        name, url, n, r = self.rows.get(cid, ("", "", 0, None))
        data = (r or {}).get("data") or {}
        h = data.get("header") or {}
        site = data.get("site") or (url if PB.is_moscow(self.db, cid) else PB.site_root(url))
        parts = [f"<b style='font-size:14px'>{_h(name)}</b> — дел в реестре: {n}",
                 f"Сайт: <a href='{_h(site)}'>{_h(site)}</a>"]
        if h.get("address"):
            parts.append(f"Адрес: {_h(h['address'])}")
        if h.get("phones"):
            parts.append("Телефоны суда: <b>" + _h(", ".join(h["phones"])) + "</b>")
        if h.get("email"):
            parts.append(f"Эл. почта: <a href='mailto:{_h(h['email'])}'>{_h(h['email'])}</a>")
        if r and r.get("updated_at"):
            parts.append(f"Сведения обновлены: {_h(r['updated_at'])}" + (f"; проверено: {_h(r['checked_at'])}"
                                                                         if r.get("checked_at") != r.get("updated_at") else ""))
        elif r is None:
            parts.append("<i>Сведения ещё не загружены — нажмите «Обновить выбранный суд».</i>")
        if r and r.get("error"):
            parts.append(f"<span style='color:#B00000'>Последнее обновление не удалось: {_h(r['error'])}</span>")
        files = list(data.get("files") or [])
        for p in data.get("pages") or []:
            files += p.get("files") or []
        if files:
            parts.append("Файлы на сайте: " + "; ".join(f"<a href='{_h(f['url'])}'>{_h(f['name'])}</a>" for f in files[:15]))
        pages = [p for p in data.get("pages") or [] if p.get("url")]
        if pages:
            parts.append("Страницы: " + "; ".join(f"<a href='{_h(p['url'])}'>{_h(p['title'][:70])}</a>" for p in pages))
        ch = (r or {}).get("changes") or []
        if ch:
            parts.append(f"<b>Изменения ({_h(r.get('changed_at') or '')}):</b> " + "; ".join(_h(x) for x in ch[:12])
                         + (f" … и ещё {len(ch) - 12}" if len(ch) > 12 else ""))
        return "<br>".join(parts)

    # ---------- действия ----------
    def update_one(self):
        cid = self.current()
        if cid in (None, ALL):
            QMessageBox.information(self, "Справочник", "Выберите суд в списке слева."); return
        name, url, _n, _r = self.rows[cid]
        if not self.svc.phonebook_refresh([(cid, name, url)], manual=True):
            self.state.setText("Обновление уже выполняется…")

    def update_all(self):
        if not self.svc.phonebook_refresh(None, manual=True):
            self.state.setText("Обновление уже выполняется…")
        else:
            self.state.setText("Обновляю справочник по всем судам (окно браузера программы будет открыто при необходимости)…")

    def open_site(self):
        cid = self.current()
        if cid in (None, ALL):
            return
        name, url, _n, r = self.rows[cid]
        site = ((r or {}).get("data") or {}).get("site") or (url if PB.is_moscow(self.db, cid) else PB.site_root(url))
        if site:
            from .browser import open_link
            open_link(site, self.db, allow_local=False)

    def _row_text(self, row):
        vals = [self.table.item(row, j).text() for j in range(7) if self.table.item(row, j) and not self.table.isColumnHidden(j)]
        return " — ".join(v for v in vals if v)

    def copy_row(self, *_):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if rows:
            QApplication.clipboard().setText("\n".join(self._row_text(r) for r in rows))
            self.state.setText("Скопировано в буфер обмена.")

    def menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        m = QMenu(self)
        m.addAction("Копировать строку", self.copy_row)
        m.addAction("Копировать телефон", lambda: QApplication.clipboard().setText(self.table.item(row, 4).text()))
        url = self.table.item(row, 7).data(Qt.UserRole) if self.table.item(row, 7) else ""
        if url:
            m.addAction("Открыть страницу на сайте суда", lambda: __import__("courtmon.browser", fromlist=["x"]).open_link(url, self.db, allow_local=False))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def export_excel(self):
        path, _ = QFileDialog.getSaveFileName(self, "Телефонный справочник судов", "Телефонный справочник судов.xlsx",
                                              "Excel (*.xlsx)")
        if not path:
            return
        from openpyxl import Workbook
        from openpyxl.styles import Font
        wb = Workbook(); ws = wb.active; ws.title = "Справочник"
        ws.append(COLS[:7] + ["Адрес страницы"])
        for c in ws[1]:
            c.font = Font(bold=True)
        for cid, (name, _url, _n, r) in self.rows.items():
            data = (r or {}).get("data") or {}
            h = data.get("header") or {}
            if h.get("phones") or h.get("address"):
                ws.append([name, "Суд", "", h.get("address", ""), ", ".join(h.get("phones") or []), "", h.get("email", ""),
                           data.get("site", "")])
            for e in PB.all_entries(data):
                ws.append([name, e.get("section"), e.get("name"), e.get("position"), e.get("phone"), e.get("room"),
                           e.get("note"), e.get("url")])
        for col, w in zip("ABCDEFGH", [40, 30, 32, 45, 28, 10, 30, 50]):
            ws.column_dimensions[col].width = w
        ws.freeze_panes = "A2"
        try:
            wb.save(path)
        except OSError as ex:
            QMessageBox.warning(self, "Справочник", f"Не удалось сохранить файл: {ex}"); return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def open_window(db, service, parent=None, court_id=None):
    """Открыть (или вывести на передний план) окно справочника; court_id — сразу показать этот суд."""
    host = parent.window() if parent is not None else None
    w = getattr(host, "_phonebook_window", None) if host is not None else None
    if w is None:
        w = PhonebookWindow(db, service, host)
        if host is not None:
            host._phonebook_window = w
    if court_id is not None and not w.select_court(court_id):
        w.state.setText("По этому суду справочник не ведётся (сведения собираются по судам с делами на сайтах sudrf.ru "
                                 "и по судам г. Москвы на портале mos-gorsud.ru).")
    w.show(); w.raise_(); w.activateWindow()
    return w
