"""Окно «Поиск в КонсультантПлюс»: быстрый поиск по API, фрагменты текста с найденными словами, ссылки и цитаты."""
import html
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from . import consultant as C

COLS = ["№", "Документ", "Редакция", "Банк", "Номер"]


class _Bridge(QObject):
    done = Signal(object, str)        # список документов, ошибка


def _marked(text, marks):
    out, pos = [], 0
    for b, e in sorted(m for m in marks if 0 <= m[0] < m[1] <= len(text)):
        if b < pos:
            continue
        out.append(html.escape(text[pos:b])); out.append(f"<b style='background:#fff2a8;color:#000'>{html.escape(text[b:e])}</b>")
        pos = e
    out.append(html.escape(text[pos:]))
    return "".join(out).replace("\n", "<br>")


class ConsultantWindow(QWidget):
    def __init__(self, db, parent=None, query=""):
        super().__init__(parent, Qt.Window)
        self.db = db
        self.docs = []
        self.setWindowTitle("Поиск в КонсультантПлюс")
        self.resize(1200, 780)
        self.query = QLineEdit(query)
        self.query.setPlaceholderText("Запрос, например: ст. 236 ТК РФ компенсация за задержку заработной платы")
        self.query.returnPressed.connect(self.run)
        self.limit = QSpinBox(); self.limit.setRange(1, 100); self.limit.setValue(20); self.limit.setPrefix("до ")
        self.limit.setSuffix(" док.")
        self.btn = QPushButton("Найти"); self.btn.clicked.connect(self.run)
        top = QHBoxLayout(); top.addWidget(self.query, 1); top.addWidget(self.limit); top.addWidget(self.btn)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(False)
        for i, w in enumerate([40, 560, 330, 70, 90]):
            self.table.setColumnWidth(i, w)
        self.table.itemSelectionChanged.connect(self.show_doc)
        self.table.doubleClicked.connect(self.open_doc)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        QShortcut(QKeySequence.Copy, self.table, activated=self.copy_citation)

        self.view = QTextBrowser(); self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(lambda u: QDesktopServices.openUrl(u))
        b_open = QPushButton("Открыть в КонсультантПлюс"); b_open.clicked.connect(self.open_doc)
        b_cit = QPushButton("Копировать ссылку на документ"); b_cit.clicked.connect(self.copy_citation)
        b_q = QPushButton("Копировать фрагменты"); b_q.clicked.connect(self.copy_quotes)
        b_link = QPushButton("Копировать адрес"); b_link.clicked.connect(self.copy_link)
        btns = QHBoxLayout()
        for b in (b_open, b_cit, b_q, b_link):
            btns.addWidget(b)
        btns.addStretch()
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.view); rl.addLayout(btns)
        split = QSplitter(Qt.Vertical); split.addWidget(self.table); split.addWidget(right); split.setSizes([360, 420])

        self.state = QLabel(""); self.state.setWordWrap(True)
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.state); lay.addWidget(split, 1)
        self.bridge = _Bridge(); self.bridge.done.connect(self._done)
        cfg = C.settings(db)
        if not cfg.configured:
            self.state.setText("Укажите логин и пароль API КонсультантПлюс и файлы .proto: Настройки → «КонсультантПлюс».")
        if query:
            self.run()

    # ---------- поиск ----------
    def run(self):
        q = self.query.text().strip()
        if not q or not self.btn.isEnabled():
            return
        self.btn.setEnabled(False)
        self.state.setText(f"Ищу «{q}» в КонсультантПлюс…")
        cfg, limit = C.settings(self.db), self.limit.value()

        def work():
            try:
                self.bridge.done.emit(C.search(cfg, q, limit=limit), "")
            except C.ConsultantError as ex:
                self.bridge.done.emit([], str(ex))
            except Exception as ex:  # noqa — сбой сообщается в окне, программа продолжает работу
                self.bridge.done.emit([], f"{type(ex).__name__}: {ex}")
        threading.Thread(target=work, daemon=True).start()

    def _done(self, docs, err):
        self.btn.setEnabled(True)
        if err:
            self.state.setText(err); return
        self.docs = docs
        self.table.setRowCount(len(docs))
        for r, d in enumerate(docs):
            for c, v in enumerate([str(r + 1), d.name, d.edition, d.bank, str(d.num or "")]):
                it = QTableWidgetItem(v); it.setToolTip(d.title if c in (1, 2) else v)
                self.table.setItem(r, c, it)
        self.state.setText(f"Найдено документов: {len(docs)}." if docs else "Ничего не найдено.")
        if docs:
            self.table.selectRow(0)
        else:
            self.view.clear()

    # ---------- документ ----------
    def current(self):
        r = self.table.currentRow()
        return self.docs[r] if 0 <= r < len(self.docs) else None

    def show_doc(self):
        d = self.current()
        if d is None:
            self.view.clear(); return
        parts = [f"<h3>{html.escape(d.name)}</h3>"]
        if d.edition:
            parts.append(f"<p><i>{html.escape(d.edition)}</i></p>")
        parts.append(f"<p>Банк {html.escape(d.bank)}, документ № {d.num or '—'}"
                     + (f", параграф {d.par}" if d.par else "")
                     + (f" — <a href='{html.escape(d.link)}'>открыть в КонсультантПлюс</a>" if d.link else "") + "</p>")
        if d.contents:
            parts.append(f"<p><b>Раздел:</b> {html.escape(d.contents)}</p>")
        for q in d.quotes:
            parts.append(f"<p style='margin-top:10px'><span style='color:#888'>параграф {q.par or '—'}</span><br>"
                         f"{_marked(q.text, q.marks)}</p>")
        if not d.quotes:
            parts.append("<p style='color:#888'>Фрагменты текста не получены.</p>")
        self.view.setHtml("".join(parts))

    def open_doc(self):
        d = self.current()
        if d and d.link:
            QDesktopServices.openUrl(QUrl(d.link))

    def _copy(self, text, what):
        if text:
            QApplication.clipboard().setText(text)
            self.state.setText(f"Скопировано: {what}.")

    def copy_citation(self):
        d = self.current()
        if d:
            self._copy(C.citation(d), "ссылка на документ")

    def copy_quotes(self):
        d = self.current()
        if d:
            self._copy("\n\n".join(q.text for q in d.quotes) + f"\n\n({C.citation(d)})", "фрагменты текста")

    def copy_link(self):
        d = self.current()
        if d:
            self._copy(d.link, "адрес документа")

    def menu(self, pos):
        if self.current() is None:
            return
        m = QMenu(self)
        m.addAction("Открыть в КонсультантПлюс", self.open_doc)
        m.addAction("Копировать ссылку на документ", self.copy_citation)
        m.addAction("Копировать фрагменты", self.copy_quotes)
        m.addAction("Копировать адрес", self.copy_link)
        m.exec(self.table.viewport().mapToGlobal(pos))


def open_window(db, parent=None, query=""):
    """Открыть (или вывести на передний план) окно поиска; query — сразу выполнить поиск."""
    host = parent.window() if parent is not None else None
    w = getattr(host, "_consultant_window", None) if host is not None else None
    if w is None:
        w = ConsultantWindow(db, host)
        if host is not None:
            host._consultant_window = w
    if query:
        w.query.setText(query); w.run()
    w.show(); w.raise_(); w.activateWindow()
    return w
