"""Выбор дела из реестра (поиск по номеру, доверителю, суду, сторонам)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QMessageBox


def case_label(c):
    num = (c["number"] or c["uid"] or "без номера").split("~")[0].strip()
    return f"№ {num} — {c['client'] or 'доверитель не указан'} — {c['court_name'] or ''}" + \
           (" (архив)" if (c["state"] or "") == "Архив" else "")


class CasePicker(QDialog):
    def __init__(self, db, title="Выбор дела", hint="", query="", parent=None, require_explicit=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.db = db
        self.cases = db.cases()
        self.require_explicit = require_explicit
        self.find = QLineEdit(query); self.find.setPlaceholderText("номер, УИД, доверитель, суд, стороны…")
        self.find.textChanged.connect(self._fill)
        self.list = QListWidget(); self.list.itemDoubleClicked.connect(lambda *_: self.accept())
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        self.list.itemSelectionChanged.connect(self._selection_changed)
        lay = QVBoxLayout(self)
        if hint:
            h = QLabel(hint); h.setTextFormat(Qt.PlainText); h.setWordWrap(True); lay.addWidget(h)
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
        if self.list.count() and not self.require_explicit:
            self.list.setCurrentRow(0)
        self._selection_changed()

    def _selection_changed(self):
        if self.require_explicit:
            self.ok.setEnabled(bool(self.list.selectedItems()))

    def accept(self):
        if self.require_explicit:
            cid = self.case_id()
            original = next((c for c in self.cases if c["id"] == cid), None)
            fresh = self.db.case(cid) if cid is not None else None
            if original is None:
                return
            keys = ("court_id", "court_name", "number", "uid", "client", "url")
            if fresh is None or any(fresh[k] != original[k] for k in keys):
                self.cases = self.db.cases()
                self._fill()
                QMessageBox.warning(self, "Дело изменилось", "Выбранная карточка изменилась. Выберите дело заново.")
                return
        super().accept()

    def case_id(self):
        it = self.list.currentItem()
        if self.require_explicit and not self.list.selectedItems():
            return None
        return it.data(Qt.UserRole) if it else None


def pick_case(db, parent=None, title="Выбор дела", hint="", query="", on_pick=None, require_explicit=False):
    """Выбор дела. С on_pick(case_id) — немодальное окно (не мешает работать с другими окнами); без него —
    модальный выбор с возвратом номера дела."""
    d = CasePicker(db, title, hint, query, parent, require_explicit=require_explicit)
    if on_pick is not None:
        from .ui_windows import show_window
        show_window(d, on_accept=lambda dd: dd.case_id() and on_pick(dd.case_id()))
        return None
    from .ui_common import fit_to_screen
    fit_to_screen(d, 720, 480)
    return d.case_id() if d.exec() == QDialog.Accepted else None
