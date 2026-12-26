"""Read-only local preview and explicit one-time checksum recording."""
import json
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from . import form_packet, ui_jobs


_ROLES = {
    "main": "Основной документ", "authority": "Полномочия",
    "receipt": "Квитанция", "exemption": "Льгота",
    "motion": "Ходатайство по пошлине", "attachment": "Приложение",
}


def _summary(raw):
    data = json.loads(raw)
    mode = "Через представителя" if data["representative"] else "Лично"
    fee = _ROLES.get(data["fee"], "отдельный документ не проверяется")
    lines = [mode, "Пошлина — " + fee, ""]
    for i, doc in enumerate(data["documents"], 1):
        lines.append(f'{i}. {_ROLES[doc["role"]]} — {doc["file"]}')
        if "signature" in doc:
            lines.append("    Подпись — " + doc["signature"])
    return "\n".join(lines)


class PacketDialog(QDialog):
    completed = Signal(str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Сверка пакета документов")
        self.resize(620, 480)
        self.path = self.snapshot = None
        self.busy = self.has_proof = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        note = QLabel("Создайте опись или выберите готовую. Проверяются только перечисленные файлы. "
                      "Содержание документов и действительность подписей проверьте вручную. "
                      "Отправки в суд нет.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.pick = QPushButton("Выбрать опись…")
        self.create = QPushButton("Создать опись…")
        self.create.clicked.connect(self.create_plan)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        buttons.addWidget(self.create)
        buttons.addWidget(self.pick)
        layout.addLayout(buttons)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlaceholderText("Здесь появятся документы и файлы подписей.")
        layout.addWidget(self.view, 3)
        self.status = QPlainTextEdit()
        self.status.setReadOnly(True)
        self.status.setAccessibleName("Результат сверки")
        self.status.setMaximumHeight(100)
        layout.addWidget(self.status, 1)
        self.confirm = QCheckBox("Документы проверены")
        self.confirm.setAccessibleDescription('Документы проверены. Создать .sha256 рядом с описью')
        self.confirm.setToolTip('Документы проверены. Создать .sha256 рядом с описью')
        layout.addWidget(self.confirm)
        confirm_note = QLabel("Записать .sha256 рядом с планом")
        confirm_note.setWordWrap(True)
        layout.addWidget(confirm_note)
        actions = QHBoxLayout()
        outer.addLayout(actions)
        self.verify = QPushButton("Сверить с сохранённым")
        self.record = QPushButton("Сохранить суммы")
        self.close_btn = QPushButton("Закрыть")
        for button in (self.verify, self.record, self.close_btn):
            actions.addWidget(button)
            button.setAutoDefault(False)
        self.pick.clicked.connect(self.choose)
        self.verify.clicked.connect(lambda: self._start("verify"))
        self.record.clicked.connect(lambda: self._start("record"))
        self.close_btn.clicked.connect(self.reject)
        self.confirm.toggled.connect(self._controls)
        self.completed.connect(self._done, Qt.QueuedConnection)
        self._controls()

    def _controls(self):
        ready = not self.busy and self.snapshot is not None
        self.create.setEnabled(not self.busy)
        self.pick.setEnabled(not self.busy)
        self.close_btn.setEnabled(not self.busy)
        self.verify.setEnabled(ready and self.has_proof)
        self.confirm.setEnabled(ready and not self.has_proof)
        self.record.setEnabled(self.confirm.isEnabled() and self.confirm.isChecked())

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def create_plan(self):
        from .ui_packet_builder import PacketBuilder
        editor = PacketBuilder(self)
        editor.saved.connect(self._use_plan)
        editor.setAttribute(Qt.WA_DeleteOnClose)
        from .ui_common import fit_to_screen, wrap_rows
        wrap_rows(editor)
        fit_to_screen(editor, 690, 480)
        editor.open()

    def _use_plan(self, path, snapshot):
        self.path = path
        self.confirm.setChecked(False)
        self._done("preview", (snapshot, False), "")
        self.status.setPlainText("Опись создана. Проверьте перечень перед сохранением контрольных сумм.")

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(self, "Выберите локальную опись", "", "Опись (*.json)")
        if not name:
            return
        self.path = Path(name)
        self.snapshot = None
        self.view.clear()
        self._start("preview")

    def _start(self, action):
        if self.busy or (action == "record" and not self.record.isEnabled()):
            return
        path, reviewed = self.path, self.snapshot
        if not path or (action != "preview" and reviewed is None):
            return
        self.busy = True
        self.confirm.setChecked(False)
        self._controls()
        self.status.setPlainText("Чтение и сверка файлов…")
        emit = self.completed.emit

        def work():
            try:
                if action == "preview":
                    result = form_packet.preview(path), path.with_suffix(".sha256").exists()
                else:
                    result = form_packet.check(path, action == "record", reviewed=reviewed)
            except form_packet.CliError as exc:
                emit(action, None, str(exc))
            except Exception:
                emit(action, None, "Ошибка чтения пакета. Проверьте локальные файлы.")
            else:
                emit(action, result, "")

        try:
            ui_jobs.start(work, name="local-packet-check")
        except Exception:
            self._done(action, None, "Не удалось запустить сверку.")

    @Slot(str, object, str)
    def _done(self, action, result, error):
        self.busy = False
        if error:
            self.snapshot = None
            self.view.clear()
            message = error + "\nВыберите опись заново."
        elif action == "preview":
            self.snapshot, self.has_proof = result
            self.view.setPlainText(str(self.path) + "\n" + _summary(self.snapshot[0]))
            message = ("Опись прочитана. Выполните сверку с сохранёнными суммами."
                       if self.has_proof else
                       "Контрольного файла нет. Перед сохранением проверьте документы.")
        elif action == "record":
            self.has_proof = True
            message = f"Создан файл .sha256. Количество файлов в описи — {result}."
        else:
            message = f"Опись и контрольные суммы совпали на момент сверки. Проверено файлов — {result}."
        self.status.setPlainText(message)
        self._controls()
