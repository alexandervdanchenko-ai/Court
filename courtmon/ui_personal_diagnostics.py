"""Explicit, structured support report dialog for a personal commercial account."""
import json

from PySide6.QtCore import QIODevice, QSaveFile, QThread, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QLabel, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QScrollArea, QFrame, QWidget,
)

from . import personal_diagnostics as diag
from .db import Database

COMPONENT_LABELS = {
    "monitor": "Мониторинг", "kad": "Картотека арбитражных дел",
    "general_court": "Суды общей юрисдикции", "cassation": "Кассация",
    "supreme_court": "Верховный суд", "calendar": "Календарь",
    "telegram": "Telegram", "database": "Локальная база",
    "update": "Обновление", "login": "Вход", "licensing": "Подписка",
    "mcp": "ИИ / MCP", "submission": "Подача документов",
    "parser": "Разбор данных", "download": "Скачивание",
    "startup": "Запуск", "sync": "Синхронизация", "unknown": "Не знаю",
}
CODE_LABELS = {
    "timeout": "Долго нет ответа", "network_unavailable": "Нет связи",
    "http_error": "Ошибка сайта", "portal_changed": "Изменился сайт",
    "browser_unavailable": "Браузер недоступен", "auth_required": "Требуется вход",
    "access_denied": "Доступ отклонён", "parse_error": "Не удалось разобрать данные",
    "invalid_document": "Документ не читается", "file_io": "Ошибка файла",
    "disk_full": "Нет места на диске", "db_busy": "База занята",
    "db_error": "Ошибка базы", "update_failed": "Обновление не установилось",
    "invalid_signature": "Неверная подпись", "lease_expired": "Истёк срок подписки",
    "session_replaced": "Сеанс заменён", "unexpected_error": "Неожиданная ошибка",
    "unknown": "Не знаю",
}


class _ReportWorker(QThread):
    def __init__(self, path, preview, by_mail, parent=None):
        super().__init__(parent)
        self.path, self.preview, self.by_mail = path, preview, by_mail
        self.outcome = (False, None)

    def run(self):
        db = None
        try:
            db = Database(self.path)
            operation = diag.email_envelope if self.by_mail else diag.submit
            self.outcome = (True, operation(db, self.preview, consent=True))
        except diag.SupportSendError as ex:
            self.outcome = (False, ex.code)
        except Exception:
            # Never render an exception that might contain paths, credentials or URLs.
            self.outcome = (False, None)
        finally:
            if db is not None:
                db.conn.close()


