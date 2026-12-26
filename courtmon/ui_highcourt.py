"""Ручной выбор карточки ВС/КС. Без фонового поиска, без автоматического выбора или записи."""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QScrollArea, QFrame, QWidget,
)

from . import highcourt_search as HS
from . import highcourts as HC
from . import sudrf, ui_jobs


class _Bridge(QObject):
    finished = Signal(object, str)


def _with_session(fn, bridge):
    # Ровно одна поисковая операция или загрузка выбранной карточки в одном worker.
    # Сессия завершается даже при ошибке; закрытие окна не меняет локальные данные.
    session = None
    result, error = None, ""
    try:
        session = sudrf.Session()
        result = fn(session)
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    finally:
        if session is not None:
            try:
                session.s.close()
            except Exception:
                pass
    bridge.finished.emit(result, error)


class HighCourtDialog(QDialog):
    def __init__(self, parent=None, *, platform=None, fio="", number=""):
        super().__init__(parent)
        self.setWindowTitle("Поиск производств ВС РФ и обращений КС РФ")
        self.platform = QComboBox()
        self.platform.addItem("Верховный Суд РФ", "vsrf")
        self.platform.addItem("Конституционный Суд РФ", "ksrf")
        self.platform.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.platform.setMinimumContentsLength(16)
        if platform in ("vsrf", "ksrf"):
            self.platform.setCurrentIndex(self.platform.findData(platform))
            self.platform.setEnabled(False)
        self.fio = QLineEdit(fio)
        self.fio.setPlaceholderText("Фамилия, имя, отчество заявителя")
        self.number = QLineEdit(number)
        self.number.setPlaceholderText("Необязательно, если известно ФИО")
        self.number.setToolTip("Точный номер имеет приоритет в поиске ВС РФ; ФИО сверяется в выбранной карточке.")
        self.number.setProperty("compactChars", 22)
        if platform and HS.number_matches(platform, number):
            self.number.setReadOnly(True)   # сохраняем известный номер существующей записи
        self.go = QPushButton("Найти")
        self.go.clicked.connect(self.search)
        self.go.setAutoDefault(False)
        form = QFormLayout()
        form.addRow("Суд:", self.platform)
        form.addRow("Заявитель:", self.fio)
        form.addRow("Точный номер:", self.number)
        form.addRow("", self.go)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Номер", "Заявители и участники", "Нижестоящее дело", "Дата / состояние", "Источник"])
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(QHeaderView.Stretch)
        for i in range(self.table.columnCount()):
            item = self.table.horizontalHeaderItem(i)
            item.setToolTip(item.text())
        self.table.setSortingEnabled(False)
        self.table.setWordWrap(True)
        self.table.itemSelectionChanged.connect(self._selection_changed)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Выберите конкретную строку и загрузите её сведения для проверки.")
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setSizes([280, 180])

        self.status = QLabel("Введите ФИО или точный номер. Поиск по ФИО сам по себе не подтверждает связь с делом.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setProperty("boundedInfo", True)
        self.pick = QPushButton("Проверить строку")
        self.pick.clicked.connect(self.verify)
        self.pick.setAutoDefault(False)
        self.confirm = QPushButton("Подтвердить выбор")
        self.confirm.clicked.connect(self._confirm)
        self.confirm.setAutoDefault(False)
        self.confirm.setDefault(False)
        close = QDialogButtonBox(QDialogButtonBox.Cancel)
        close.button(QDialogButtonBox.Cancel).setText("Отмена")
        close.rejected.connect(self.reject)
        actions = QHBoxLayout()
        actions.addWidget(self.pick)
        actions.addWidget(self.confirm)
        actions.addStretch()
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body); lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(form)
        lay.addWidget(self.status)
        lay.addWidget(split, 1)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        # На маленьком экране форма/результаты прокручиваются, а кнопки выбора остаются доступны.
        outer.addLayout(actions)
        outer.addWidget(close)

        self.rows = []
        self.card = None
        self.selected_card = None
        self.busy = False
        self._platform_locked = platform in ("vsrf", "ksrf")
        self._bridge = _Bridge()
        self._bridge.finished.connect(self._finished, Qt.QueuedConnection)
        self._stage = ""
        for control in (self.fio, self.number):
            control.textChanged.connect(self._invalidate)
        self.platform.currentIndexChanged.connect(self._invalidate)
        self._selection_changed()
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        status_parent = self.status.parentWidget()
        status_scroll = status_parent.parentWidget() if status_parent is not None else None
        if isinstance(status_scroll, QScrollArea):
            status_scroll.setMaximumHeight(76)
        fit_to_screen(self, 940, 620)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        if len(rows) != 1:
            return None
        i = rows[0].row()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def _invalidate(self, *_):
        if self.busy:
            return
        self.rows = []
        self.table.setRowCount(0)
        self.card = None
        self.detail.clear()
        self._selection_changed()
        self.status.setText("Параметры изменены. Выполните новый поиск.")

    def _selection_changed(self):
        self.card = None
        self.detail.clear()
        self.pick.setEnabled(not self.busy and self._selected() is not None)
        self.confirm.setEnabled(False)

    def _start(self, stage, fn):
        if self.busy:
            return
        self._stage = stage
        self.busy = True
        self.card = None
        self.detail.clear()
        self.go.setEnabled(False)
        self.platform.setEnabled(False)
        self.fio.setEnabled(False)
        self.number.setEnabled(False)
        self.table.setEnabled(False)
        self.pick.setEnabled(False)
        self.confirm.setEnabled(False)
        bridge = self._bridge
        try:
            ui_jobs.start(lambda: _with_session(fn, bridge), paid=True,
                          denied=lambda: bridge.finished.emit(None, "Работа остановлена или недоступна."),
                          name="highcourt-manual")
        except Exception as exc:
            self._finished(None, str(exc))

    def search(self):
        if self.busy:
            return
        p, fio, num = self.platform.currentData(), self.fio.text(), self.number.text()
        self._invalidate()
        self.status.setText("Поиск на официальном сайте суда…")
        self._start("search", lambda session: HS.find_candidates(session, p, fio, num))

    def verify(self):
        choice = self._selected()
        if choice is None or self.busy:
            return
        self.status.setText("Загружаю выбранное производство…")
        self._start("verify", lambda session: HS.verify_candidate(session, choice))

    def _finished(self, data, error):
        self.busy = False
        self.go.setEnabled(True)
        self.platform.setEnabled(not self._platform_locked)
        self.fio.setEnabled(True)
        self.number.setEnabled(True)
        self.table.setEnabled(True)
        if error:
            self.status.setText("Не удалось выполнить операцию: " + error[:1000])
            self.pick.setEnabled(self._selected() is not None)
            self.confirm.setEnabled(False)
            return
        if self._stage == "search":
            self.rows = data or []
            self.table.setRowCount(0)
            for i, row in enumerate(self.rows):
                self.table.insertRow(i)
                for col, value in enumerate((row.number, row.parties or "Сведения при проверке",
                                              row.lower, " / ".join(x for x in (row.date, row.status) if x), row.url)):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(i, col, item)
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            self.pick.setEnabled(False)
            self.confirm.setEnabled(False)
            self.status.setText(f"Найдено: {len(self.rows)}. Выберите строку явно и проверьте её сведения.")
        else:
            self.card = data
            if data is None:
                self.status.setText("Сайт не подтвердил карточку.")
                return
            lines = [data.court_name, f"Номер: {data.number}", f"Адрес: {data.url}"]
            for key, value in data.info.items():
                lines.append(f"{key}: {value}")
            lines += ["", "Участники:"]
            lines += [f"{role}: {name}" for role, name in data.parties]
            if not data.parties:
                lines += ["Сведения об участниках не опубликованы. Проверьте номер вручную."]
            if data.events:
                lines += ["", "Последнее событие: " + data.events[-1].date + " " + data.events[-1].name]
            self.detail.setPlainText("\n".join(lines))
            self.status.setText("Сверьте номер, заявителя и, если опубликовано, сведения о нижестоящем деле. "
                                "Подтвердите выбранную карточку только при уверенности. Связь с другим делом реестра "
                                "устанавливается отдельно командой «Связать с делом…».")
            self.pick.setEnabled(True)
            self.confirm.setEnabled(True)

    def _confirm(self):
        if not self.busy and self.card is not None and self._selected() is not None:
            self.selected_card = self.card
            self.accept()
