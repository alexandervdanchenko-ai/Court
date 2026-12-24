"""Local selection of filing documents. Only filenames enter the JSON inventory."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import form_packet as packet, ui_jobs
from .ui_form_packet import _ROLES


class PacketBuilder(QDialog):
    saved = Signal(object, object)
    finished_scan = Signal(object, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Новая опись")
        self.resize(690, 480)
        self.folder = self.reviewed = None
        self.busy = False
        layout = QVBoxLayout(self)
        self.fields = QWidget()
        layout.addWidget(self.fields, 1)
        fields = QVBoxLayout(self.fields)
        fields.setContentsMargins(0, 0, 0, 0)
        self.location = QLabel("Выберите документы из одной локальной папки. Отправки в суд нет.")
        self.location.setTextFormat(Qt.PlainText)
        self.location.setWordWrap(True)
        self.location.setMaximumHeight(50)
        fields.addWidget(self.location)
        options = QHBoxLayout()
        fields.addLayout(options)
        self.representative = QCheckBox("Через представителя")
        self.fee = QComboBox()
        self.fee.addItem("Не проверять", "none")
        for role in ("receipt", "exemption", "motion"):
            self.fee.addItem(_ROLES[role], role)
        options.addWidget(self.representative)
        options.addStretch()
        options.addWidget(QLabel("Госпошлина"))
        options.addWidget(self.fee)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Документ", "Роль", "Отдельная подпись"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.setTextElideMode(Qt.ElideMiddle)
        fields.addWidget(self.table, 1)
        tools = QHBoxLayout()
        fields.addLayout(tools)
        for label, fn in (("Добавить файлы…", self.add_files), ("Убрать документ", self.remove),
                          ("Подпись…", self.sign), ("Убрать подпись", self.unsign)):
            self.button(tools, label, fn)
        output = QHBoxLayout()
        fields.addLayout(output)
        output.addWidget(QLabel("Имя описи в папке документов"))
        self.name = QLineEdit("Опись.json")
        output.addWidget(self.name)
        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setMaximumHeight(78)
        self.status.setAccessibleName("Результат предварительной проверки")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.cancel = self.button(actions, "Отмена", self.reject)
        actions.addStretch()
        self.scan = self.button(actions, "Проверить", lambda: self.start(False))
        self.save = self.button(actions, "Сохранить опись", lambda: self.start(True))
        self.name.textChanged.connect(self.invalidate)
        self.fee.currentIndexChanged.connect(self.invalidate)
        self.representative.toggled.connect(self.invalidate)
        self.finished_scan.connect(self.done_scan, Qt.QueuedConnection)
        self.invalidate()

    @staticmethod
    def button(row, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        row.addWidget(button)
        return button

    def invalidate(self):
        self.reviewed = None
        self.save.setEnabled(False)
        self.scan.setEnabled(bool(self.table.rowCount()))
        self.status.setPlainText("Назначьте роли. Для подписи выберите строку документа и нажмите «Подпись…».")

    def selected(self, names):
        paths = [Path(name) for name in names]
        folder = self.folder or paths[0].parent
        for path in paths:
            if not path.is_absolute() or path.parent != folder or ".." in path.parts:
                raise packet.CliError("Все документы и подписи должны быть в одной папке.")
            packet._local_name(path)
            packet._member(folder, path.name)
        return paths

    def add_files(self):
        names, _ = QFileDialog.getOpenFileNames(self, "Документы без отдельных подписей", str(self.folder or ""))
        if not names:
            return
        try:
            paths = self.selected(names)
            if self.table.rowCount() + len(paths) > 100:
                raise packet.CliError("В описи допускается до 100 документов.")
        except packet.CliError as exc:
            self.status.setPlainText(str(exc))
            return
        self.folder = paths[0].parent
        self.location.setText(str(self.folder))
        self.location.setToolTip(str(self.folder))
        for path in paths:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.set_name(row, 0, path.name)
            role = QComboBox()
            for code, label in _ROLES.items():
                role.addItem("Доверенность / полномочия" if code == "authority" else label, code)
            role.setCurrentIndex(role.findData("attachment" if row else "main"))
            role.currentIndexChanged.connect(self.invalidate)
            self.table.setCellWidget(row, 1, role)
            self.set_name(row, 2, "")
        self.table.selectRow(self.table.rowCount() - len(paths))
        self.invalidate()

    def set_name(self, row, column, value):
        item = QTableWidgetItem(value)
        item.setToolTip(value)
        self.table.setItem(row, column, item)

    def remove(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            if not self.table.rowCount():
                self.folder = None
                self.location.setText("Выберите документы из одной локальной папки.")
                self.location.setToolTip("")
            self.invalidate()

    def sign(self):
        row = self.table.currentRow()
        if row < 0:
            self.status.setPlainText("Сначала выберите строку документа.")
            return
        name, _ = QFileDialog.getOpenFileName(self, "Отдельная подпись", str(self.folder))
        if name:
            try:
                self.set_name(row, 2, self.selected([name])[0].name)
            except packet.CliError as exc:
                self.status.setPlainText(str(exc))
                return
            self.invalidate()

    def unsign(self):
        row = self.table.currentRow()
        if row >= 0:
            self.set_name(row, 2, "")
            self.invalidate()

    def inventory(self):
        docs = []
        for i in range(self.table.rowCount()):
            doc = dict(file=self.table.item(i, 0).text(), role=self.table.cellWidget(i, 1).currentData())
            signature = self.table.item(i, 2).text()
            if signature:
                doc["signature"] = signature
            docs.append(doc)
        return dict(documents=docs, representative=self.representative.isChecked(), fee=self.fee.currentData())

    def start(self, save):
        if self.busy or not self.folder or (save and self.reviewed is None):
            return
        try:
            path = packet._member(self.folder, self.name.text())
        except packet.CliError as exc:
            self.status.setPlainText(str(exc))
            return
        data = self.inventory()
        reviewed = self.reviewed if save else None
        self.busy = True
        self.fields.setEnabled(False)
        for button in (self.cancel, self.scan, self.save):
            button.setEnabled(False)
        self.status.setPlainText("Проверка файлов…")
        emit = self.finished_scan.emit

        def work():
            try:
                result = packet.review_draft(path, data, reviewed=reviewed)
            except packet.CliError as exc:
                emit(None, str(exc), save)
            except Exception:
                emit(None, "Не удалось проверить пакет. Проверьте права доступа.", save)
            else:
                emit(result, "", save)

        try:
            ui_jobs.start(work, name="local-inventory")
        except Exception:
            self.done_scan(None, "Не удалось запустить проверку.", save)

    @Slot(object, str, bool)
    def done_scan(self, result, error, save):
        self.busy = False
        self.fields.setEnabled(True)
        self.cancel.setEnabled(True)
        self.invalidate()
        if error:
            self.status.setPlainText(error)
        elif save:
            self.saved.emit(*result)
            self.accept()
        else:
            self.reviewed = result
            self.save.setEnabled(True)
            self.status.setPlainText(f"Документов — {self.table.rowCount()}. Всего файлов — {len(result[1][1])-1}. "
                                     "Файлы проверены. Перед сохранением сверьте роли и подписи.")

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)