class SupportReportDialog(QDialog):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.preview = None
        self.worker = None
        self.setWindowTitle("Отчёт в техническую поддержку")
        self.setModal(True)
        outer = QVBoxLayout(self)
        body = QWidget()
        layout = QVBoxLayout(body); layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setObjectName("supportContentScroll"); scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True); scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        intro = QLabel("Выберите, где возникла ошибка, и её тип. Отчёт не содержит "
                       "номеров дел, документов, имён, путей или журналов работы.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.component = QComboBox()
        self.code = QComboBox()
        for key in ("unknown", *sorted(diag.COMPONENTS - {"unknown"})):
            self.component.addItem(COMPONENT_LABELS[key], key)
        for key in ("unknown", *sorted(diag.CODES - {"unknown"})):
            self.code.addItem(CODE_LABELS[key], key)
        self.count = QSpinBox()
        self.count.setRange(1, 10000)
        form.addRow("Раздел:", self.component)
        form.addRow("Ошибка:", self.code)
        form.addRow("Количество повторов:", self.count)
        layout.addLayout(form)
        self.prepare_button = QPushButton("Сформировать отчёт")
        self.local_prepare_button = QPushButton("Подготовить локальный отчёт без входа")
        from .ui_common import FlowLayout
        prepare_actions = FlowLayout()
        prepare_actions.addWidget(self.prepare_button)
        prepare_actions.addWidget(self.local_prepare_button)
        prepare_widget = QWidget(); prepare_widget.setLayout(prepare_actions)
        layout.addWidget(prepare_widget)
        self.payload_label = QLabel("Точное содержание: consent=true будет передано только после вашей отметки.")
        self.payload_label.setWordWrap(True)
        layout.addWidget(self.payload_label)
        self.payload = QPlainTextEdit()
        self.payload.setReadOnly(True)
        self.payload.setMinimumHeight(100)
        self.payload.setPlaceholderText("Здесь будет точное содержание отчёта")
        layout.addWidget(self.payload, 1)
        self.consent = QCheckBox("Проверил отчёт и согласен отправить")
        layout.addWidget(self.consent)
        from .ui_common import FlowLayout
        actions = FlowLayout()
        self.send_button = QPushButton("Отправить на сервер")
        self.mail_button = QPushButton("Файл для почты недоступен")
        self.mail_button.setToolTip("В этой версии нельзя подготовить почтовую заявку. Можно сохранить локальный отчёт.")
        self.save_local_button = QPushButton("Сохранить локальный отчёт")
        self.close_button = QPushButton("Закрыть")
        actions.addWidget(self.send_button)
        actions.addWidget(self.mail_button)
        actions.addWidget(self.save_local_button)
        actions.addWidget(self.close_button)
        actions_widget = QWidget(); actions_widget.setLayout(actions)
        outer.addWidget(actions_widget)
        self.status = QLabel("")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setProperty("boundedInfo", True)
        outer.addWidget(self.status)
        self.component.currentIndexChanged.connect(self.invalidate)
        self.code.currentIndexChanged.connect(self.invalidate)
        self.count.valueChanged.connect(self.invalidate)
        self.prepare_button.clicked.connect(self.prepare_report)
        self.local_prepare_button.clicked.connect(self.prepare_local_report)
        self.save_local_button.clicked.connect(self.save_local_report)
        self.consent.toggled.connect(self._buttons)
        self.send_button.clicked.connect(lambda: self._start(False))
        self.close_button.clicked.connect(self.reject)
        self._buttons()
        from .ui_common import fit_to_screen
        fit_to_screen(self, 580, 600)

    def _buttons(self):
        idle = self.worker is None
        prepared = self.preview is not None
        account = isinstance(self.preview, diag.Preview)
        local = isinstance(self.preview, diag.LocalPreview)
        self.prepare_button.setEnabled(idle and not prepared)
        self.local_prepare_button.setEnabled(idle and not local)
        self.consent.setEnabled(idle and account)
        self.send_button.setEnabled(idle and account and self.consent.isChecked())
        # Consent to direct submission does not establish mail-ticket support.
        self.mail_button.setEnabled(False)
        self.save_local_button.setEnabled(idle and local)
        self.prepare_button.setVisible(not local)
        self.local_prepare_button.setVisible(not local)
        self.consent.setVisible(not local)
        self.send_button.setVisible(not local)
        self.mail_button.setVisible(not local)
        self.save_local_button.setVisible(local)
        for widget in (self.component, self.code, self.count, self.close_button):
            widget.setEnabled(idle)

    def invalidate(self, *_):
        self.preview = None
        self.consent.setChecked(False)
        self.payload.clear()
        self.payload_label.setText("Точное содержание: consent=true будет передано только после вашей отметки.")
        self.status.clear()
        self._buttons()

    def prepare_report(self):
        if self.worker is not None or self.preview is not None:
            return
        try:
            self.preview = diag.prepare(self.db, [{"component": self.component.currentData(),
                "code": self.code.currentData(), "count": self.count.value()}])
        except Exception:
            # The account/server path must remain protected. The user can still
            # prepare a separate, explicitly unsubmitted local file.
            self.prepare_local_report()
            return
        self.payload.setPlainText(self.preview.text)
        self.status.setText("Пока ничего не отправлено. Файл для почты недоступен. "
                            "Проверьте отчёт перед отправкой на сервер.")
        self._buttons()

    def prepare_local_report(self):
        if self.worker is not None:
            return
        self.preview = None
        self.consent.setChecked(False)
        try:
            self.preview = diag.prepare_local([{"component": self.component.currentData(),
                "code": self.code.currentData(), "count": self.count.value()}])
        except Exception:
            self.payload.clear()
            self.status.setText("Не удалось подготовить локальный отчёт.")
            self._buttons()
            return
        self.payload_label.setText("Точное содержимое локального файла. Ничего не отправляется.")
        self.payload.setPlainText(self.preview.text)
        self.status.setText("Локальный отчёт готов к сохранению. Вход и связь с сервером не нужны.")
        self._buttons()

    def save_local_report(self):
        if self.worker is not None or not isinstance(self.preview, diag.LocalPreview):
            return
        try:
            encoded = diag.local_bytes(self.preview)
        except ValueError:
            self.status.setText("Некорректный локальный отчёт. Подготовьте его заново.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить локальный отчёт",
                                              "courtmonitor-support-local.json", "JSON (*.json)")
        if not path:
            self.status.setText("Локальный файл не сохранён. Ничего не отправлено.")
            return
        f = QSaveFile(path)
        if f.open(QIODevice.WriteOnly) and f.write(encoded) == len(encoded) and f.commit():
            self.status.setText("Файл сохранён локально. Отчёт не отправлялся; номер обращения не сформирован.")
        else:
            f.cancelWriting()
            self.status.setText("Не удалось сохранить локальный файл. Ничего не отправлено.")

    def _start(self, by_mail):
        if by_mail:
            return
        if self.worker is not None or not isinstance(self.preview, diag.Preview) or not self.consent.isChecked():
            return
        self.worker = _ReportWorker(self.db.path, self.preview, by_mail, self)
        self.worker.finished.connect(self._finished)
        self.status.setText("Ожидаем подтверждение сервера…")
        self._buttons()
        self.worker.start()

    def _finished(self):
        worker = self.worker
        if worker is None:
            return
        ok, result = worker.outcome
        by_mail = worker.by_mail
        worker.deleteLater()
        self.worker = None
        if not ok:
            code = result if isinstance(result, str) and result in diag.SEND_FAILURES else "unconfirmed"
            self.status.setText(diag.SEND_FAILURES[code] +
                " Для повтора в том же сеансе сохранён прежний номер отчёта.")
        elif by_mail:
            # An envelope is a time-limited, account-bound ticket. It is not mailed
            # by CourtMonitor, and must be saved only at the user's chosen destination.
            path, _ = QFileDialog.getSaveFileName(self, "Сохранить отчёт для почты",
                                                  "courtmonitor-support.json", "JSON (*.json)")
            if path:
                f = QSaveFile(path)
                encoded = json.dumps(result, ensure_ascii=True, indent=2).encode("utf-8")
                if f.open(QIODevice.WriteOnly) and f.write(encoded) == len(encoded) and f.commit():
                    self.status.setText("Файл сохранён. Отправьте его самостоятельно "
                                        "в службу поддержки. Номер действует 24 часа.")
                else:
                    f.cancelWriting()
                    self.status.setText("Не удалось сохранить файл. Повторите попытку.")
            else:
                self.status.setText("Файл не сохранён. Письмо не отправлено.")
        else:
            self.status.setText("Отчёт принят. Номер обращения: " + result)
        self._buttons()

    def reject(self):
        if self.worker is None:
            super().reject()

    def accept(self):
        if self.worker is None:
            super().accept()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
