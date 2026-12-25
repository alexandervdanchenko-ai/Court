"""Окно «Поиск в КонсультантПлюс»: быстрый поиск по API, фрагменты текста с найденными словами, ссылки и цитаты."""
import html

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSpinBox,
    QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from . import consultant as C
from .ui_jobs import AdmissionClosed, application_jobs

COLS = ["№", "Вид", "Документ", "Источник / редакция", "Отметка"]
SECTIONS = [("all", "Все разделы"), ("law", "Законодательство"), ("court", "Судебная практика"),
            ("admin", "Административная практика"), ("consult", "Консультации"), ("forms", "Формы документов")]
SOURCES = [("", "Источник: по настройке"), ("local", "Флешка (без интернета)"), ("online", "Онлайн (браузер ego)"),
           ("api", "API (интернет)")]
SOURCE_TEXT = {"local": "флешка, без интернета", "online": "онлайн через ego", "api": "API"}


# Tickets below cover the worker and terminal GUI delivery, not lifetime of
# independent EGO/CONS windows. A global exit coordinator still needs exact
# external ownership/terminal evidence; this migration never closes them.
class _Bridge(QObject):
    done = Signal(object, str)        # список документов, ошибка
    opened = Signal(object, str)      # документ с флешки (словарь), ошибка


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
        self.section = QComboBox()
        for k, t in SECTIONS:
            self.section.addItem(t, k)
        self.source = QComboBox()
        for k, t in SOURCES:
            self.source.addItem(t, k)
        self.section.setToolTip("Раздел поиска — для КонсультантПлюс на флешке и онлайн (в API разделы не выбираются)")
        self.btn = QPushButton("Найти"); self.btn.clicked.connect(self.run)
        top = QHBoxLayout(); top.addWidget(self.query, 1); top.addWidget(self.section); top.addWidget(self.source)
        top.addWidget(self.limit); top.addWidget(self.btn)
        self.doc_text = ""

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(False)
        for i, w in enumerate([40, 130, 520, 300, 150]):
            self.table.setColumnWidth(i, w)
        self.table.itemSelectionChanged.connect(self.show_doc)
        self.table.doubleClicked.connect(self.open_doc)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        QShortcut(QKeySequence.Copy, self.table, activated=self.copy_citation)

        self.view = QTextBrowser(); self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(lambda u: QDesktopServices.openUrl(u))
        b_open = QPushButton("Открыть документ"); b_open.clicked.connect(self.open_doc)
        b_open.setToolTip("API — в КонсультантПлюс через интернет; флешка — текст документа здесь (на несколько секунд "
                          "окно КонсультантПлюс выйдет на передний план)")
        b_cit = QPushButton("Копировать ссылку на документ"); b_cit.clicked.connect(self.copy_citation)
        b_q = QPushButton("Копировать фрагменты"); b_q.clicked.connect(self.copy_quotes)
        b_link = QPushButton("Копировать адрес"); b_link.clicked.connect(self.copy_link)
        b_txt = QPushButton("Копировать текст документа")
        b_txt.clicked.connect(lambda: self._copy(self.doc_text, "текст документа"))
        btns = QHBoxLayout()
        for b in (b_open, b_cit, b_q, b_link, b_txt):
            btns.addWidget(b)
        btns.addStretch()
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.view); rl.addLayout(btns)
        split = QSplitter(Qt.Vertical); split.addWidget(self.table); split.addWidget(right); split.setSizes([360, 420])

        self.state = QLabel(""); self.state.setWordWrap(True)
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.state); lay.addWidget(split, 1)
        self.bridge = _Bridge(); self.bridge.done.connect(self._done); self.bridge.opened.connect(self._opened)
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
        limit, section, source = self.limit.value(), self.section.currentData(), self.source.currentData() or None
        db_path = getattr(self.db, "path", None)
        if self.db is not None and db_path is None:
            self.state.setText("Поиск недоступен: не определён путь к базе.")
            return
        self.btn.setEnabled(False)
        self.state.setText(f"Ищу «{q}» в КонсультантПлюс…")
        bridge = self.bridge

        def work():
            worker_db = None
            try:
                if db_path is not None:
                    from .db import Database
                    worker_db = Database(db_path)
                # Retain the configured source order inside an admitted job;
                # a denied/unknown admission never calls search_any at all.
                docs, src = C.search_any(worker_db, q, section=section, limit=limit, source=source)
                for d in docs:
                    d.raw = dict(d.raw or {}, _source=src)
                return docs
            finally:
                if worker_db is not None:
                    worker_db.conn.close()

        def done(result, error):
            if error is None:
                bridge.done.emit(result, "")
            else:
                message = str(error) if isinstance(error, C.ConsultantError) else f"{type(error).__name__}: {error}"
                bridge.done.emit([], message)

        try:
            application_jobs().start(work, on_done=done, name="consultant-search")
        except AdmissionClosed:
            self.btn.setEnabled(True)
            self.state.setText("Новый поиск сейчас недоступен. Повторите позже.")
        except RuntimeError:
            self.btn.setEnabled(True)
            self.state.setText("Запуск поиска не подтверждён. Повтор автоматически не выполнен.")

    def _done(self, docs, err):
        self.btn.setEnabled(True)
        if err:
            self.state.setText(err); return
        self.docs = docs
        self.table.setRowCount(len(docs))
        for r, d in enumerate(docs):
            for c, v in enumerate([str(r + 1), d.kind, d.name, d.edition, d.status or (d.bank and f"{d.bank} № {d.num}")]):
                it = QTableWidgetItem(v or ""); it.setToolTip(d.title if c in (2, 3) else (v or ""))
                self.table.setItem(r, c, it)
        src = SOURCE_TEXT.get(docs[0].origin, "API") if docs else ""
        self.state.setText(f"Найдено документов: {len(docs)} ({src})." + (" Двойной щелчок — текст документа."
                           if docs and docs[0].origin in ("local", "online") else "") if docs else "Ничего не найдено.")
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
        parts = [f"<p style='color:#888'>{html.escape(d.kind)}</p>"] if d.kind else []
        parts.append(f"<h3>{html.escape(d.name)}</h3>")
        if d.status:
            parts.append(f"<p style='color:#c0392b'><b>{html.escape(d.status)}</b></p>")
        if d.edition:
            parts.append(f"<p><i>{html.escape(d.edition)}</i></p>")
        if d.origin != "local":
            parts.append(f"<p>Банк {html.escape(d.bank)}, документ № {d.num or '—'}"
                         + (f", параграф {d.par}" if d.par else "")
                         + (f" — <a href='{html.escape(d.link)}'>открыть в КонсультантПлюс</a>" if d.link else "") + "</p>")
        for k, v in (d.annotation or {}).items():
            parts.append(f"<p><b>{html.escape(k)}:</b> {html.escape(v)}</p>")
        if d.contents:
            parts.append(f"<p><b>Раздел:</b> {html.escape(d.contents)}</p>")
        for q in d.quotes:
            parts.append(f"<p style='margin-top:10px'>" + (f"<span style='color:#888'>параграф {q.par}</span><br>"
                         if q.par else "") + f"{_marked(q.text, q.marks)}</p>")
        if not d.quotes:
            parts.append("<p style='color:#888'>Фрагменты текста не получены.</p>")
        self.view.setHtml("".join(parts))

    def open_doc(self):
        d = self.current()
        if d is None:
            return
        try:
            jobs = application_jobs()
            if not jobs.accepting():
                raise AdmissionClosed("GUI admission closed")
        except AdmissionClosed:
            self.state.setText("Новое открытие документа сейчас недоступно.")
            return
        bridge = self.bridge

        def done(result, error):
            if error is None:
                bridge.opened.emit(result, "")
            else:
                message = str(error) if isinstance(error, C.ConsultantError) else f"{type(error).__name__}: {error}"
                bridge.opened.emit(None, message)

        def start(work):
            try:
                jobs.start(work, on_done=done, name="consultant-open")
            except AdmissionClosed:
                self.state.setText("Новое открытие документа сейчас недоступно.")
            except RuntimeError:
                self.state.setText("Запуск открытия не подтверждён. Повтор автоматически не выполнен.")

        if d.origin == "online":
            self.state.setText("Загружаю документ из КонсультантПлюс онлайн…")
            bank, num, label, name = d.bank, d.num, d.label, d.name

            def work_online():
                from .kplus_online import Online
                doc = Online().document(bank, num, label)
                return {"title": name, "text": doc["text"],
                        "warning": "загружено начало большого документа" if doc.get("truncated") else ""}

            start(work_online)
            return
        if d.origin != "local":
            if d.link:
                QDesktopServices.openUrl(QUrl(d.link))
            return
        db_path, idx, name = getattr(self.db, "path", None), d.index, d.name
        if self.db is not None and db_path is None:
            self.state.setText("Открытие недоступно: не определён путь к базе.")
            return
        self.state.setText(f"Открываю документ № {idx} в КонсультантПлюс на флешке…")

        def work():
            from .kplus_local import KPlus
            from .db import Database
            worker_db = Database(db_path) if db_path is not None else None
            try:
                return KPlus(worker_db).open_result(idx, expect=name)
            finally:
                if worker_db is not None:
                    worker_db.conn.close()

        start(work)

    def _opened(self, doc, err):
        if err:
            self.state.setText(err); return
        self.doc_text = doc.get("text", "")
        self.state.setText(f"Открыт: {doc['title']} ({len(self.doc_text)} знаков)" + (f". {doc['warning']}"
                           if doc.get("warning") else ""))
        body = html.escape(self.doc_text[:400000]).replace("\n", "<br>")
        self.view.setHtml(f"<h3>{html.escape(doc['title'])}</h3>" + body)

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
