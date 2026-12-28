"""Native email registration/reset dialog. No local entitlement or session changes."""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QFrame, QTabWidget, QVBoxLayout, QWidget

from . import account_registration as ACC
from . import license as LIC


class EmailChallengeDialog(QDialog):
    _completed = Signal(str, bool, object)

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
        self._policy = None
        self.setModal(True)
        self.setWindowTitle("Регистрация CourtMonitor" if purpose == "register" else "Восстановление пароля")
        outer = QVBoxLayout(self)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        self._content_scroll = scroll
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
        if purpose == "register":
            # Ordinary registration is the default. Invitation is an explicit
            # separate choice, never selected by a failed policy request.
            self.owner_invite = QCheckBox("У меня есть персональное приглашение владельца")
            self.owner_invite.setToolTip("Только для ранее выданного владельцу приглашения. Обычная регистрация требует действующих документов.")
            lay.addWidget(self.owner_invite)
            self.policy_panel = QWidget()
            policy_layout = QVBoxLayout(self.policy_panel)
            policy_layout.setContentsMargins(0, 0, 0, 0)
            self.b_policy = QPushButton("Загрузить действующие документы")
            self.b_policy.setAutoDefault(False)
            policy_layout.addWidget(self.b_policy)
            self.policy_tabs = QTabWidget()
            self.policy_views = {}
            self.policy_checks = {}
            for key, title, label in (
                ("terms", "Условия регистрации", "Принимаю условия бесплатной регистрации"),
                ("privacy_notice", "Политика", "Ознакомился с политикой обработки персональных данных"),
            ):
                page = QWidget()
                column = QVBoxLayout(page)
                column.setContentsMargins(4, 4, 4, 4)
                view = QPlainTextEdit()
                view.setReadOnly(True)
                view.setMaximumHeight(130)
                view.setPlaceholderText("Документ пока не загружен")
                check = QCheckBox(label)
                check.setChecked(False)
                column.addWidget(view)
                column.addWidget(check)
                self.policy_tabs.addTab(page, title)
                self.policy_views[key], self.policy_checks[key] = view, check
                check.toggled.connect(self._controls)
            policy_layout.addWidget(self.policy_tabs)
            lay.addWidget(self.policy_panel)
            self.owner_invite.toggled.connect(self._mode_changed)
            self.b_policy.clicked.connect(self.load_policy)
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
        self.outcome = QLabel()
        self.outcome.setTextFormat(Qt.PlainText)
        self.outcome.setWordWrap(True)
        self.outcome.setMinimumWidth(1)
        self.outcome.setMaximumHeight(6 * self.outcome.fontMetrics().lineSpacing())
        self.outcome.hide()
        outer.addWidget(self.outcome)
        if purpose == "register":
            self.policy_hint = QLabel()
            self.policy_hint.setMinimumWidth(1)
            self.policy_hint.setMaximumHeight(6 * self.policy_hint.fontMetrics().lineSpacing())
            self.policy_hint.setWordWrap(True)
            self.policy_hint.setTextFormat(Qt.PlainText)
            outer.addWidget(self.policy_hint)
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

    def _set_outcome(self, message=""):
        text = " ".join(message.split())
        self.outcome.setText(text if len(text) <= 240 else text[:239] + "…")
        self.outcome.setVisible(bool(text))

    def _on_closed(self, _result):
        self._set_outcome()
        self._closed = True
        self._cooldown.stop()
        self._clear_secrets()
        self._requested_email = ""
        self._policy = None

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

    def _action(self):
        if self.purpose == "register" and self.owner_invite.isChecked():
            return "owner_register"
        return self.purpose

    def _ordinary(self):
        return self._action() == "register"

    def _policy_ready(self):
        if not self._ordinary():
            return True
        return ACC.acceptance_payload(self._policy,
                                      self.policy_checks["terms"].isChecked(),
                                      self.policy_checks["privacy_notice"].isChecked()) is not None

    def _policy_arguments(self):
        if not self._ordinary():
            return {}
        return {"policy": self._policy, "terms_accepted": self.policy_checks["terms"].isChecked(),
                "privacy_acknowledged": self.policy_checks["privacy_notice"].isChecked()}

    def _forget_policy(self):
        self._policy = None
        if self.purpose != "register":
            return
        for key in ("terms", "privacy_notice"):
            self.policy_checks[key].setChecked(False)
            self.policy_views[key].clear()
            self.policy_views[key].setAccessibleDescription("")
        self.policy_tabs.setTabText(0, "Условия регистрации")
        self.policy_tabs.setTabText(1, "Политика")
        self.policy_tabs.setTabToolTip(0, "")
        self.policy_tabs.setTabToolTip(1, "")

    def _mode_changed(self):
        self._set_outcome()
        self._requested_email = ""
        self._clear_secrets()
        self._forget_policy()
        self.status.setText("Запросите письмо в выбранном режиме.")
        self._controls()

    def load_policy(self):
        if self._closed or self._busy or not self._ordinary():
            return
        self._forget_policy()
        self._launch("policy", lambda: (True, ACC.fetch_registration_policy()))

    def _show_policy(self, policy):
        self._forget_policy()
        if type(policy) is not ACC.RegistrationPolicy:
            return False
        for index, key in enumerate(("terms", "privacy_notice")):
            doc = getattr(policy, key)
            view = self.policy_views[key]
            view.setPlainText(doc.text)
            # If Qt cannot represent the exact payload, fail closed. Do not
            # accept documents whose display has changed line endings or text.
            if view.toPlainText() != doc.text:
                self._forget_policy()
                return False
            title = "Условия регистрации" if key == "terms" else "Политика"
            # Version can be 64 characters. Keep both tabs reachable at
            # small Windows sizes; retain the exact version in accessible metadata.
            self.policy_tabs.setTabText(index, title)
            self.policy_tabs.setTabToolTip(index, "Версия: " + doc.version)
            view.setAccessibleDescription("Версия: " + doc.version)
        if ACC.acceptance_payload(policy, True, True) is None:
            self._forget_policy()
            return False
        self._policy = policy
        return True

    def _controls(self):
        if self._closed:
            return
        ready = bool(self._requested_email) and not self._busy
        self.email.setEnabled(not self._busy)
        policy_ready = self._policy_ready()
        if self.purpose == "register":
            self.policy_hint.setVisible(self._ordinary() and self._policy is not None and not policy_ready and not self._busy)
            self.owner_invite.setEnabled(not self._busy)
            self.policy_panel.setVisible(self._ordinary())
            # Unavailable policy must block signup, but an empty document pane
            # should not push the email and action fields below the fold.
            self.policy_tabs.setVisible(self._ordinary() and self._policy is not None)
            self.b_policy.setEnabled(not self._busy and self._ordinary())
            for check in self.policy_checks.values():
                check.setEnabled(not self._busy and self._policy is not None and self._ordinary())
        self.b_send.setEnabled(not self._busy and not self._cooldown.isActive() and policy_ready)
        self.b_complete.setEnabled(ready and policy_ready)
        self.b_close.setEnabled(not self._busy)
        for field in (self.token, self.password, self.repeat):
            field.setEnabled(ready)

    def _email_changed(self, value):
        self._set_outcome()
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

    def _missing_consent(self):
        self.status.clear()
        if self._policy is None:
            self.policy_hint.setText(ACC._POLICY_REQUIRED)
            self.policy_hint.show()
            self.b_policy.setFocus()
            return
        for index, check in enumerate(self.policy_checks.values()):
            if not check.isChecked():
                self.policy_tabs.setCurrentIndex(index)
                check.setFocus()
                self._content_scroll.ensureWidgetVisible(check)
                return

    def _confirmation_error(self, message):
        if self._ordinary():
            self.status.clear()
            self._set_outcome(message)
            self.token.setFocus()
        else:
            self.status.setText(message)

    def send(self):
        if self._closed or self._busy or self._cooldown.isActive():
            return
        self._set_outcome()
        if not self._policy_ready():
            self._missing_consent()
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
        purpose, policy_args = self._action(), self._policy_arguments()
        self._launch("send", lambda: ACC.request_challenge(email, purpose, **policy_args))

    def confirm(self):
        if self._closed or self._busy or not self._requested_email:
            return
        self._set_outcome()
        if not self._policy_ready():
            self._missing_consent()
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
        token = ACC.parse_confirmation(self.token.text(), self._action())
        password = self.password.text()
        repeated = self.repeat.text()
        # Clear all masked fields before any network call, even on failure.
        self._clear_secrets()
        if not token:
            self._confirmation_error("Вставьте код или ссылку из последнего письма CourtMonitor.")
            return
        if not ACC.password_valid(password):
            self._confirmation_error("Пароль должен содержать 12–128 символов (не более 256 байт).")
            return
        if password != repeated:
            self._confirmation_error("Пароли не совпадают.")
            return
        purpose, policy_args = self._action(), self._policy_arguments()
        self._launch("complete", lambda: ACC.complete_challenge(token, password, purpose, **policy_args))

    def _finished_event(self, action, ok, message):
        if self._closed:
            return
        self._busy = False
        if action == "policy":
            if ok and self._show_policy(message):
                self.status.clear()
                self.policy_hint.setText("Примите условия бесплатной регистрации и отдельно подтвердите ознакомление с политикой."
                                         + (" Затем введите код и пароль." if self._requested_email else " Затем запросите письмо."))
                self._controls()
                self.policy_tabs.tabBar().setFocus()
            else:
                self._forget_policy()
                self._controls()
                self._missing_consent()
            return
        if self._ordinary() and (action == "send" or (action == "complete" and not ok)):
            self._set_outcome(message)
        else:
            self.status.setText(message)
        if action == "send":
            if ok:
                self._requested_email = LIC._profile_email(self.email.text())
                self.b_send.setText("Запросить новое письмо")
            self._cooldown.start(60_000)
            if self._ordinary():
                # Never carry agreement or notice acknowledgment from email request into verification.
                # Refresh documents and require both new explicit acknowledgments.
                self.load_policy()
                return
        elif action == "complete" and ok:
            self.success_message = message
            self._clear_secrets()
            self.accept()
            return
        elif action == "complete" and self._ordinary():
            # A stale/unavailable policy or any failed confirmation is never
            # a signal to discard the outstanding challenge or switch modes.
            self.load_policy()
            return
        self._controls()
