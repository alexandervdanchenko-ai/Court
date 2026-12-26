"""Вкладка «Сроки»: процессуальные сроки обжалования (автоматические и внесённые вручную)."""
from datetime import date, datetime

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import deadlines as DL
from .ui_windows import show_window

COLS = ["Истекает", "Осталось", "Срок", "Номер дела", "Суд", "Доверитель", "Основание", "Отметка", "Крайний день по закону"]


class _Item(QTableWidgetItem):
    def __init__(self, text, key, did):
        super().__init__("" if text is None else str(text))
        self.key = key
        self.setFlags(self.flags() & ~Qt.ItemIsEditable)
        self.setData(Qt.UserRole, did)

    def __lt__(self, other):
        try:
            return self.key < other.key
        except TypeError:
            return str(self.key) < str(other.key)


class DeadlineDialog(QDialog):
    """Срок, внесённый вручную: дело, название, дата начала и продолжительность либо сразу дата окончания."""

    def __init__(self, db, row=None, case_id=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Процессуальный срок")
        self.case = QComboBox(); self.case.setEditable(True); self.case.setInsertPolicy(QComboBox.NoInsert)
        for c in db.cases():
            self.case.addItem(f"{(c['number'] or c['uid'] or 'без номера').split('~')[0].strip()} — "
                              f"{c['court_name'] or ''} — {c['client'] or ''}", c["id"])
        self.case.completer().setFilterMode(Qt.MatchContains)
        self.title = QComboBox(); self.title.setEditable(True)
        self.title.addItems(["Апелляционная жалоба", "Частная жалоба", "Кассационная жалоба", "Возражения на жалобу",
                             "Замечания на протокол судебного заседания", "Представление доказательств",
                             "Устранение недостатков (оставлено без движения)", "Иной срок"])
        self.base = QDateEdit(QDate.currentDate()); self.base.setCalendarPopup(True); self.base.setDisplayFormat("dd.MM.yyyy")
        self.amount = QSpinBox(); self.amount.setRange(0, 999); self.amount.setValue(1)
        self.unit = QComboBox(); self.unit.addItem("месяц(ев)", "month"); self.unit.addItem("дней", "day")
        self.due = QDateEdit(QDate.currentDate()); self.due.setCalendarPopup(True); self.due.setDisplayFormat("dd.MM.yyyy")
        self.note = QLineEdit(); self.note.setPlaceholderText("норма, основание, примечание")
        for w in (self.base, self.amount, self.unit):
            (w.dateChanged if isinstance(w, QDateEdit) else w.valueChanged if isinstance(w, QSpinBox)
             else w.currentIndexChanged).connect(self._recalc)
        dur = QHBoxLayout(); dur.addWidget(self.amount); dur.addWidget(self.unit); dur.addStretch()
        f = QFormLayout()
        f.addRow("Дело:", self.case); f.addRow("Срок:", self.title); f.addRow("Начало течения (событие):", self.base)
        f.addRow("Продолжительность:", dur); f.addRow("Истекает:", self.due); f.addRow("Примечание:", self.note)
        hint = QLabel("Окончание рассчитывается без учёта нерабочих дней; его можно исправить вручную.")
        hint.setWordWrap(True)
        f.addRow("", hint)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        from PySide6.QtWidgets import QScrollArea, QWidget
        for combo in (self.case, self.title, self.unit):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)
        f.setRowWrapPolicy(QFormLayout.WrapAllRows)
        body = QWidget()
        body.setLayout(f)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setFrameShape(QScrollArea.NoFrame)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addWidget(bb)
        self.row = row
        if row is not None:
            self.case.setCurrentIndex(max(0, self.case.findData(row["case_id"]))); self.case.setEnabled(False)
            self.title.setCurrentText(row["title"] or "")
            b = DL.parse_date(row["base_date"]); d = DL.parse_date(row["due_date"])
            if b:
                self.base.setDate(QDate(b.year, b.month, b.day))
            self.amount.setValue(0)
            if d:
                self.due.setDate(QDate(d.year, d.month, d.day))
            self.note.setText(row["note"] or row["basis"] or "")
        elif case_id is not None:
            self.case.setCurrentIndex(max(0, self.case.findData(case_id)))
        if row is None:
            self._recalc()

    def _recalc(self, *_):
        if self.amount.value() == 0:
            return
        b = self.base.date().toPython()
        d = DL.due_date(b, self.amount.value(), self.unit.currentData())
        self.due.setDate(QDate(d.year, d.month, d.day))

    def values(self):
        return {"case_id": self.case.currentData(), "title": self.title.currentText().strip() or "Срок",
                "base_date": self.base.date().toString("dd.MM.yyyy"),
                "due_date": self.due.date().toPython().isoformat(), "note": self.note.text().strip()}


