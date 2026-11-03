"""Окно «План к заседанию»: перечень действий по делу с отметками о выполнении."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import plan as PL


class PlanDialog(QDialog):
    COLS = ["✓", "Заседание", "Вид", "Действие", "Срок", "Источник"]

    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        self.db, self.case_id = db, case_id
        c = db.case(case_id)
        num = ((c["number"] or c["uid"] or "") if c else "").split("~")[0].strip()
        self.setWindowTitle(f"План к заседанию — № {num}")
        head = QLabel(f"<b>Дело № {num}</b> · {(c['client'] or '') if c else ''} · {(c['court_name'] or '') if c else ''}<br>"
                      f"Ближайшее заседание: <b>{PL.fmt(c['next_hearing']) if c and c['next_hearing'] else 'не назначено'}</b>")
        head.setWordWrap(True)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        for i, w in ((0, 30), (1, 120), (2, 170), (4, 85), (5, 70)):
            self.table.setColumnWidth(i, w)
        self.table.setWordWrap(True)
        self.table.itemChanged.connect(self._changed)

        self.kind = QComboBox(); self.kind.addItems(PL.KINDS); self.kind.setEditable(True)
        self.text = QLineEdit(); self.text.setPlaceholderText("Действие: например, подготовить возражения на отзыв ответчика")
        self.due = QLineEdit(); self.due.setPlaceholderText("срок ДД.ММ.ГГГГ"); self.due.setMaximumWidth(110)
        add = QPushButton("Добавить"); add.clicked.connect(self.add)
        self.text.returnPressed.connect(self.add)
        row = QHBoxLayout(); row.addWidget(self.kind); row.addWidget(self.text, 1); row.addWidget(self.due); row.addWidget(add)

        delete = QPushButton("Удалить выбранное"); delete.setProperty("class", "danger"); delete.clicked.connect(self.delete)
        hide = QPushButton("Скрыть выполненные"); hide.setCheckable(True); hide.toggled.connect(self._hide_done)
        self.hide_done = False
        close = QPushButton("Закрыть"); close.clicked.connect(self.accept)
        bl = QHBoxLayout(); bl.addWidget(delete); bl.addWidget(hide); bl.addStretch(); bl.addWidget(close)
        note = QLabel("Пункты из анализа ИИ (источник «ИИ») обновляются при повторном анализе материалов дела; "
                      "выполненные и добавленные вручную сохраняются. Двойной щелчок по тексту или сроку — изменить.")
        note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(head); lay.addWidget(self.table, 1); lay.addLayout(row); lay.addWidget(note); lay.addLayout(bl)
        self.resize(900, 520)
        self.load()

    def load(self):
        self._loading = True
        rows = PL.items(self.db, self.case_id)
        if self.hide_done:
            rows = [r for r in rows if not r["done"]]
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if r["done"] else Qt.Unchecked); chk.setData(Qt.UserRole, r["id"])
            self.table.setItem(i, 0, chk)
            for col, val, editable in ((1, PL.fmt(r["hearing"]), False), (2, r["kind"] or "", False), (3, r["text"], True),
                                       (4, PL.fmt(r["due"]), True), (5, r["source"] or "", False)):
                it = QTableWidgetItem(val)
                it.setData(Qt.UserRole, r["id"])
                if not editable:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if r["done"]:
                    f = it.font(); f.setStrikeOut(True); it.setFont(f)
                self.table.setItem(i, col, it)
        self.table.resizeRowsToContents()
        self._loading = False

    def _changed(self, it):
        if getattr(self, "_loading", False):
            return
        iid = it.data(Qt.UserRole)
        try:
            if it.column() == 0:
                PL.set_done(self.db, iid, it.checkState() == Qt.Checked)
            elif it.column() == 3:
                if it.text().strip():
                    PL.update(self.db, iid, text=it.text().strip())
            elif it.column() == 4:
                PL.update(self.db, iid, due=it.text())
        except ValueError as ex:
            QMessageBox.warning(self, "План к заседанию", str(ex))
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self.load)

    def _hide_done(self, v):
        self.hide_done = v; self.load()

    def add(self):
        text = self.text.text().strip()
        if not text:
            return
        c = self.db.case(self.case_id)
        try:
            PL.add(self.db, self.case_id, text, self.kind.currentText(), PL.fmt(c["next_hearing"]) if c else "", self.due.text())
        except ValueError as ex:
            QMessageBox.warning(self, "План к заседанию", str(ex)); return
        self.text.clear(); self.due.clear(); self.load()

    def delete(self):
        ids = {self.table.item(i.row(), 0).data(Qt.UserRole) for i in self.table.selectedIndexes()}
        if not ids or QMessageBox.question(self, "План к заседанию", f"Удалить пунктов: {len(ids)}?") != QMessageBox.Yes:
            return
        for iid in ids:
            PL.delete(self.db, iid)
        self.load()
