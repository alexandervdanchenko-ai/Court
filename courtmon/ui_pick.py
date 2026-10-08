"""Выбор дела из реестра (поиск по номеру, доверителю, суду, сторонам)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout


def case_label(c):
    num = (c["number"] or c["uid"] or "без номера").split("~")[0].strip()
    return f"№ {num} — {c['client'] or 'доверитель не указан'} — {c['court_name'] or ''}" + \
           (" (архив)" if (c["state"] or "") == "Архив" else "")


class CasePicker(QDialog):
    def __init__(self, db, title="Выбор дела", hint="", query="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.cases = db.cases()
        self.find = QLineEdit(query); self.find.setPlaceholderText("номер, УИД, доверитель, суд, стороны…")
        self.find.textChanged.connect(self._fill)
        self.list = QListWidget(); self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        if hint:
            h = QLabel(hint); h.setWordWrap(True); lay.addWidget(h)
        lay.addWidget(self.find); lay.addWidget(self.list, 1); lay.addWidget(bb)
        self.resize(720, 480)
        self._fill()

    def _fill(self):
        q = self.find.text().strip().lower().replace(" ", "")
        self.list.clear()
        for c in self.cases:
            hay = " ".join(str(c[k] or "") for k in ("number", "uid", "client", "court_name", "parties", "fi_number"))
            if q and q not in hay.lower().replace(" ", ""):
                continue
            it = QListWidgetItem(case_label(c)); it.setData(Qt.UserRole, c["id"])
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def case_id(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None


def pick_case(db, parent=None, title="Выбор дела", hint="", query="", on_pick=None):
    """Выбор дела. С on_pick(case_id) — немодальное окно (не мешает работать с другими окнами); без него —
    модальный выбор с возвратом номера дела."""
    d = CasePicker(db, title, hint, query, parent)
    if on_pick is not None:
        from .ui_windows import show_window
        show_window(d, on_accept=lambda dd: dd.case_id() and on_pick(dd.case_id()))
        return None
    return d.case_id() if d.exec() == QDialog.Accepted else None