class DeadlinesTab(QWidget):
    calendarSourceChanged = Signal()  # only committed changes, not filtering

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.open_case = None
        self.show_f = QComboBox()
        for key, label in (("open", "Невыполненные"), ("week", "Истекают в ближайшие 7 дней"),
                           ("month", "Истекают в ближайшие 30 дней"), ("all", "Все, включая выполненные")):
            self.show_f.addItem(label, key)
        self.show_f.currentIndexChanged.connect(self.refresh)
        top = QHBoxLayout()
        for text, slot in (("Добавить срок…", self.add), ("Изменить…", self.edit), ("Выполнено / не выполнено", self.toggle_done),
                           ("Удалить", self.delete), ("Пересчитать автоматические", self.recalc)):
            b = QPushButton(text); b.clicked.connect(slot); top.addWidget(b)
        top.addStretch(); top.addWidget(QLabel("Показать:")); top.addWidget(self.show_f)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        for i, w in enumerate([85, 130, 190, 150, 220, 150, 330]):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSortIndicator(0, Qt.AscendingOrder)   # ближайшие — сверху
        self.table.doubleClicked.connect(self._open)
        self.table.setToolTip("Двойной щелчок — карточка дела")
        note = QLabel("Сроки обжалования рассчитываются автоматически по сведениям сайта суда (решение в окончательной форме, "
                      "дата рассмотрения апелляции) — без учёта нерабочих дней. Срок отмечается выполненным, когда в реестре "
                      "появляется дело следующей инстанции, на сайте — поступившая жалоба или жалоба подана через "
                      "ГАС «Правосудие». Прочие сроки добавляются вручную.")
        note.setWordWrap(True); from . import theme as _t; note.setStyleSheet(f"color:{_t.tint('#555')}")
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(note); lay.addWidget(self.table)
        self.refresh()

    def _rows(self):
        key = self.show_f.currentData()
        q = """SELECT deadlines.*, cases.number, cases.client, courts.name AS court_name FROM deadlines
               JOIN cases ON cases.id = deadlines.case_id LEFT JOIN courts ON courts.id = cases.court_id"""
        rows = self.db.conn.execute(q + ("" if key == "all" else " WHERE deadlines.done = 0") + " ORDER BY due_date").fetchall()
        if key in ("week", "month"):
            lim = 7 if key == "week" else 30
            rows = [r for r in rows if (DL.days_left(r["due_date"]) or 0) <= lim]
        return rows

    def refresh(self):
        rows = self._rows()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        today = date.today()
        for i, r in enumerate(rows):
            due = DL.parse_date(r["due_date"])
            n = DL.days_left(due, today)
            vals = [(DL.fmt(due), r["due_date"]), (DL.left_text(n) if not r["done"] else "выполнено", n if n is not None else 99999),
                    (r["title"], r["title"] or ""), ((r["number"] or "").split("~")[0].strip(), r["number"] or ""),
                    (r["court_name"], r["court_name"] or ""), (r["client"], r["client"] or ""),
                    ((r["basis"] or "") + (f"; {r['note']}" if r["note"] else ""), r["basis"] or ""),
                    ("выполнено" if r["done"] else ("авто" if r["auto"] else "вручную"), r["done"]),
                    (DL.fmt(DL.parse_date(r["legal_due"])) if r["legal_due"] and r["legal_due"] != r["due_date"] else "",
                     r["legal_due"] or "")]
            from . import theme as _t
            color = None
            if not r["done"] and n is not None:
                color = _t.tint("#F4B8B8" if n < 0 else "#FFD59A" if n <= 3 else "#FFF3C4" if n <= 7 else None)
            for col, (text, key) in enumerate(vals):
                it = _Item(text, key, r["id"])
                if color:
                    it.setBackground(QBrush(QColor(color)))
                if r["done"]:
                    it.setForeground(QBrush(QColor(_t.token("archived") or "#888888")))
                if col == 6:
                    it.setToolTip(text)
                self.table.setItem(i, col, it)
        self.table.setSortingEnabled(True)

    def current(self):
        r = self.table.currentRow()
        if r < 0 or not self.table.item(r, 0):
            return None
        did = self.table.item(r, 0).data(Qt.UserRole)
        return self.db.conn.execute("SELECT * FROM deadlines WHERE id = ?", (did,)).fetchone()

    def add(self, case_id=None):
        show_window(DeadlineDialog(self.db, case_id=case_id if isinstance(case_id, int) else None, parent=self),
                    on_accept=self._add_saved)

    def _add_saved(self, d):
        v = d.values()
        if v["case_id"] is None:
            return
        self.db.conn.execute(
            "INSERT INTO deadlines(case_id, kind, title, base_date, due_date, basis, auto, done, note, created_at) "
            "VALUES (?,?,?,?,?,?,0,0,?,?)",
            (v["case_id"], "manual", v["title"], v["base_date"], v["due_date"], "внесён вручную", v["note"],
             datetime.now().strftime("%Y-%m-%d %H:%M")))
        self.db.conn.commit()
        self.db.add_change(v["case_id"], f"{v['title']}: срок истекает {DL.fmt(DL.parse_date(v['due_date']))} (внесён вручную)",
                           "Процессуальный срок")
        self.calendarSourceChanged.emit()
        self.refresh()

    def edit(self):
        row = self.current()
        if row is None:
            return
        show_window(DeadlineDialog(self.db, row=row, parent=self), on_accept=lambda d: self._edit_saved(d, row),
                    key=("deadline", row["id"]))

    def _edit_saved(self, d, row):
        v = d.values()
        # исправленный вручную срок больше не пересчитывается автоматически
        self.db.conn.execute("UPDATE deadlines SET title = ?, base_date = ?, due_date = ?, note = ?, auto = 0 WHERE id = ?",
                             (v["title"], v["base_date"], v["due_date"], v["note"], row["id"]))
        self.db.conn.commit()
        self.calendarSourceChanged.emit()
        self.refresh()

    def toggle_done(self):
        row = self.current()
        if row is None:
            return
        self.db.conn.execute("UPDATE deadlines SET done = ? WHERE id = ?", (0 if row["done"] else 1, row["id"]))
        self.db.conn.commit()
        self.calendarSourceChanged.emit()
        self.refresh()

    def delete(self):
        row = self.current()
        if row is None:
            return
        if row["auto"]:
            QMessageBox.information(self, "Удаление", "Автоматический срок будет рассчитан снова при следующей проверке дела. "
                                    "Если он не нужен, отметьте его выполненным.")
            return
        if QMessageBox.question(self, "Удаление", f"Удалить срок «{row['title']}»?") == QMessageBox.Yes:
            self.db.conn.execute("DELETE FROM deadlines WHERE id = ?", (row["id"],))
            self.db.conn.commit()
            self.calendarSourceChanged.emit()
            self.refresh()

    def recalc(self):
        DL.refresh_all(self.db)
        self.calendarSourceChanged.emit()
        self.refresh()

    def _open(self, *_):
        row = self.current()
        if row is not None and self.open_case:
            self.open_case(row["case_id"], "card")
