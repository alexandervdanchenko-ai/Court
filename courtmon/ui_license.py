"""Экраны лицензирования: панель «Лицензия» в настройках и экран жёсткой блокировки при неоплате.

По умолчанию лицензирование выключено (license.py): эти экраны ничего не меняют и не показываются.
Экран блокировки НЕ показывает содержимое дел; данные и папки дел не удаляются ни при каком режиме.
Ключ активации - секрет: не выводится в журналы и диагностику, хранится через DPAPI (secretstore).
"""
from PySide6.QtCore import Qt, QTimer, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget, QScrollArea, QFrame,
)

from . import license as LIC

LOCK_MODE_TITLES = {
    "soft": "Мягкая: останавливаются мониторинг, бот и ИИ, просмотр дел остаётся",
    "hard": "Жёсткая: доступ к программе закрывается до оплаты (данные сохраняются)",
}


def _wait_cursor(fn):
    """Сетевой вызов активации/проверки - с курсором ожидания, чтобы было видно, что программа не зависла."""
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        return fn()
    finally:
        QApplication.restoreOverrideCursor()


class ActivationForm(QWidget):
    """Общая часть: адрес сервера, ключ активации, кнопки «Активировать» и «Проверить лицензию»."""

    _payment_result = Signal(bool, object)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._payment_busy = False
        self._cabinet_check_armed = False
        self._account_dialog_open = False
        self._payment_result.connect(self._payment_done, Qt.QueuedConnection)
        if LIC.COMMERCIAL_BUILD:
            self._build_commercial_form()
            return
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout(); form.setContentsMargins(0, 0, 0, 0)
        self.server = QLineEdit(LIC.server_url(db))
        self.server.setPlaceholderText("https://адрес-админ-центра (выдаёт разработчик)")
        form.addRow("Сервер лицензий:", self.server)
        self.key = QLineEdit(); self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Ключ активации фирмы (не менее 50 символов)")
        show = QCheckBox("показать")
        show.toggled.connect(lambda v: self.key.setEchoMode(QLineEdit.Normal if v else QLineEdit.Password))
        kh = QHBoxLayout(); kh.addWidget(self.key); kh.addWidget(show)
        form.addRow("Ключ активации:", kh)
        lay.addLayout(form)
        bh = QHBoxLayout()
        self.b_activate = QPushButton("Активировать"); self.b_activate.setDefault(True)
        self.b_activate.clicked.connect(self.activate)
        self.b_refresh = QPushButton("Проверить лицензию")
        self.b_refresh.clicked.connect(self.refresh)
        bh.addWidget(self.b_activate); bh.addWidget(self.b_refresh); bh.addStretch()
        lay.addLayout(bh)
        self.result = QLabel(""); self.result.setWordWrap(True)
        self.result.setTextFormat(Qt.PlainText)
        self.result.setProperty("boundedInfo", True)
        lay.addWidget(self.result)

    def _build_commercial_form(self):
        from .ui_cabinet_layout import apply_cabinet_style, section, label, compact_input, add_field, actions, ActionResult, CabinetGrid
        from .ui_common import FlowLayout
        apply_cabinet_style(self, "cmCabinetActions")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(7)
        renewal, renew = section("Продление подписки",
                                 "Продление вручную через СБП, без автосписаний. Цена и статус заказа — в веб-кабинете.")
        self.b_cabinet = QPushButton("Личный кабинет / оплата")
        self.b_cabinet.clicked.connect(self.open_cabinet)
        self.b_cabinet.setToolTip("Открывает только доверенный веб-кабинет. Если заказ уже создан, продолжите его там. Возврат не подтверждает оплату.")
        self.b_refresh = QPushButton("Проверить оплату и лицензию")
        self.b_refresh.setToolTip("Сверяет прежний заказ и подписанное разрешение сервера. Не создаёт новый платёж.")
        self.b_refresh.clicked.connect(self.refresh)
        actions(renew, self.b_cabinet, self.b_refresh)
        feedback = QScrollArea()
        feedback.setObjectName("accountActionFeedback")
        feedback.setWidgetResizable(True)
        feedback.setFrameShape(QFrame.NoFrame)
        feedback.setMinimumHeight(48)
        feedback.setMaximumHeight(120)

        class BoundedResult(ActionResult):
            def setText(self, text):
                super().setText(text)
                feedback.setVisible(bool(text))

        self.result = BoundedResult()
        feedback.setWidget(self.result)
        self.result.hide()
        feedback.hide()
        renew.addWidget(feedback)

        account, account_body = section("Учётная запись")
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(7)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.email = compact_input(QLineEdit(self.db.get_setting(LIC.SETTING_ACCOUNT_EMAIL, "") or ""))
        self.email.setPlaceholderText("name@example.ru")
        add_field(form, "Электронная почта", self.email)
        self.key = compact_input(QLineEdit(), width=310)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Пароль аккаунта")
        self.key.setMinimumWidth(200)
        self.show_password = QPushButton("Показать")
        self.show_password.setCheckable(True)
        self.show_password.setAutoDefault(False)
        self.show_password.setAccessibleName("Показать пароль")
        def toggle_password(visible):
            self.key.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
            self.show_password.setText("Скрыть" if visible else "Показать")
            self.show_password.setAccessibleName("Скрыть пароль" if visible else "Показать пароль")
        self.show_password.toggled.connect(toggle_password)
        password_box = QWidget()
        password_row = FlowLayout(password_box, spacing=6)
        password_row.addWidget(self.key)
        password_row.addWidget(self.show_password)
        caption = label("Пароль")
        caption.setBuddy(self.key)
        form.addRow(caption, password_box)
        self.server = compact_input(QLineEdit(LIC.server_url(self.db)))
        self.server.setReadOnly(True)
        self.server.setToolTip("Доверенный адрес сервера лицензий задан в сборке.")
        add_field(form, "Сервер лицензий", self.server)
        account_body.addLayout(form)
        self.b_activate = QPushButton("Войти")
        self.b_activate.setProperty("cabinetPrimary", True)
        self.b_activate.clicked.connect(self.activate)
        self.b_register = QPushButton("Создать аккаунт (7 дней бесплатно)")
        self.b_register.setToolTip("7 дней бесплатно, без банковской карты и автосписаний. Условия и срок уточняются в кабинете.")
        self.b_register.clicked.connect(lambda: self.open_account_challenge("register"))
        self.b_reset = QPushButton("Восстановить пароль")
        self.b_reset.clicked.connect(lambda: self.open_account_challenge("reset"))
        actions(account_body, self.b_activate, self.b_register, self.b_reset)
        self.b_activate.setDefault(True)

        sessions, session_body = section("Устройства и сеансы",
                                       "Один активный ПК. Выход не удаляет локальные дела.")
        self.b_logout = QPushButton("Выйти из аккаунта")
        self.b_logout.clicked.connect(self.logout)
        self.b_forget = QPushButton("Забыть сеанс")
        self.b_forget.clicked.connect(self.forget)
        actions(session_body, self.b_logout, self.b_forget)
        lay.addWidget(CabinetGrid((renewal, account, sessions),
                                  ((0, 0, 1, 1), (0, 1, 2, 1), (1, 0, 1, 1))))
        QApplication.instance().applicationStateChanged.connect(self._application_state_changed)

    def open_account_challenge(self, purpose):
        if not LIC.COMMERCIAL_BUILD or self._account_dialog_open or purpose not in ("register", "reset"):
            return
        if LIC._secure_account_token(self.db):
            self.result.setText("Сначала выйдите из текущего сеанса или завершите его на сервере.")
            return
        if purpose == "register":
            if (self.db.get_setting(LIC.SETTING_PROFILE_OWNER, "") or
                    self.db.get_setting(LIC.SETTING_ACCOUNT_EMAIL, "")):
                self.result.setText("Эта рабочая база уже связана с аккаунтом. Войдите под прежней почтой, восстановите пароль или используйте отдельный новый профиль Windows.")
                return
            from . import secretstore
            if not secretstore.available():
                self.result.setText("Защищённое хранилище Windows недоступно. Регистрацию следует выполнять после восстановления защищённого входа.")
                return
        from .ui_account_registration import EmailChallengeDialog
        self.key.setText("")
        dlg = EmailChallengeDialog(self.db, purpose, self.email.text().strip(), self)
        self._account_dialog_open = True
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                # The server verifies the address encoded in the token, but
                # does not echo it in the response. Prefill only the user's
                # own input and require an explicit ordinary desktop login.
                self.email.setText(dlg.email.text().strip())
                self.result.setText(dlg.success_message)
                self.key.setFocus()
        finally:
            self._account_dialog_open = False
            dlg.deleteLater()

    def open_cabinet(self):
        if not LIC.COMMERCIAL_BUILD or self._payment_busy:
            return
        if self._cabinet_check_armed:
            self.result.setText("Кабинет уже открыт. Продолжите прежний заказ в браузере или нажмите «Проверить оплату и лицензию».")
            return
        from .personal_cabinet import trusted_cabinet_url
        try:
            # The fixed commercial origin only; no provider URL, login token,
            # query/return status, password or user input is accepted here.
            url = trusted_cabinet_url(LIC.server_url(self.db))
        except Exception:
            self.result.setText("Недопустимый адрес личного кабинета. Обратитесь в поддержку.")
            return
        try:
            self._cabinet_check_armed = bool(QDesktopServices.openUrl(QUrl(url)))
        except Exception:
            self._cabinet_check_armed = False
        self.result.setText("Кабинет открыт. Возврат в программу не подтверждает платёж; статус сверяется с сервером."
                            if self._cabinet_check_armed else
                            "Не удалось открыть кабинет. Повторите позже; новый платёж не создан.")

    def _application_state_changed(self, state):
        # This is a one-shot UI event, not recurring polling and not a trusted
        # payment callback. Existing 30s lease polling continues independently.
        if state == Qt.ApplicationActive and self._cabinet_check_armed:
            self._cabinet_check_armed = False
            self._start_payment_check()

    def _start_payment_check(self):
        self._cabinet_check_armed = False
        if self._payment_busy:
            return
        self._payment_busy = True
        self.b_refresh.setEnabled(False)
        self.b_cabinet.setEnabled(False)
        self.result.setText("Проверяем прежний платёж и подписанное разрешение сервера. Новый заказ не создаётся…")
        path = self.db.path

        def run():
            from .db import Database
            temporary = None
            try:
                temporary = Database(path)
                ok, msg = LIC.desktop_payment_check(temporary)
            except Exception:
                ok, msg = False, "Не удалось проверить оплату и лицензию. Повторите позже."
            finally:
                if temporary is not None:
                    temporary.conn.close()
            try:
                self._payment_result.emit(ok, msg)
            except RuntimeError:
                # The form may already have closed during the bounded request.
                pass

        from . import ui_jobs
        try:
            # A locked subscription must be able to check for renewal. This
            # read/reconcile operation never requires or enables paid features.
            ui_jobs.start(run, name="Проверка оплаты и лицензии")
        except Exception:
            self._payment_done(False, "Не удалось начать проверку. Повторите позже.")

    def _payment_done(self, ok, msg):
        self._payment_busy = False
        self.b_refresh.setEnabled(True)
        self.b_cabinet.setEnabled(True)
        # A pending payment and an already active lease can coexist: do not
        # show a green checkmark implying payment success.
        if isinstance(msg, LIC.RejectedPermitNotice):
            msg = msg.for_display(self.db)
        self.result.setText(msg)
        if ok and not LIC.is_blocked(self.db):
            self.on_unlocked()
        else:
            self.on_payment_checked()
            self._schedule_hard_lock()

    def _schedule_hard_lock(self):
        if LIC.COMMERCIAL_BUILD and LIC.hard_locked(self.db):
            # Reuse the one existing MainWindow guard, after the current slot returns.
            for window in QApplication.topLevelWidgets():
                enforce = getattr(window, "enforce_license_lock", None)
                if callable(enforce):
                    QTimer.singleShot(0, enforce)
                    break

    def on_payment_checked(self):
        """Refresh a visible subscription status even when payment is pending."""

    def _save_server(self):
        if not LIC.COMMERCIAL_BUILD:
            self.db.set_setting(LIC.SETTING_SERVER, self.server.text().strip())

    def _done(self, ok, msg):
        self.result.setText(("✔ " if ok else "✖ ") + msg)
        if ok and not LIC.is_blocked(self.db):
            self.on_unlocked()

    def on_unlocked(self):
        """Переопределяется: что делать после успешной разблокировки (закрыть диалог, обновить панель)."""

    def activate(self):
        if LIC.COMMERCIAL_BUILD:
            email, password = self.email.text().strip(), self.key.text()
            self.key.clear()
            if not email or not password:
                self.result.setText("Введите электронную почту и пароль.")
                return
            ok, msg = _wait_cursor(lambda: LIC.desktop_login(self.db, email, password))
            if isinstance(msg, LIC.DesktopTransferRequiredMessage):
                if QMessageBox.question(self, "Перенос лицензии",
                        "На другом компьютере есть действующий сеанс. Перенести лицензию на этот компьютер? "
                        "Предыдущий сеанс будет завершён; новая лицензия активируется после подтверждения выхода "
                        "или окончания прежнего разрешения (до 72 часов). Дела и документы не удаляются. "
                        "Если использовалась экспериментальная синхронизация телефона, потребуется повторное сопряжение.",
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    ok, msg = _wait_cursor(lambda: LIC.desktop_login(self.db, email, password, transfer=True))
            self._done(ok, msg)
            return
        self._save_server()
        key = self.key.text().strip()
        if not key:
            self.result.setText("Введите ключ активации.")
            return
        ok, msg = _wait_cursor(lambda: LIC.activate(self.db, key))
        self._done(ok, msg)

    def logout(self):
        if LIC.COMMERCIAL_BUILD:
            from .ui_client_directory_integration import close_clients_for_transition
            if not close_clients_for_transition(self,self.db):
                return
            self.key.clear()
            ok, msg = _wait_cursor(lambda: LIC.desktop_logout(self.db))
            self.result.setText(msg)
            self._schedule_hard_lock()

    def forget(self):
        if not LIC.COMMERCIAL_BUILD or not LIC.is_blocked(self.db):
            return
        if QMessageBox.question(self, "Забыть сеанс",
                                "Защищённый токен будет удалён с ПК. Если сервер ещё не подтвердил "
                                "выход, следующему входу может потребоваться дождаться окончания "
                                "предыдущего разрешения. Ваши дела и документы останутся на ПК. Войти в эту базу можно под прежней почтой.") != QMessageBox.Yes:
            return
        from .ui_client_directory_integration import close_clients_for_transition
        if not close_clients_for_transition(self,self.db):
            return
        if LIC.forget_desktop_session(self.db):
            self.result.setText("Сеанс удалён с этого компьютера. Войдите под прежней почтой.")
        else:
            self.result.setText("Предыдущие операции ещё завершаются. Повторите позже.")

    def refresh(self):
        if LIC.COMMERCIAL_BUILD:
            self._start_payment_check()
            return
        self._save_server()
        ok, msg = _wait_cursor(lambda: LIC.refresh(self.db))
        self._done(ok, msg if ok else f"Лицензия не обновлена ({msg}).")


class LockDialog(QDialog):
    """Экран жёсткой блокировки: вместо реестра дел. Закрытие без разблокировки = выход из программы.

    Содержимое дел не отображается. Данные, документы и настройки сохраняются; разблокировка - оплатой
    и активацией (или успешной проверкой лицензии на сервере)."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("CourtMonitor — вход или продление подписки" if LIC.COMMERCIAL_BUILD else
                            "CourtMonitor — требуется оплата подписки")
        self.setModal(True)
        outer = QVBoxLayout(self)
        title = QLabel("<b>Доступ к программе приостановлен</b>")
        title.setTextFormat(Qt.RichText)
        title.setWordWrap(True)
        outer.addWidget(title)
        body = QWidget()
        v = QVBoxLayout(body); v.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(); scroll.setObjectName("lockContentScroll"); scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True); scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        if LIC.COMMERCIAL_BUILD:
            from .personal_cabinet import summary_text
            lines = [summary_text(db)]
        else:
            info = LIC.block_details(db)
            lines = [info["reason_text"] or "Подписка не активна."]
            if info["firm"]:
                lines.append(f"Фирма: {info['firm']}")
            if info["paid_until"]:
                lines.append(f"Оплаченный период закончился: {info['paid_until']}")
        lines.append("Все дела, документы и настройки сохранены — после оплаты работа продолжится с того же места.")
        self.reason = QLabel("\n".join(lines)); self.reason.setWordWrap(True)
        self.reason.setTextFormat(Qt.PlainText)
        self.reason.setProperty("boundedInfo", True)
        v.addWidget(self.reason)
        g = QGroupBox("Вход или регистрация личного аккаунта" if LIC.COMMERCIAL_BUILD else "Активация после оплаты"); gv = QVBoxLayout(g)
        self.form = ActivationForm(db)
        self.form.on_unlocked = self.accept
        gv.addWidget(self.form)
        v.addWidget(g)
        self.b_quit = QPushButton("Выйти из программы")
        self.b_quit.clicked.connect(self.reject)
        outer.addWidget(self.b_quit, alignment=Qt.AlignLeft)
        help_lbl = QLabel("Если ключ активации утерян или оплата уже прошла, а программа не разблокировалась — "
                          "обратитесь к разработчику (контакты — в разделе «О программе»).")
        help_lbl.setWordWrap(True)
        if LIC.COMMERCIAL_BUILD:
            help_lbl.setText("Новый пользователь может зарегистрироваться здесь и подтвердить почту для 7 пробных дней. "
                             "Если вы вошли на другом компьютере, дождитесь завершения предыдущего офлайн-разрешения. "
                             "Ваши локальные файлы сохраняются. Продление выполняется в личном кабинете. "
                             "Вернитесь в программу после оплаты или нажмите «Проверить оплату и лицензию».")
            self.b_support = QPushButton("Отчёт в техническую поддержку")
            self.b_support.clicked.connect(self.open_support)
            outer.addWidget(self.b_support, alignment=Qt.AlignLeft)
            self._support_open = False
            self._release_polling = False
            self._release_ready_ticks = 0
            self._release_next = 0.0
            self._account_timer = QTimer(self)
            self._account_timer.timeout.connect(self._account_tick)
            self._account_timer.start(1000)
            if parent is None:
                # На первом входе MainWindow/Service ещё не создаются.
                # Pending lease проверяется отдельным потоком, не блокируя диалог.
                self._polling = False
                self._account_poll_timer = QTimer(self)
                self._account_poll_timer.timeout.connect(self._poll_account)
                self._account_poll_timer.start(30_000)
        v.addWidget(help_lbl)
        # Keep the application lock modal; only the internal content scrolls.
        # Exit/support remain outside the scroll region at large Windows scaling.
        from .ui_common import wrap_rows, fit_to_screen
        wrap_rows(self, min_width=300)
        fit_to_screen(self, 620, 560)

    def open_support(self):
        from .ui_personal_diagnostics import SupportReportDialog
        self._support_open = True
        try:
            SupportReportDialog(self.db, self).exec()
        finally:
            self._support_open = False

    def _poll_account(self):
        if self._polling or not LIC._secure_account_token(self.db):
            return
        import threading
        self._polling = True
        path = self.db.path

        def run():
            from .db import Database
            temporary = None
            try:
                temporary = Database(path)
                LIC.refresh(temporary)
            except Exception:
                pass
            finally:
                if temporary is not None:
                    temporary.conn.close()
                self._polling = False
        from . import ui_jobs
        ui_jobs.start(run, name="Вход в личный аккаунт")

    def _account_tick(self):
        if not LIC.hard_locked(self.db):
            if not self._support_open and not self.form._account_dialog_open:
                self.accept()
        else:
            from .personal_cabinet import summary_text
            self.reason.setText(summary_text(self.db) +
                                "\nВсе дела, документы и настройки сохранены на компьютере.")
            self._maybe_release()

    def _maybe_release(self):
        # Подтверждение НЕ является обычным poll. Если не можем доказать
        # остановку локальных обработчиков, ждём окончания подписанного lease.
        import threading
        import time
        if self._release_polling or time.monotonic() < self._release_next:
            return
        if self.db.get_setting(LIC.SETTING_ACCOUNT_STATUS, "") not in ("replaced", "logout_pending"):
            self._release_ready_ticks = 0
            return
        if not LIC._secure_account_token(self.db):
            return
        parent = self.parent()
        if parent is not None:
            parent.svc.begin_license_drain()
        others = [w for w in QApplication.topLevelWidgets() if w is not self and w.isVisible()]
        qt_threads = QApplication.instance().findChildren(QThread)
        if parent is not None:
            qt_threads += parent.findChildren(QThread)
        # Не допускаем ack при оставшихся UI/background работах.
        # Idle-потоки исполнителей проверяются ещё и через их очереди.
        workers = [t for t in threading.enumerate()
                   if t is not threading.main_thread()
                   and not t.name.startswith("Исполнитель: ")]
        ready = (not others and not workers and not any(t.isRunning() for t in qt_threads)
                 and (parent is None or (not parent.isVisible()
                      and parent.svc.license_drained())))
        if not ready:
            self._release_ready_ticks = 0
            return
        self._release_ready_ticks += 1
        if self._release_ready_ticks < 2:
            return
        self._release_next = time.monotonic() + 15
        self._release_polling = True
        path = self.db.path

        def run():
            from .db import Database
            temporary = None
            try:
                temporary = Database(path)
                LIC.release_after_drain(temporary)
            except Exception:
                pass
            finally:
                if temporary is not None:
                    temporary.conn.close()
                self._release_polling = False
        from . import ui_jobs
        ui_jobs.start(run, name="Подтверждение выхода")


class LicensePanel(QWidget):
    """Панель «Лицензия» в настройках: состояние подписки, активация, режим блокировки."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0)
        if LIC.COMMERCIAL_BUILD:
            from .ui_cabinet_layout import apply_cabinet_style, CabinetOverview, section, label, actions, CabinetGrid
            apply_cabinet_style(self, "cmPersonalCabinet")
            v.setContentsMargins(6, 6, 6, 6)
            v.setSpacing(7)
            self.status = CabinetOverview()
            v.addWidget(self.status)
            self.form = ActivationForm(db)
            self.form.on_unlocked = self.refresh_panel
            self.form.on_payment_checked = self.refresh_panel
            v.addWidget(self.form)
            access, access_body = section("Режим доступа")
            self.mode = QComboBox()
            self.mode.addItem("Полная блокировка", "hard")
            self.mode.setMaximumWidth(260)
            self.mode.currentIndexChanged.connect(self._mode_changed)
            access_body.addWidget(self.mode, alignment=Qt.AlignLeft)
            self.mode_note = label("", hint=True)
            access_body.addWidget(self.mode_note)
            support, support_body = section("Техническая поддержка",
                                            "Перед отправкой проверьте содержимое отчёта.")
            self.b_support = QPushButton("Отчёт в техническую поддержку")
            self.b_support.clicked.connect(self.open_support)
            actions(support_body, self.b_support)
            v.addWidget(CabinetGrid((access, support), ((0, 0, 1, 1), (0, 1, 1, 1))))
        else:
            self.status = QLabel(""); self.status.setWordWrap(True)
            v.addWidget(self.status)
            self.form = ActivationForm(db)
            self.form.on_unlocked = self.refresh_panel
            self.form.on_payment_checked = self.refresh_panel
            v.addWidget(self.form)
            g = QGroupBox("Режим при отсутствии оплаты"); gv = QVBoxLayout(g)
            self.mode = QComboBox()
            for m in LIC.LOCK_MODES:
                self.mode.addItem(LOCK_MODE_TITLES[m], m)
            self.mode.currentIndexChanged.connect(self._mode_changed)
            gv.addWidget(self.mode)
            self.mode_note = QLabel(""); self.mode_note.setWordWrap(True)
            self.mode_note.setObjectName("dialogDescription")
            gv.addWidget(self.mode_note)
            v.addWidget(g)
        v.addStretch()
        self.refresh_panel()

    def open_support(self):
        from .ui_personal_diagnostics import SupportReportDialog
        SupportReportDialog(self.db, self).exec()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_panel()  # current local signed state; no extra network cycle

    def refresh_panel(self):
        if LIC.COMMERCIAL_BUILD:
            from .personal_cabinet import cabinet_snapshot
            self.status.set_snapshot(cabinet_snapshot(self.db))
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(max(0, self.mode.findData("hard")))
            self.mode.blockSignals(False)
            self.mode.setEnabled(False)
            self.mode_note.setText("В коммерческой версии действует обязательная полная блокировка.")
            return
        self.status.setText(LIC.status_text(self.db))
        info = LIC.block_details(self.db)
        server_mode = LIC.server_lock_mode(self.db)
        self.mode.blockSignals(True)
        idx = self.mode.findData(info["lock_mode"])
        self.mode.setCurrentIndex(max(0, idx))
        self.mode.blockSignals(False)
        self.mode.setEnabled(server_mode is None)
        if server_mode is not None:
            self.mode_note.setText("Режим задан подписанной лицензией владельца и не изменяется на компьютере.")
        else:
            self.mode_note.setText("Лицензия режим не задаёт — действует выбранный здесь. "
                                   "Изменение вступает в силу после перезапуска программы.")

    def _mode_changed(self):
        if not LIC.COMMERCIAL_BUILD:
            self.db.set_setting(LIC.SETTING_LOCK_MODE, self.mode.currentData())

    def show_message(self, text):
        QMessageBox.information(self, "Лицензия", text)
