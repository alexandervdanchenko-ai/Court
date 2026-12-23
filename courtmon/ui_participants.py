"""Локальный просмотр состава участников с сайта суда. Строки не объединяются по имени."""
from collections import Counter

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget

from .arb_participants import identity_text


class SitePartyModel(QAbstractTableModel):
    HEAD = ("Роль", "Наименование / ФИО", "ИНН", "Строка источника")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.visible = []

    def set_rows(self, rows, role="", query=""):
        self.rows = list(rows)
        self.filter(role, query)

    def filter(self, role="", query=""):
        self.beginResetModel()
        needle = identity_text(query)
        self.visible = [(i, row) for i, row in enumerate(self.rows, 1)
                        if (not role or row[0] == role)
                        and (not needle or needle in identity_text(" ".join(row)))]
        # Группировка по опубликованной роли, порядок одноимённых строк не меняется.
        self.visible.sort(key=lambda pair: pair[1][0].casefold())
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role != Qt.DisplayRole or not (0 <= index.row() < len(self.visible)):
            return None
        i, row = self.visible[index.row()]
        return row[index.column()] if index.column() < 3 else str(i)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.HEAD[section] if orientation == Qt.Horizontal and 0 <= section < len(self.HEAD) else section + 1
        return None


class SiteParticipantsWidget(QWidget):
    """Факты последнего полученного состава с сайта, отдельно от редактируемых реквизитов и доверенностей."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.model = SitePartyModel(self)
        self.note = ""
        self.roles = QComboBox()
        self.roles.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.roles.setMinimumContentsLength(12)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Поиск по наименованию или ИНН")
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 130)
        self.table.setColumnWidth(1, 200)
        self.table.setColumnWidth(2, 100)
        self.status = QLabel("")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setProperty("boundedInfo", True)
        top = QHBoxLayout(); top.addWidget(self.roles); top.addWidget(self.query, 1)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top); lay.addWidget(self.table, 1); lay.addWidget(self.status)
        self.roles.currentIndexChanged.connect(self._filter)
        self.query.textChanged.connect(self._filter)
        self.set_rows([])

    def set_rows(self, rows, note=""):
        self.note = note
        rows = list(rows)
        remembered = self.roles.currentData()
        self.roles.blockSignals(True)
        self.roles.clear(); self.roles.addItem(f"Все роли ({len(rows)})", "")
        for role, count in sorted(Counter(r[0] for r in rows).items()):
            self.roles.addItem(f"{role} ({count})", role)
        self.roles.setCurrentIndex(max(0, self.roles.findData(remembered)))
        self.roles.blockSignals(False)
        self.model.set_rows(rows, self.roles.currentData() or "", self.query.text())
        self._status()

    def _filter(self, *_):
        self.model.filter(self.roles.currentData() or "", self.query.text())
        self._status()

    def _status(self):
        self.status.setText(f"Строк: {self.model.rowCount()} из {len(self.model.rows)}. "
                            "Одноимённые участники показаны отдельно; номер строки не является ID лица. " + self.note)
