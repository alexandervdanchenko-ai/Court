"""Вкладка «Настройки»: Telegram-бот, расписание, уведомления, автозапуск."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QScrollArea,
)

from . import __version__
from .paths import app_dir, cases_root
from .service import autostart_enabled, set_autostart, setting


class SettingsTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db, self.svc = db, service
        inner = QWidget(); lay = QVBoxLayout(inner)

        # --- Telegram ---
        g = QGroupBox("Telegram-бот"); f = QFormLayout(g)
        self.token = QLineEdit(db.get_setting("tg_token", "")); self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("Токен от @BotFather, вида 1234567890:AA…")
        show = QCheckBox("показать"); show.toggled.connect(lambda v: self.token.setEchoMode(QLineEdit.Normal if v else QLineEdit.Password))
        th = QHBoxLayout(); th.addWidget(self.token); th.addWidget(show)
        f.addRow("Токен бота:", th)
        self.proxy = QLineEdit(db.get_setting("tg_proxy", ""))
        self.proxy.setPlaceholderText("необязательно: http://адрес:порт или socks5://логин:пароль@адрес:порт")
        f.addRow("Прокси для Telegram:", self.proxy)
        self.api_base = QLineEdit(db.get_setting("tg_api_base", ""))
        self.api_base.setPlaceholderText("необязательно: адрес собственного ретранслятора Bot API вместо https://api.telegram.org")
        f.addRow("Сервер Bot API:", self.api_base)
        bh = QHBoxLayout()
        b0 = QPushButton("Проверить подключение"); b0.clicked.connect(self.test)
        b1 = QPushButton("Сохранить и запустить"); b1.clicked.connect(self.save_start)
        b2 = QPushButton("Остановить"); b2.clicked.connect(self.svc.stop_bot)
        bh.addWidget(b0); bh.addWidget(b1); bh.addWidget(b2); bh.addStretch()
        f.addRow("", bh)
        self.status = QLabel("—"); self.status.setWordWrap(True)
        self.svc.status.connect(self.status.setText)
        f.addRow("Состояние:", self.status)

        ph = QHBoxLayout()
        b3 = QPushButton("Код привязки владельца"); b3.clicked.connect(self.pair_code)
        b4 = QPushButton("Код приглашения коллеги"); b4.clicked.connect(self.invite_code)
        ph.addWidget(b3); ph.addWidget(b4); ph.addStretch()
        f.addRow("Доступ:", ph)
        f.addRow("", QLabel("Владелец привязывается один раз: получите код, откройте бота в Telegram и отправьте /start КОД.\n"
                            "Коллеги подключаются по одноразовым кодам (действуют 48 часов). В группе владелец отправляет /allowgroup."))
        self.users = QTableWidget(0, 4)
        self.users.setHorizontalHeaderLabels(["Имя / группа", "Роль", "Уведомления", ""])
        self.users.verticalHeader().setVisible(False); self.users.horizontalHeader().setStretchLastSection(True)
        self.users.setColumnWidth(0, 260); self.users.setMinimumHeight(140)
        f.addRow("Пользователи:", self.users)
        rb = QPushButton("Обновить список"); rb.clicked.connect(self.refresh_users)
        f.addRow("", rb)
        lay.addWidget(g)

        # --- расписание ---
        g2 = QGroupBox("Расписание (московское время)"); f2 = QFormLayout(g2)
        self.check_times = QLineEdit(setting(db, "check_times"))
        f2.addRow("Плановые проверки всех дел:", self.check_times)
        self.summary_time = QLineEdit(setting(db, "summary_time"))
        self.summary_on = QCheckBox("отправлять утреннюю сводку в Telegram"); self.summary_on.setChecked(setting(db, "summary_enabled") == "1")
        sh = QHBoxLayout(); sh.addWidget(self.summary_time); sh.addWidget(self.summary_on); sh.addStretch()
        f2.addRow("Сводка:", sh)
        self.auto_chain = QCheckBox("После плановой проверки искать рассмотренные дела в вышестоящих инстанциях (по УИД) "
                                    "и добавлять найденное в цепочку")
        self.auto_chain.setChecked(setting(db, "auto_chain") == "1")
        f2.addRow("Инстанции:", self.auto_chain)
        f2.addRow("", QLabel("Уведомления об изменениях отправляются в Telegram сразу после каждой проверки.\n"
                             "Программа должна быть запущена (достаточно значка в трее у часов). "
                             "Если компьютер был выключен, пропущенная проверка и сводка выполняются после запуска."))
        lay.addWidget(g2)

        # --- Windows ---
        g3 = QGroupBox("Windows"); v3 = QVBoxLayout(g3)
        self.win_notify = QCheckBox("Всплывающие уведомления Windows об изменениях"); self.win_notify.setChecked(setting(db, "notify_windows") == "1")
        self.to_tray = QCheckBox("При закрытии окна сворачивать в трей (программа продолжает работать)"); self.to_tray.setChecked(setting(db, "close_to_tray") == "1")
        self.autostart = QCheckBox("Запускать вместе с Windows (свёрнутой в трей)"); self.autostart.setChecked(autostart_enabled())
        for w in (self.win_notify, self.to_tray, self.autostart):
            v3.addWidget(w)
        from PySide6.QtWidgets import QComboBox
        th = QHBoxLayout()
        self.theme = QComboBox(); self.theme.addItem("Windows XP (проводник)", "xp"); self.theme.addItem("Стандартное", "standard")
        self.theme.setCurrentIndex(0 if setting(db, "theme") == "xp" else 1)
        th.addWidget(QLabel("Оформление:")); th.addWidget(self.theme); th.addStretch()
        v3.addLayout(th)
        lay.addWidget(g3)

        # --- обновления ---
        from . import updater
        g4 = QGroupBox("Обновления программы"); f4 = QFormLayout(g4)
        f4.addRow("Установлена:", QLabel(f"версия {__version__}, сборка {updater.current_build() or 'не определена'}"))
        self.auto_update = QCheckBox("Проверять новые версии автоматически (при запуске и каждые 6 часов)")
        self.auto_update.setChecked(setting(db, "auto_update") == "1")
        f4.addRow("", self.auto_update)
        self.gh_token = QLineEdit(db.get_setting("gh_token", "")); self.gh_token.setEchoMode(QLineEdit.Password)
        self.gh_token.setPlaceholderText("нужен, пока репозиторий программы закрытый (токен только для чтения)")
        f4.addRow("Токен GitHub:", self.gh_token)
        ub = QPushButton("Проверить обновления"); ub.clicked.connect(self.check_updates)
        f4.addRow("", ub)
        lay.addWidget(g4)

        save = QPushButton("Сохранить настройки"); save.clicked.connect(self.save)
        lay.addWidget(save, alignment=Qt.AlignLeft)

        info = QLabel(f"<b>Мониторинг судебных дел</b>, версия {__version__}<br>"
                      f"Рабочая папка: {app_dir()}<br>Папки дел и судебные акты: {cases_root()}<br>"
                      "Все сведения хранятся только на этом компьютере; для резервной копии скопируйте рабочую папку.")
        info.setTextFormat(Qt.RichText); info.setWordWrap(True)
        lay.addWidget(info)
        ob = QPushButton("Открыть рабочую папку")
        ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_dir()))))
        lay.addWidget(ob, alignment=Qt.AlignLeft); lay.addStretch()

        for lbl in inner.findChildren(QLabel):
            lbl.setWordWrap(True)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(inner)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.addWidget(scroll)
        self.refresh_users()

    def refresh(self):
        self.refresh_users()

    def refresh_users(self):
        rows = [(u["name"], "владелец" if u["role"] == "owner" else "коллега", u["muted"], ("u", u["user_id"]), u["role"] == "owner")
                for u in self.db.tg_users()]
        rows += [(g["title"], "группа", g["muted"], ("g", g["chat_id"]), False) for g in self.db.tg_groups()]
        self.users.setRowCount(len(rows))
        for r, (name, role, muted, key, owner) in enumerate(rows):
            self.users.setItem(r, 0, QTableWidgetItem(name or ""))
            self.users.setItem(r, 1, QTableWidgetItem(role))
            self.users.setItem(r, 2, QTableWidgetItem("выключены" if muted else "включены"))
            if not owner:
                b = QPushButton("Удалить")
                b.clicked.connect(lambda _=False, k=key: self.remove(k))
                self.users.setCellWidget(r, 3, b)

    def remove(self, key):
        kind, ident = key
        if QMessageBox.question(self, "Удаление", "Отозвать доступ?") != QMessageBox.Yes:
            return
        (self.db.tg_remove_user if kind == "u" else self.db.tg_remove_group)(ident)
        self.refresh_users()

    def check_updates(self):
        self.db.set_setting("gh_token", self.gh_token.text().strip())
        from .ui_update import check_now
        check_now(self, self.db)

    def test(self):
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, text = self.svc.test_connection(self.token.text(), self.proxy.text().strip(), self.api_base.text().strip())
        finally:
            QApplication.restoreOverrideCursor()
        (QMessageBox.information if ok else QMessageBox.warning)(self, "Проверка подключения", text)

    def save_start(self):
        self.db.set_setting("tg_token", "".join(self.token.text().split()))
        self.db.set_setting("tg_proxy", self.proxy.text().strip())
        self.db.set_setting("tg_api_base", self.api_base.text().strip())
        self.svc.start_bot()
        self.refresh_users()

    def pair_code(self):
        if any(u["role"] == "owner" for u in self.db.tg_users()):
            QMessageBox.information(self, "Владелец уже привязан",
                                    "Владелец бота уже привязан. Для коллег используйте код приглашения.")
            return
        code = self.svc.new_pair_code()
        QMessageBox.information(self, "Код привязки владельца",
                                f"Откройте бота в Telegram и отправьте:\n\n/start {code}\n\nКод одноразовый.")

    def invite_code(self):
        code = self.svc.new_invite()
        msg = QMessageBox(self); msg.setWindowTitle("Код приглашения")
        msg.setText(f"Передайте коллеге. Ему нужно открыть бота и отправить:\n\n/start {code}\n\n"
                    "Код одноразовый, действует 48 часов.")
        msg.setTextInteractionFlags(Qt.TextSelectableByMouse); msg.exec()

    def save(self):
        from .service import parse_times
        if not parse_times(self.check_times.text()) and self.check_times.text().strip():
            QMessageBox.warning(self, "Проверьте", "Время проверок укажите через запятую, например: 07:30, 13:00, 18:00")
            return
        self.db.set_setting("check_times", ", ".join(parse_times(self.check_times.text())))
        self.db.set_setting("summary_time", (parse_times(self.summary_time.text()) or ["08:00"])[0])
        self.db.set_setting("summary_enabled", "1" if self.summary_on.isChecked() else "0")
        self.db.set_setting("notify_windows", "1" if self.win_notify.isChecked() else "0")
        self.db.set_setting("close_to_tray", "1" if self.to_tray.isChecked() else "0")
        self.db.set_setting("auto_chain", "1" if self.auto_chain.isChecked() else "0")
        self.db.set_setting("auto_update", "1" if self.auto_update.isChecked() else "0")
        self.db.set_setting("gh_token", self.gh_token.text().strip())
        if self.theme.currentData() != setting(self.db, "theme"):
            self.db.set_setting("theme", self.theme.currentData())
            from PySide6.QtWidgets import QApplication
            from . import theme
            theme.apply(QApplication.instance(), self.theme.currentData())
            QMessageBox.information(self, "Оформление", "Оформление применено. Панель задач слева на вкладке «Дела» "
                                    "появится или исчезнет после перезапуска программы.")
        try:
            set_autostart(self.autostart.isChecked())
        except OSError as ex:
            QMessageBox.warning(self, "Автозапуск", f"Не удалось изменить автозапуск: {ex}")
        QMessageBox.information(self, "Настройки", "Настройки сохранены.")
