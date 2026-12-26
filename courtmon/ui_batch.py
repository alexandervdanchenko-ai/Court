"""Окно «Добавить несколько дел»."""
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import batch
from .constants import STATUSES
from .db import Database
from .paths import db_path
from .ui_jobs import AdmissionClosed, application_jobs


class _Worker(QObject):
    progress = Signal(int, int, str)
    finished = Signal(list)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self._stop = threading.Event()
        self._active = False

    def start(self, items, defaults):
        if self._active:
            raise AdmissionClosed("Обработка уже выполняется.")
        self._stop.clear()
        self._active = True

        def work():
            db = Database(db_path())
            try:
                return batch.add_many(db, items, defaults, progress=self.progress.emit, stop=self._stop.is_set)
            finally:
                db.conn.close()

        def done(result, error):
            self._active = False
            if error is not None:
                self.failed.emit(str(error) or type(error).__name__)
            else:
                self.finished.emit(result)

        try:
            return application_jobs().start(work, on_done=done, name="batch-add")
        except BaseException:
            self._active = False
            raise

    def stop(self):
        self._stop.set()


class BatchDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Добавить несколько дел по ссылкам")
        self.added_ids = []
        intro = QLabel("Вставьте ссылки на карточки дел — по одной в строке — или загрузите файл (.txt, .csv, .xlsx). "
                       "В строке после ссылки можно через «;» указать доверителя и процессуальный статус: "
                       "<i>ссылка ; Иванов И.И. ; Истец</i>. Суд, номер, УИД, вид дела, инстанция, стороны и движение "
                       "загружаются с сайтов судов; суды, которых нет в справочнике, добавляются автоматически. "
                       "Дела, уже имеющиеся в реестре, повторно не добавляются.")
        intro.setWordWrap(True); intro.setTextFormat(Qt.RichText)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("https://krasnogorsk.mo.sudrf.ru/modules.php?name=sud_delo&...&name_op=case&case_id=...\n"
                                     "https://oblsud.mo.sudrf.ru/modules.php?... ; Иванов И.И. ; Истец")
        self.text.textChanged.connect(self._count)
        load = QPushButton("Загрузить из файла…"); load.clicked.connect(self.load_file)
        self.count = QLabel("Ссылок: 0")
        top = QHBoxLayout(); top.addWidget(load); top.addWidget(self.count); top.addStretch()

        self.client = QLineEdit(); self.client.setPlaceholderText("для строк, где доверитель не указан")
        self.status = QComboBox(); self.status.setEditable(True); self.status.addItem(""); self.status.addItems(STATUSES)
        self.notes = QLineEdit()
        self.monitored = QCheckBox("Отслеживать изменения"); self.monitored.setChecked(True)
        form = QFormLayout()
        form.addRow("Доверитель (общий):", self.client)
        form.addRow("Процессуальный статус (общий):", self.status)
        form.addRow("Примечание ко всем делам:", self.notes)
        form.addRow("", self.monitored)

        self.bar = QProgressBar(); self.bar.setVisible(False)
        self.state = QLabel("")
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Результат", "Суд", "Номер дела", "Ссылка"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 230); self.table.setColumnWidth(1, 260); self.table.setColumnWidth(2, 150)
        self.table.setVisible(False)

        self.go = QPushButton("Добавить"); self.go.clicked.connect(self.run)
        self.stop_btn = QPushButton("Остановить"); self.stop_btn.clicked.connect(lambda: self.worker.stop())
        self.stop_btn.setEnabled(False)
        self.close_btn = QPushButton("Закрыть"); self.close_btn.clicked.connect(self.accept)
        bb = QHBoxLayout(); bb.addStretch(); bb.addWidget(self.go); bb.addWidget(self.stop_btn); bb.addWidget(self.close_btn)

        from PySide6.QtWidgets import QScrollArea, QWidget
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body); lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setObjectName("batchContentScroll")
        scroll.setWidgetResizable(True); scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        for w in (intro,):
            lay.addWidget(w)
        lay.addLayout(top); lay.addWidget(self.text, 2); lay.addLayout(form)
        lay.addWidget(self.bar); lay.addWidget(self.state); lay.addWidget(self.table, 3); outer.addLayout(bb)

        self.worker = _Worker()
        self.worker.progress.connect(self._progress)
        self.worker.finished.connect(self._done)
        self.worker.failed.connect(self._failed)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1000, 760)

    def _count(self):
        self.count.setText(f"Ссылок: {len(batch.parse_lines(self.text.toPlainText()))}")

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Файл со ссылками", "", "Списки (*.txt *.csv *.xlsx);;Все файлы (*.*)")
        if not path:
            return
        try:
            text = batch.read_file(path)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Файл", f"Не удалось прочитать файл: {ex}")
            return
        cur = self.text.toPlainText().strip()
        self.text.setPlainText((cur + "\n" if cur else "") + text)

    def run(self):
        if self.worker._active:
            return
        items = batch.parse_lines(self.text.toPlainText())
        if not items:
            QMessageBox.information(self, "Нет ссылок", "В тексте не найдено ни одной ссылки.")
            return
        defaults = {"client": self.client.text().strip(), "status": self.status.currentText().strip(),
                    "notes": self.notes.text().strip(), "monitored": self.monitored.isChecked()}
        self.go.setEnabled(False); self.stop_btn.setEnabled(True); self.close_btn.setEnabled(False)
        self.bar.setVisible(True); self.bar.setRange(0, len(items)); self.bar.setValue(0)
        self.state.setText(f"Обработка ссылок: {len(items)}. Между обращениями к одному сайту — пауза 3 секунды.")
        try:
            self.worker.start(items, defaults)
        except AdmissionClosed:
            self._not_started()
        except RuntimeError as error:
            self._failed(str(error))

    def _restore_controls(self):
        self.go.setEnabled(True); self.stop_btn.setEnabled(False); self.close_btn.setEnabled(True)

    def _not_started(self):
        self._restore_controls()
        self.bar.setVisible(False)
        self.state.setText("Новая обработка сейчас недоступна. Ссылки не отправлены; повторите позже.")

    def _failed(self, error):
        self._restore_controls()
        self.state.setText(f"Ошибка обработки: {error}. Часть дел могла быть добавлена; проверьте реестр.")

    def _progress(self, i, n, url):
        self.bar.setValue(i - 1)
        self.state.setText(f"Обработка {i} из {n}: {url[:90]}")

    def _done(self, results):
        self.bar.setValue(self.bar.maximum())
        self.go.setEnabled(True); self.stop_btn.setEnabled(False); self.close_btn.setEnabled(True)
        self.state.setText(batch.summary(results))
        self.table.setVisible(True); self.table.setRowCount(len(results))
        for r, (url, res, court, number, cid) in enumerate(results):
            for col, v in enumerate([res, court, number, url]):
                it = QTableWidgetItem(v or ""); it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if col == 0 and not (res.startswith("добавлено") or res.startswith(("уже есть", "повтор"))):
                    it.setForeground(Qt.red)
                self.table.setItem(r, col, it)
            if cid and res.startswith("добавлено"):
                self.added_ids.append(cid)
