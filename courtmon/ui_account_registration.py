"""Native email registration/reset dialog. No local entitlement or session changes."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QFrame, QVBoxLayout, QWidget

from . import account_registration as ACC
from . import license as LIC


class EmailChallengeDialog(QDialog):
    _completed = Signal(str, bool, str)

    def __init__(self, db, purpose, email="", parent=None):
        super().__init__(parent)
        if purpose not in ("register", "reset"):
            raise ValueError("Invalid account challenge action")
        self.db = db
        self.purpose = purpose
        self.success_message = ""
        self._requested_email = ""
        self._busy = False
        self._closed = False
        self.setModal(True)
        self.setWindowTitle("Регистрация CourtMonitor" if purpose == "register" else "Восстановление пароля")
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("registrationContentScroll")
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        intro = QLabel(
            "1. Запросите письмо. 2. Вставьте код или ссылку из последнего письма. "
            "3. Задайте пароль. Ссылка действует 30 минут. "
            + ("Пробные 7 дней начинаются после подтверждения почты. Банковская карта не нужна."
               if purpose == "register" else
               "Смена пароля отзывает серверные сеансы; прежнее офлайн-разрешение может действовать до 72 часов."))
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.PlainText)
        intro.setProperty("boundedInfo", True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.email = QLineEdit(email)
        self.email.setMaxLength(512)
        self.email.setPlaceholderText("Электронная почта")
        form.addRow("Почта:", self.email)
        self.b_send = QPushButton("Запросить письмо")
        self.b_send.setAutoDefault(False)
        form.addRow("", self.b_send)
        self.token = self._secret_field(2048, "Вставьте код или ссылку из письма")
        form.addRow("Код или ссылка:", self.token)
        self.password = self._secret_field(512, "Не менее 12 символов")
        self.repeat = self._secret_field(512, "Повторите пароль")
        form.addRow("Пароль:", self.password)
        form.addRow("Повтор пароля:", self.repeat)
        lay.addLayout(form)

        hint = QLabel("Подтверждается адрес из самого письма. Затем войдите в программу с этой почтой и паролем. "
                      "Если аккаунт уже существует, используйте вход или восстановление пароля.")
        hint.setWordWrap(True)
        hint.setTextFormat(Qt.PlainText)
        hint.setProperty("boundedInfo", True)
        lay.addWidget(hint)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setProperty("boundedInfo", True)
        lay.addWidget(self.status)
        buttons = QHBoxLayout()
        self.b_complete = QPushButton("Подтвердить почту" if purpose == "register" else "Установить пароль")
        self.b_complete.setAutoDefault(False)
        self.b_close = QPushButton("Назад ко входу")
        self.b_close.setAutoDefault(False)
        buttons.addWidget(self.b_complete)
        buttons.addWidget(self.b_close)
        outer.addLayout(buttons)

        self._cooldown = QTimer(self)
        self._cooldown.setSingleShot(True)
        self._cooldown.timeout.connect(self._controls)
        self._completed.connect(self._finished_event, Qt.QueuedConnection)
        self.email.textChanged.connect(self._email_changed)
        self.b_send.clicked.connect(self.send)
        self.b_complete.clicked.connect(self.confirm)
        self.b_close.clicked.connect(self.reject)
        self.finished.connect(self._on_closed)
        self._controls()
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 570, 420)

    @staticmethod
    def _secret_field(maximum, placeholder):
        field = QLineEdit()
        field.setMaxLength(maximum)
        field.setPlaceholderText(placeholder)
        field.setEchoMode(QLineEdit.Password)
        field.setInputMethodHints(Qt.ImhSensitiveData | Qt.ImhHiddenText | Qt.ImhNoPredictiveText)
        return field

    def _clear_secrets(self):
        for field in (self.token, self.password, self.repeat):
            field.setText("")

    def _on_closed(self, _result):
        self._closed = True
        self._cooldown.stop()
        self._clear_secrets()
        self._requested_email = ""

    def reject(self):
        if not self._busy:
            self._clear_secrets()
            super().reject()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
        else:
            self._clear_secrets()
            super().closeEvent(event)

    def _controls(self):
        if self._closed:
            return
        ready = bool(self._requested_email) and not self._busy
        self.email.setEnabled(not self._busy)
        self.b_send.setEnabled(not self._busy and not self._cooldown.isActive())
        self.b_complete.setEnabled(ready)
        self.b_close.setEnabled(not self._busy)
        for field in (self.token, self.password, self.repeat):
            field.setEnabled(ready)

    def _email_changed(self, value):
        if self._requested_email and LIC._profile_email(value) != self._requested_email:
            self._requested_email = ""
            self._clear_secrets()
            self.status.setText("Почта изменена. Запросите новое письмо.")
            self._controls()

    def _launch(self, action, fn):
        self._busy = True
        self._controls()
        self.status.setText("Запрос выполняется. Подождите…")
        from . import ui_jobs

        def run():
            try:
                ok, message = fn()
            except Exception:
                ok, message = False, "Не удалось выполнить запрос. Повторите позже."
            try:
                self._completed.emit(action, ok, message)
            except RuntimeError:
                pass  # Dialog was destroyed while the bounded request completed.

        try:
            # Email challenge is deliberately available under license lock.
            ui_jobs.start(run, name="Подтверждение личного аккаунта")
        except Exception:
            self._finished_event(action, False, "Не удалось начать запрос. Повторите позже.")

    def send(self):
        if self._closed or self._busy or self._cooldown.isActive():
            return
        email = LIC._profile_email(self.email.text())
        if not email:
            self.status.setText("Введите корректную электронную почту.")
            return
        if not LIC._profile_matches(self.db, email, allow_unbound=True):
            self.status.setText("Эта рабочая база принадлежит другому аккаунту. Используйте прежнюю почту или отдельный профиль Windows.")
            return
        self._requested_email = ""
        self._clear_secrets()
        self.email.setText(email)
        purpose = self.purpose
        self._launch("send", lambda: ACC.request_challenge(email, purpose))

    def confirm(self):
        if self._closed or self._busy or not self._requested_email:
            return
        if LIC._profile_email(self.email.text()) != self._requested_email:
            self._requested_email = ""
            self._clear_secrets()
            self._controls()
            return
        if not LIC._profile_matches(self.db, self._requested_email, allow_unbound=True):
            self._clear_secrets()
            self.status.setText("Рабочий профиль изменился. Вернитесь ко входу.")
            return
        token = ACC.parse_confirmation(self.token.text(), self.purpose)
        password = self.password.text()
        repeated = self.repeat.text()
        # Clear all masked fields before any network call, even on failure.
        self._clear_secrets()
        if not token:
            self.status.setText("Вставьте код или ссылку из последнего письма CourtMonitor.")
            return
        if not ACC.password_valid(password):
            self.status.setText("Пароль должен содержать 12–128 символов (не более 256 байт).")
            return
        if password != repeated:
            self.status.setText("Пароли не совпадают.")
            return
        purpose = self.purpose
        self._launch("complete", lambda: ACC.complete_challenge(token, password, purpose))

    def _finished_event(self, action, ok, message):
        if self._closed:
            return
        self._busy = False
        self.status.setText(message)
        if action == "send":
            if ok:
                self._requested_email = LIC._profile_email(self.email.text())
                self.b_send.setText("Запросить новое письмо")
            self._cooldown.start(60_000)
        elif action == "complete" and ok:
            self.success_message = message
            self._clear_secrets()
            self.accept()
            return
        self._controls()
