"""Экраны лицензирования: панель «Лицензия» в настройках и экран жёсткой блокировки при неоплате.

По умолчанию лицензирование выключено (license.py): эти экраны ничего не меняют и не показываются.
Экран блокировки НЕ показывает содержимое дел; данные и папки дел не удаляются ни при каком режиме.
Ключ активации - секрет: не выводится в журналы и диагностику, хранится через DPAPI (secretstore).
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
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

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout(); form.setContentsMargins(0, 0, 0, 0)
        self.server = QLineEdit(LIC.server_url(db))
        self.server.setReadOnly(LIC.COMMERCIAL_BUILD)
        self.server.setPlaceholderText("https://адрес-админ-центра (выдаёт разработчик)")
        form.addRow("Сервер лицензий:", self.server)
        if LIC.COMMERCIAL_BUILD:
            self.email = QLineEdit(db.get_setting(LIC.SETTING_ACCOUNT_EMAIL, "") or "")
            self.email.setPlaceholderText("Электронная почта")
            form.addRow("Электронная почта:", self.email)
        self.key = QLineEdit(); self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Пароль аккаунта" if LIC.COMMERCIAL_BUILD else "Ключ активации фирмы (не менее 50 символов)")
        show = QCheckBox("показать")
        show.toggled.connect(lambda v: self.key.setEchoMode(QLineEdit.Normal if v else QLineEdit.Password))
        kh = QHBoxLayout(); kh.addWidget(self.key); kh.addWidget(show)
        form.addRow("Пароль:" if LIC.COMMERCIAL_BUILD else "Ключ активации:", kh)
        lay.addLayout(form)
        bh = QHBoxLayout()
        self.b_activate = QPushButton("Войти" if LIC.COMMERCIAL_BUILD else "Активировать"); self.b_activate.setDefault(True)
        self.b_activate.clicked.connect(self.activate)
        self.b_refresh = QPushButton("Проверить лицензию")
        self.b_refresh.clicked.connect(self.refresh)
        bh.addWidget(self.b_activate); bh.addWidget(self.b_refresh)
        if LIC.COMMERCIAL_BUILD:
            self.b_logout = QPushButton("Выйти из аккаунта")
            self.b_logout.clicked.connect(self.logout)
            bh.addWidget(self.b_logout)
        bh.addStretch()
        lay.addLayout(bh)
        self.result = QLabel(""); self.result.setWordWrap(True)
        lay.addWidget(self.result)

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
            self.key.clear()
            ok, msg = _wait_cursor(lambda: LIC.desktop_logout(self.db))
            self.result.setText(msg)

    def refresh(self):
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
        self.setWindowTitle("CourtMonitor — требуется оплата подписки")
        self.setModal(True)
        self.setMinimumWidth(520)
        info = LIC.block_details(db)
        v = QVBoxLayout(self)
        title = QLabel("<b>Доступ к программе приостановлен</b>")
        title.setTextFormat(Qt.RichText)
        v.addWidget(title)
        lines = [info["reason_text"] or "Подписка не активна."]
        if info["firm"]:
            lines.append(f"Фирма: {info['firm']}")
        if info["paid_until"]:
            lines.append(f"Оплаченный период закончился: {info['paid_until']}")
        lines.append("Все дела, документы и настройки сохранены — после оплаты работа продолжится с того же места.")
        self.reason = QLabel("\n".join(lines)); self.reason.setWordWrap(True)
        v.addWidget(self.reason)
        g = QGroupBox("Вход в личный аккаунт" if LIC.COMMERCIAL_BUILD else "Активация после оплаты"); gv = QVBoxLayout(g)
        self.form = ActivationForm(db)
        self.form.on_unlocked = self.accept
        gv.addWidget(self.form)
        v.addWidget(g)
        self.b_quit = QPushButton("Выйти из программы")
        self.b_quit.clicked.connect(self.reject)
        v.addWidget(self.b_quit, alignment=Qt.AlignLeft)
        help_lbl = QLabel("Если ключ активации утерян или оплата уже прошла, а программа не разблокировалась — "
                          "обратитесь к разработчику (контакты — в разделе «О программе»).")
        help_lbl.setWordWrap(True)
        if LIC.COMMERCIAL_BUILD:
            help_lbl.setText("Если вы вошли на другом компьютере, дождитесь завершения предыдущего офлайн-разрешения. "
                             "Ваши локальные файлы сохраняются. Продление и восстановление выполняются в личном кабинете.")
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
        threading.Thread(target=run, daemon=True, name="Вход в личный аккаунт").start()

    def _account_tick(self):
        if not LIC.hard_locked(self.db):
            self.accept()
        else:
            info = LIC.block_details(self.db)
            self.reason.setText((info["reason_text"] or "Требуется вход.") +
                                "\nВсе дела, документы и настройки сохранены на компьютере.")


class LicensePanel(QWidget):
    """Панель «Лицензия» в настройках: состояние подписки, активация, режим блокировки."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel(""); self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.form = ActivationForm(db)
        self.form.on_unlocked = self.refresh_panel
        v.addWidget(self.form)
        g = QGroupBox("Режим при отсутствии оплаты"); gv = QVBoxLayout(g)
        self.mode = QComboBox()
        for m in LIC.LOCK_MODES:
            self.mode.addItem(LOCK_MODE_TITLES[m], m)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        gv.addWidget(self.mode)
        self.mode_note = QLabel(""); self.mode_note.setWordWrap(True)
        self.mode_note.setStyleSheet("color:#667085")
        gv.addWidget(self.mode_note)
        v.addWidget(g)
        v.addStretch()
        self.refresh_panel()

    def refresh_panel(self):
        self.status.setText(LIC.status_text(self.db))
        info = LIC.block_details(self.db)
        server_mode = LIC.server_lock_mode(self.db)
        self.mode.blockSignals(True)
        idx = self.mode.findData(info["lock_mode"])
        self.mode.setCurrentIndex(max(0, idx))
        self.mode.blockSignals(False)
        self.mode.setEnabled(not LIC.COMMERCIAL_BUILD and server_mode is None)
        if LIC.COMMERCIAL_BUILD:
            self.mode_note.setText("В коммерческой версии действует обязательная полная блокировка.")
        elif server_mode is not None:
            self.mode_note.setText("Режим задан подписанной лицензией владельца и не изменяется на компьютере.")
        else:
            self.mode_note.setText("Лицензия режим не задаёт — действует выбранный здесь. "
                                   "Изменение вступает в силу после перезапуска программы.")

    def _mode_changed(self):
        if not LIC.COMMERCIAL_BUILD:
            self.db.set_setting(LIC.SETTING_LOCK_MODE, self.mode.currentData())

    def show_message(self, text):
        QMessageBox.information(self, "Лицензия", text)
