"""Вкладка «Настройки»: Telegram-бот, расписание, уведомления, автозапуск."""
import sqlite3
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHeaderView, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QScrollArea, QTabWidget, QGridLayout, QSizePolicy,
)

from . import __version__
from . import blocks as BLK
from .paths import (app_dir, cases_root, CasesRootUnavailable,
                    configured_cases_directory)
from .service import autostart_enabled, set_autostart, setting
from .settings_layout import help_label

# подвкладки окна настроек: ключ -> заголовок
SETTINGS_PAGES = [
    ("cases", "Дела и мониторинг"),
    ("portals", "Подключения"),
    ("notify", "Уведомления"),
    ("sync", "Синхронизация"),
    ("perf", "Производительность"),
    ("look", "Внешний вид и поддержка"),
    ("blocks", "Блоки функций"),
    ("license", "Лицензия"),
]


class SettingsTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db, self.svc = db, service
        self.subtabs = QTabWidget()
        self.subtabs.setUsesScrollButtons(True)
        self.subtabs.setElideMode(Qt.ElideNone)
        self.subtabs.tabBar().setExpanding(False)
        self.subtabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.subtabs.setMinimumSize(0, 0)
        self._pages = {}
        self._page_widgets = {}
        from . import license as LIC
        for key, title in SETTINGS_PAGES:
            page = QWidget(); pl = QVBoxLayout(page)
            sc = QScrollArea(); sc.setWidgetResizable(True); sc.setWidget(page)
            self._pages[key] = pl
            self._page_widgets[key] = sc
            if key == "license" and LIC.COMMERCIAL_BUILD:
                title = "Личный кабинет CourtMonitor"
            idx = self.subtabs.addTab(sc, title)
            self.subtabs.setTabToolTip(idx, title)
        lay = self._pages["cases"]        # «неразобранные» группы попадают сюда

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
        b5 = QPushButton("Код доступа доверителя…"); b5.clicked.connect(self.client_invite)
        ph.addWidget(b3); ph.addWidget(b4); ph.addWidget(b5); ph.addStretch()
        f.addRow("Доступ:", ph)
        f.addRow("", help_label("Подключайте только нужных пользователей. Доверитель видит только свои дела.", "Владелец привязывается один раз: получите код, откройте бота в Telegram и отправьте /start КОД.\n"
                            "Коллеги подключаются по одноразовым кодам (действуют 48 часов). В группе владелец отправляет /allowgroup.\n"
                            "Доверитель по своему коду видит только дела, где он указан доверителем (сведения с сайтов судов)."))
        self.client_notify = QCheckBox("Уведомлять доверителей об изменениях по их делам")
        self.client_notify.setChecked(setting(db, "tg_client_notify") == "1")
        f.addRow("", self.client_notify)
        self.users = QTableWidget(0, 4)
        self.users.setHorizontalHeaderLabels(["Имя / группа", "Роль", "Уведомления", ""])
        self.users.verticalHeader().setVisible(False)
        header = self.users.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(38)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        self.users.setColumnWidth(3, 92)
        self.users.setMinimumHeight(140)
        f.addRow(QLabel("Пользователи:"))
        f.addRow(self.users)
        rb = QPushButton("Обновить список"); rb.clicked.connect(self.refresh_users)
        rrow = QHBoxLayout(); rrow.setContentsMargins(0, 0, 0, 0); rrow.addWidget(rb); rrow.addStretch()
        f.addRow("", rrow)
        self._ics_scope_keys = []
        if LIC.COMMERCIAL_BUILD:
            scope_button = QPushButton("Состав календаря для выбранного чата")
            scope_button.clicked.connect(self.choose_ics_scope)
            f.addRow("", scope_button)
        from .settings_layout import fold_advanced
        fold_advanced(f, (self.proxy, self.api_base))
        self._pages["notify"].addWidget(g)

        # --- расписание ---
        g2 = QGroupBox("Расписание (московское время)"); f2 = QFormLayout(g2)
        self.check_times = QLineEdit(setting(db, "check_times"))
        f2.addRow("Плановые проверки всех дел:", self.check_times)
        self.summary_time = QLineEdit(setting(db, "summary_time"))
        self.summary_on = QCheckBox("отправлять утреннюю сводку в Telegram"); self.summary_on.setChecked(setting(db, "summary_enabled") == "1")
        self.greet_on = QCheckBox("с суммами: осталось получить, заявлено к взысканию")
        self.greet_on.setChecked(db.get_setting("tg_greeting", "1") == "1")
        self.greet_on.setToolTip("Перед сводкой — сообщение с суммами из вкладки «Суммы» карточек дел: осталось получить "
                                 "по решениям и заявлено к взысканию, рост за сутки (доверителям не отправляется)")
        sh = QHBoxLayout(); sh.addWidget(self.summary_time); sh.addWidget(self.summary_on); sh.addWidget(self.greet_on)
        sh.addStretch()
        f2.addRow("Сводка:", sh)
        self.auto_chain = QCheckBox("После плановой проверки искать рассмотренные дела в вышестоящих инстанциях (по УИД) "
                                    "и добавлять найденное в цепочку")
        self.auto_chain.setChecked(setting(db, "auto_chain") == "1")
        f2.addRow("Инстанции:", self.auto_chain)
        f2.addRow("", help_label("Проверки и сводки выполняются, пока программа запущена.", "Уведомления об изменениях отправляются в Telegram сразу после каждой проверки.\n"
                             "Программа должна быть запущена (достаточно значка в трее у часов). "
                             "Если компьютер был выключен, пропущенная проверка и сводка выполняются после запуска."))
        lay.addWidget(g2)

        # --- Windows: уведомления в трее (вкладка «Уведомления») ---
        gwin = QGroupBox("Уведомления Windows"); vwin = QVBoxLayout(gwin)
        self.win_notify = QCheckBox("Всплывающие уведомления в трее (изменения по делам, обновления, ошибки синхронизации)")
        self.win_notify.setChecked(db.get_setting("tray_notify", "0") == "1")
        self.win_notify.setToolTip("По умолчанию выключены. Быстро включить или выключить — правой кнопкой по значку "
                                   "программы в трее → «Всплывающие уведомления». Telegram-уведомления от этого не зависят.")
        vwin.addWidget(self.win_notify)
        self._pages["notify"].addWidget(gwin)

        # --- Windows: поведение окна и оформление (вкладка «Внешний вид») ---
        g3 = QGroupBox("Windows"); v3 = QVBoxLayout(g3)
        self.to_tray = QCheckBox("При закрытии окна сворачивать в трей (программа продолжает работать)"); self.to_tray.setChecked(setting(db, "close_to_tray") == "1")
        self.autostart = QCheckBox("Запускать вместе с Windows (свёрнутой в трей)"); self.autostart.setChecked(autostart_enabled())
        for w in (self.to_tray, self.autostart):
            v3.addWidget(w)
        th = QHBoxLayout()
        self.theme = QComboBox()
        from . import theme as _theme
        for key, title in _theme.choices():
            self.theme.addItem(title, key)
        self.theme.setToolTip("То же можно выбрать кнопкой «Оформление» в правом нижнем углу окна")
        from . import theme as _theme
        self.theme.setCurrentIndex(max(0, self.theme.findData(_theme.normalize(setting(db, "theme")))))
        theme_form = QFormLayout()
        theme_form.addRow("Оформление:", self.theme)
        v3.addLayout(theme_form)
        self.toolbar_labels = QCheckBox("Показывать подписи рядом со значками кнопок на панели действий "
                                        "(иначе - только значки)")
        self.toolbar_labels.setChecked((db.get_setting("toolbar_labels", "1") or "1") != "0")
        self.toolbar_labels.setToolTip("Снимите флажок, чтобы кнопки на панели показывались одними значками; "
                                       "смысл кнопки остаётся во всплывающей подсказке. Применяется при следующем "
                                       "запуске программы.")
        v3.addWidget(self.toolbar_labels)
        from . import browser
        bh = QHBoxLayout()
        self.browser = QComboBox()
        for k, t in browser.CHOICES.items():
            self.browser.addItem(t, k)
        self.browser.setCurrentIndex(max(0, self.browser.findData(setting(db, "browser"))))
        self.browser_path = QLineEdit(db.get_setting("browser_path", ""))
        self.browser_path.setPlaceholderText("путь к браузеру (для варианта «Другой»)")
        bb = QPushButton("Обзор…"); bb.clicked.connect(self.browse_browser)
        bt = QPushButton("Проверить"); bt.clicked.connect(self.test_browser)
        browser_form = QFormLayout()
        browser_form.addRow("Открывать ссылки в:", self.browser)
        browser_form.addRow("Путь к браузеру:", self.browser_path)
        bh.addWidget(bb); bh.addWidget(bt); bh.addStretch()
        browser_form.addRow("", bh)
        v3.addLayout(browser_form)
        self.browser_info = QLabel(""); v3.addWidget(self.browser_info)
        self.browser.currentIndexChanged.connect(self._browser_info)
        self._browser_info()
        from . import cdp as _cdp
        eh = QHBoxLayout()
        self.browser_engine = QComboBox()
        for k, t in _cdp.ENGINES.items():
            self.browser_engine.addItem(t, k)
        self.browser_engine.setCurrentIndex(max(0, self.browser_engine.findData(setting(db, "browser_engine"))))
        self.browser_engine.setToolTip("Где программа работает с сайтами: проверка дел mos-gorsud.ru и КАД, личные "
                                       "кабинеты, ГАС «Правосудие», справочник судов, заполнение форм. ego lite уже "
                                       "открыт для других задач, поэтому отдельное окно Chrome (1,5-2 ГБ памяти) не "
                                       "запускается; программа работает в своём пространстве «CourtMonitor» и не "
                                       "трогает другие вкладки и задачи ego.")
        et = QPushButton("Проверить"); et.clicked.connect(self.test_engine)
        engine_form = QFormLayout()
        engine_form.addRow("Работа с сайтами:", self.browser_engine)
        engine_form.addRow("", et)
        v3.addLayout(engine_form)
        self.engine_info = QLabel(""); self.engine_info.setWordWrap(True); v3.addWidget(self.engine_info)
        self.browser_engine.currentIndexChanged.connect(self._engine_info)
        self._engine_info()
        self._pages["look"].addWidget(g3)

        # --- папка для дел ---
        g5 = QGroupBox("Материалы дел"); f5 = QFormLayout(g5)
        from .product_scope import commercial
        saved_cases_dir = effective_cases_dir = root_error = ""
        try:
            saved_cases_dir = db.get_setting("cases_dir", "")
            if commercial() and not isinstance(saved_cases_dir, str):
                raise CasesRootUnavailable()
            effective_cases_dir = str(cases_root())
        except (sqlite3.Error, OSError, UnicodeError):
            if not commercial():
                raise
            # Unknown is not a blank setting. Do not retry via folder suggestions.
            if not isinstance(saved_cases_dir, str):
                saved_cases_dir = ""
            root_error = str(CasesRootUnavailable())
        self.cases_dir = QLineEdit(saved_cases_dir or effective_cases_dir)
        self._cases_dir_initial = self.cases_dir.text().strip()
        bd = QPushButton("Обзор…"); bd.clicked.connect(self.browse_cases_dir)
        dh = QHBoxLayout(); dh.addWidget(self.cases_dir); dh.addWidget(bd)
        f5.addRow("Папка для дел:", dh)
        self._cases_dir_warning = None
        if root_error:
            self._cases_dir_warning = QLabel(root_error)
            self._cases_dir_warning.setWordWrap(True)
            f5.addRow("", self._cases_dir_warning)
        f5.addRow("", help_label("Акты сохраняются в выбранную папку; OneDrive отправляет их в облако.", "Укажите папку внутри OneDrive (например, «C:\\Users\\…\\OneDrive\\Дела»): судебные акты будут "
                             "сохраняться туда и синхронизироваться с облаком. Для отдельного дела можно указать "
                             "собственную папку в его карточке («Папка дела»)."))
        from . import folders as _FD
        cr = db.get_setting("case_roots", "")
        if not cr and not root_error:  # предложение: корни, в которых уже лежат привязанные папки дел
            try:
                cr = "\n".join(r for r in _FD.roots(db) if not _FD.is_service(r))
            except CasesRootUnavailable:
                cr = ""
        self.case_roots = QPlainTextEdit(cr)
        self.case_roots.setMaximumHeight(70)
        self.case_roots.setPlaceholderText("C:\\Users\\…\\OneDrive\\001 ДЕЛА — по одной папке в строке")
        br = QPushButton("Добавить…"); br.clicked.connect(self.browse_case_root)
        rh = QHBoxLayout(); rh.addWidget(self.case_roots, 1); rh.addWidget(br, 0, Qt.AlignTop)
        f5.addRow("Корни папок дел:", rh)
        f5.addRow("", help_label("Корни используются для поиска и привязки папок дел.", "Папки, в которых лежат папки дел (материалы). В них программа ищет папки для дел без папки и "
                             "перенесённые папки, а Claude может привязывать папки к делам (окно программы — без ограничений)."))
        self.acts_inbox = QCheckBox("Сохранять скачанные судебные акты во «_ВХОДЯЩИЕ» привязанной папки дела")
        self.acts_inbox.setChecked((db.get_setting("acts_to_inbox", "1") or "1") == "1")
        f5.addRow("", self.acts_inbox)
        self.inbox_auto = QCheckBox("Разбирать «_ВХОДЯЩИЕ» по разделам автоматически (после проверки дел)")
        self.inbox_auto.setChecked((db.get_setting("inbox_autosort", "1") or "1") == "1")
        f5.addRow("", self.inbox_auto)
        self.inbox_threshold = QComboBox()
        for t, k in (("уверенно и вероятно распознанные (рекомендуется)", "medium"), ("только уверенно распознанные", "high"),
                     ("все с предложением раздела", "low")):
            self.inbox_threshold.addItem(t, k)
        self.inbox_threshold.setCurrentIndex(max(0, self.inbox_threshold.findData(db.get_setting("inbox_threshold", "medium")
                                                                                     or "medium")))
        f5.addRow("Переносить из «Входящих»:", self.inbox_threshold)
        self.file_index = QCheckBox("Индекс поиска по материалам дел (в рабочей папке программы, не в OneDrive)")
        self.file_index.setChecked((db.get_setting("file_index", "1") or "1") == "1")
        f5.addRow("", self.file_index)
        lay.addWidget(g5)

        # --- ГАС «Правосудие» ---
        g9 = QGroupBox("ГАС «Правосудие»"); f9 = QFormLayout(g9)
        self.gas_on = QCheckBox("Читать обращения ГАС «Правосудие» и личный кабинет mos-gorsud.ru")
        self.gas_on.setChecked(db.get_setting("gas_enabled", "1") == "1")
        f9.addRow("", self.gas_on)
        self.portals_mode = QComboBox()
        self.portals_mode.addItem("Один раз в день: вход при запуске программы (рекомендуется)", "daily")
        self.portals_mode.addItem("Каждые N минут, пока открыто окно браузера и выполнен вход", "interval")
        self.portals_mode.setCurrentIndex(max(0, self.portals_mode.findData(db.get_setting("portals_mode", "daily") or "daily")))
        f9.addRow("Обновление:", self.portals_mode)
        self.portals_time = QLineEdit(db.get_setting("portals_time", "09:00") or "09:00"); self.portals_time.setMaximumWidth(70)
        f9.addRow("Если программа работает с вечера — обновлять в:", self.portals_time)
        self.gas_interval = QLineEdit(db.get_setting("gas_interval", "30")); self.gas_interval.setMaximumWidth(60)
        f9.addRow("Интервал, минут (второй режим):", self.gas_interval)
        from . import gas as _gas
        self.gas_method = QComboBox()
        for k, v in _gas.LOGIN_METHODS.items():
            self.gas_method.addItem(v, k)
        self.gas_method.setCurrentIndex(max(0, self.gas_method.findData(db.get_setting("gas_login_method", "password"))))
        f9.addRow("Способ входа:", self.gas_method)
        self.esia_login = QLineEdit(db.get_setting("esia_login", ""))
        self.esia_login.setPlaceholderText("телефон, эл. почта или СНИЛС")
        f9.addRow("Логин Госуслуг:", self.esia_login)
        self.esia_password = QLineEdit(db.get_setting("esia_password", ""))
        self.esia_password.setEchoMode(QLineEdit.Password)
        show = QCheckBox("показать")
        show.toggled.connect(lambda on: self.esia_password.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        pwh = QHBoxLayout(); pwh.addWidget(self.esia_password); pwh.addWidget(show)
        f9.addRow("Пароль Госуслуг:", pwh)
        self.esia_totp = QLineEdit(db.get_setting("esia_totp", ""))
        self.esia_totp.setEchoMode(QLineEdit.Password)
        self.esia_totp.setPlaceholderText("необязательно: пусто — одноразовый код вводите сами")
        f9.addRow("Ключ аутентификатора:", self.esia_totp)
        self.mos_role = QComboBox(); self.mos_role.setEditable(True)
        self.mos_role.addItems(["Частное лицо", "Индивидуальный предприниматель", "Юридическое лицо"])
        self.mos_role.setCurrentText(db.get_setting("mos_role", "Частное лицо") or "Частное лицо")
        f9.addRow("Роль на mos-gorsud.ru:", self.mos_role)
        self.gas_auto = QCheckBox("Входить заново автоматически, когда сеанс ГАС «Правосудие» (или личного кабинета "
                                  "mos-gorsud.ru) завершится")
        self.gas_auto.setChecked(db.get_setting("gas_autologin", "1") == "1")
        f9.addRow("", self.gas_auto)
        self.diploma = QLineEdit(db.get_setting("rep_diploma", ""))
        self.diploma.setPlaceholderText("скан диплома о высшем юридическом образовании (PDF)")
        dpb = QPushButton("Обзор…"); dpb.clicked.connect(self.browse_diploma)
        dph = QHBoxLayout(); dph.addWidget(self.diploma); dph.addWidget(dpb)
        f9.addRow("Диплом:", dph)
        f9.addRow("", help_label("Вход в отдельном Chrome; одноразовый код вводите сами.", "Диплом прикладывается к апелляционным и кассационным жалобам и к документам по делам, "
                             "рассматриваемым по КАС РФ (подача процессуальных документов будет добавлена позднее). "
                             "Вход выполняется в отдельном окне Chrome с постоянным профилем программы (основной профиль Chrome "
                             "для управления программой недоступен с версии Chrome 136). При входе по паролю программа "
                             "сама вводит логин и пароль; одноразовый код вводите вы. Если указать секретный ключ "
                             "приложения-аутентификатора (строка из букв и цифр, которую Госуслуги показывают при "
                             "подключении аутентификатора рядом с QR-кодом), код программа введёт сама. "
                             "Логин хранится в локальной базе; пароль и ключ аутентификатора защищены средствами Windows DPAPI."))
        self._pages["portals"].addWidget(g9)

        # --- телефонный справочник судов ---
        g10 = QGroupBox("Телефонный справочник судов"); f10 = QFormLayout(g10)
        self.pb_on = QCheckBox("Обновлять справочник автоматически, пока открыто окно браузера программы")
        self.pb_on.setChecked(db.get_setting("phonebook_enabled", "1") == "1")
        f10.addRow("", self.pb_on)
        self.pb_days = QLineEdit(db.get_setting("phonebook_days", "7")); self.pb_days.setMaximumWidth(60)
        f10.addRow("Обновлять раз в (дней):", self.pb_days)
        self.pb_moscow = QCheckBox("Все суды г. Москвы (mos-gorsud.ru), а не только суды, в которых есть дела")
        self.pb_moscow.setChecked(db.get_setting("phonebook_moscow", "1") == "1")
        f10.addRow("", self.pb_moscow)
        lay.addWidget(g10)

        # --- совместная работа ---
        from . import sync as SY
        g11 = QGroupBox("Совместная работа на нескольких компьютерах"); f11 = QFormLayout(g11)
        self.sync_dir = QLineEdit(db.get_setting("sync_dir", ""))
        self.sync_dir.setPlaceholderText("общая папка OneDrive, доступная всем компьютерам")
        bdir = QPushButton("Обзор…"); bdir.clicked.connect(self._sync_browse)
        hd = QHBoxLayout(); hd.addWidget(self.sync_dir, 1); hd.addWidget(bdir)
        f11.addRow("Общая папка:", hd)
        self.sync_name = QLineEdit(SY.node_name(db)); f11.addRow("Имя компьютера:", self.sync_name)
        self.sync_pass = QLineEdit(); self.sync_pass.setEchoMode(QLineEdit.Password)
        self.sync_pass.setPlaceholderText("одинаковая на всех компьютерах, не короче 8 символов; в облако не передаётся")
        f11.addRow("Парольная фраза:", self.sync_pass)
        sb = QHBoxLayout()
        self.b_sync_on = QPushButton("Подключить этот компьютер"); self.b_sync_on.clicked.connect(self.sync_enable)
        b_sync_now = QPushButton("Синхронизировать сейчас"); b_sync_now.clicked.connect(self.sync_run)
        b_sync_off = QPushButton("Отключить"); b_sync_off.clicked.connect(self.sync_disable)
        b_phone = QPushButton("Подключить iPhone…"); b_phone.clicked.connect(self.sync_phone)
        b_ipa = QPushButton("Установить на iPhone…"); b_ipa.clicked.connect(self.install_iphone)
        b_ipa.setToolTip("Скачать свежую сборку приложения «Мониторинг дел» и установить её на iPhone по кабелю "
                         "через xtool (без Mac и Sideloadly). Повторять раз в 7 дней.")
        sb.addWidget(self.b_sync_on); sb.addWidget(b_sync_now); sb.addWidget(b_sync_off); sb.addWidget(b_phone)
        sb.addWidget(b_ipa); sb.addStretch()
        f11.addRow("", sb)
        self.mobile_gist = QCheckBox("Приложение для iPhone: запасной канал через интернет (секретный gist GitHub, данные "
                                     "зашифрованы) — когда OneDrive на телефоне недоступен")
        self.mobile_gist.setChecked(db.get_setting("mobile_gist_enabled", "0") == "1")
        f11.addRow("", self.mobile_gist)
        self.mobile_token = QLineEdit(db.get_setting("mobile_token", "")); self.mobile_token.setEchoMode(QLineEdit.Password)
        self.mobile_token.setPlaceholderText("отдельный токен iPhone: «gist» или Account permissions → Gists")
        f11.addRow("Токен для iPhone:", self.mobile_token)
        self.wifi_on = QCheckBox("Прямое подключение iPhone по Wi-Fi: локальный HTTPS, одноразовый QR и Bonjour; "
                                 "интернет для обмена с этим телефоном не нужен")
        self.wifi_on.setChecked(db.get_setting("wifi_enabled", "0") == "1")
        f11.addRow("", self.wifi_on)
        self.b_wifi_pairs = QPushButton("Сопряжённые телефоны…"); self.b_wifi_pairs.clicked.connect(self.wifi_pairs)
        wb = QHBoxLayout(); wb.addWidget(self.b_wifi_pairs); wb.addStretch()
        f11.addRow("Wi-Fi:", wb)
        self.tg_sync_on = QCheckBox("Telegram-резерв: в auto использовать после двух временных сбоев relay; "
                                    "без relay включить прямой обмен зашифрованными документами")
        self.tg_sync_on.setChecked(db.get_setting("tg_sync_enabled", "0") == "1")
        f11.addRow("", self.tg_sync_on)
        self.tg_sync_chat = QLineEdit(db.get_setting("tg_sync_chat_id", ""))
        self.tg_sync_chat.setPlaceholderText("числовой ID приватного чата владельца, например 123456789")
        f11.addRow("Telegram chat ID:", self.tg_sync_chat)
        tg_hint = QLabel("Используются токен, прокси и Bot API из раздела «Telegram-бот». Документы принимает тот же бот; "
                         "чужие чаты игнорируются. Мобильный TDLib-адаптер и приёмка на устройствах ещё не завершены.")
        tg_hint.setWordWrap(True)
        f11.addRow("", tg_hint)
        self.sync_info = QLabel(""); self.sync_info.setWordWrap(True); self.sync_info.setTextFormat(Qt.RichText)
        f11.addRow("Состояние:", self.sync_info)
        hint = QLabel("Дела, события, сроки, группы, планы к заседаниям, обращения и общие настройки передаются через "
                      "общую папку в зашифрованном виде; пароли, токены входа и пути на компьютере остаются личными. "
                      "«Папка для дел» на каждом компьютере должна указывать на одну и ту же общую папку OneDrive "
                      "с материалами дел. Все компьютеры равноправны: Telegram-ботом автоматически управляет один из "
                      "включённых компьютеров, плановую проверку и утреннюю сводку выполняет один из них.")
        hint.setWordWrap(True)
        f11.addRow("", hint)
        self._pages["sync"].addWidget(g11)
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            g11.hide()
            self._pages["sync"].addWidget(QLabel("Совместная работа нескольких ПК отключена. Личный календарь на телефоне настраивается отдельно."))
            from .ui_personal_phone import PersonalPhonePanel
            self._pages["sync"].addWidget(PersonalPhonePanel(db,self.svc,self))

            self.tg_sync_on.setChecked(False)
            self.wifi_on.setChecked(False)
        self.svc.synced.connect(lambda _r: self._sync_state())
        self._sync_state()

        # --- веб-версия для телефона ---
        from . import web as WEB
        wc = WEB.cfg(db)
        gw = QGroupBox("Веб-версия для телефона (iPhone) — доступ к программе из любого места"); fw = QFormLayout(gw)
        self.web_on = QCheckBox("Включить веб-версию программы на этом компьютере")
        self.web_on.setChecked(wc["enabled"])
        fw.addRow("", self.web_on)
        self.web_pw = QLineEdit(wc["password"]); self.web_pw.setEchoMode(QLineEdit.Password)
        self.web_pw.setPlaceholderText("пароль для входа с телефона (не короче 8 знаков)")
        pwl = QHBoxLayout(); pwl.addWidget(self.web_pw, 1)
        b_show = QPushButton("Показать"); b_show.setCheckable(True)
        b_show.toggled.connect(lambda on: self.web_pw.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        pwl.addWidget(b_show)
        fw.addRow("Пароль:", pwl)
        self.web_tunnel = QCheckBox("Доступ из интернета (туннель Cloudflare: бесплатно, без настройки роутера)")
        self.web_tunnel.setChecked(wc["tunnel"])
        fw.addRow("", self.web_tunnel)
        self.web_lan = QCheckBox("Также доступ из домашней сети по адресу компьютера")
        self.web_lan.setChecked(wc["lan"])
        fw.addRow("", self.web_lan)
        self.web_port = QLineEdit(str(wc["port"])); self.web_port.setMaximumWidth(90)
        fw.addRow("Порт:", self.web_port)
        self.web_url = QLineEdit(db.get_setting("web_stable_url", "") or (db.get_setting("web_url", "") if wc["enabled"] else ""))
        self.web_url.setReadOnly(True)
        self.web_url.setPlaceholderText("адрес появится после запуска")
        fw.addRow("Адрес для телефона:", self.web_url)
        # постоянный адрес (Cloudflare Workers): не меняется при перезапуске туннеля и перезагрузке компьютера
        self.cf_token = QLineEdit(db.get_setting("cf_token", "")); self.cf_token.setEchoMode(QLineEdit.Password)
        self.cf_token.setPlaceholderText("токен API Cloudflare (шаблон «Edit Cloudflare Workers»)")
        cfl = QHBoxLayout(); cfl.addWidget(self.cf_token, 1)
        b_cf = QPushButton("Создать постоянный адрес"); b_cf.clicked.connect(self.web_stable_setup)
        cfl.addWidget(b_cf)
        fw.addRow("Постоянный адрес:", cfl)
        cfh = QLabel("Чтобы адрес для телефона никогда не менялся (значок на экране «Домой» работает всегда): "
                     "1) зарегистрируйтесь бесплатно на dash.cloudflare.com; 2) откройте значок профиля → «My Profile» → "
                     "«API Tokens» → «Create Token»; 3) выберите шаблон «Edit Cloudflare Workers» → «Use template»; "
                     "4) в «Account Resources» выберите свою учётную запись, в «Zone Resources» — «All zones»; "
                     "5) «Continue to summary» → «Create Token», скопируйте токен сюда и нажмите «Создать постоянный "
                     "адрес». Программа сама создаст адрес вида https://cm-….workers.dev и будет направлять его на "
                     "компьютер. Это бесплатно.")
        cfh.setWordWrap(True)
        fw.addRow("", cfh)
        self.web_pages_token = QLineEdit(db.get_setting("web_pages_token", "")); self.web_pages_token.setEchoMode(QLineEdit.Password)
        self.web_pages_token.setPlaceholderText("отдельный токен GitHub Pages (не токен обновлений или Gist)")
        fw.addRow("Токен GitHub Pages:", self.web_pages_token)
        self.web_state = QLabel("")
        fw.addRow("", self.web_state)
        wb = QHBoxLayout()
        b_wa = QPushButton("Применить"); b_wa.clicked.connect(self.web_apply)
        b_wc = QPushButton("Скопировать адрес"); b_wc.clicked.connect(self.web_copy)
        b_wo = QPushButton("Открыть в браузере"); b_wo.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.web_url.text() or self.svc.web.status().get("local") or "")))
        wb.addWidget(b_wa); wb.addWidget(b_wc); wb.addWidget(b_wo); wb.addStretch()
        fw.addRow("", wb)
        whint = QLabel("В веб-версии доступно всё, кроме настроек: дела и карточки дел, журнал, сроки, суммы, "
                       "исполнительные листы, план к заседаниям, файлы дел, ГАС «Правосудие», Мосгорсуд, телефоны судов, "
                       "калькулятор, проверка и добавление дел. Работает, пока программа запущена на этом компьютере. "
                       "Адрес присылает Telegram-бот (команда /web). Без постоянного адреса адрес временный и может "
                       "меняться. На iPhone: открыть адрес в Safari → «Поделиться» → «На экран „Домой“». "
                       "Включайте веб-версию на одном компьютере.")
        whint.setWordWrap(True)
        fw.addRow("", whint)
        self._pages["sync"].addWidget(gw)
        if LIC.COMMERCIAL_BUILD:
            gw.hide()
        from .ui_perf import VisibleTimer
        # состояние веб-версии - раз в 3 с, только пока раздел «Синхронизация» открыт (W5-C, блок 24)
        self._web_timer = VisibleTimer(gw, 3000, self._web_status)
        self._web_status()

        # --- календарь по ссылке (без Apple ID) ---
        from . import calendar_sync as CAL
        g9 = QGroupBox("Календарь по ссылке"); g9.setToolTip("Календарь по ссылке — iPhone, Android, Outlook (без Apple ID)"); f9 = QFormLayout(g9)
        self.feed_on = QCheckBox("Публиковать заседания и сроки по ссылке-подписке (обновляется после каждой проверки)")
        self.feed_on.setChecked(CAL.feed_enabled(db))
        f9.addRow("", self.feed_on)
        self.feed_token = QLineEdit(db.get_setting("cal_feed_token", "")); self.feed_token.setEchoMode(QLineEdit.Password)
        self.feed_token.setPlaceholderText("отдельный токен календаря: «gist» или Account permissions → Gists")
        f9.addRow("Токен GitHub:", self.feed_token)
        self.feed_full = QCheckBox("Добавить одного ответчика с сайта суда (виден любому, у кого есть ссылка)")
        self.feed_full.setChecked(db.get_setting(CAL.public_party_setting(), "0") == "1")
        self.feed_full.setToolTip("Полные списки участников, доверитель и личные сроки в календарь по ссылке не попадают. "
                                  "При нескольких ответчиках или непроверенной карточке имя пропускается.")
        if not LIC.COMMERCIAL_BUILD and db.get_setting("cal_feed_full", "0") == "1" and not self.feed_full.isChecked():
            self.feed_full.setToolTip(self.feed_full.toolTip() + " Старое общее разрешение не перенесено; "
                                      "при желании включите эту настройку заново на этом компьютере.")
        f9.addRow("", self.feed_full)
        self.feed_link = QLineEdit(CAL.feed_url(db)); self.feed_link.setReadOnly(True)
        self.feed_link.setPlaceholderText("ссылка появится после первой публикации")
        f9.addRow("Ссылка:", self.feed_link)
        fb = QHBoxLayout()
        b_fp = QPushButton("Опубликовать сейчас"); b_fp.clicked.connect(self.feed_publish)
        b_fc = QPushButton("Скопировать ссылку"); b_fc.clicked.connect(self.feed_copy)
        b_fr = QPushButton("Новая ссылка (отозвать прежнюю)"); b_fr.clicked.connect(self.feed_rotate)
        fb.addWidget(b_fp); fb.addWidget(b_fc); fb.addWidget(b_fr); fb.addStretch()
        f9.addRow("", fb)
        hint = QLabel("Файл календаря хранится в секретном gist на GitHub: он не виден в поиске, открыть его можно только "
                      "по ссылке. Одну ссылку могут добавить вы и коллеги; ссылку также присылает Telegram-бот по команде "
                      "/ics. Если ссылка попала к посторонним — нажмите «Новая ссылка».\n" + CAL.IPHONE_HOWTO)
        hint.setWordWrap(True)
        if LIC.COMMERCIAL_BUILD:
            hint.setText("Любой, у кого есть ссылка GitHub Gist, может читать календарь. "
                         "По умолчанию — только заседания, без доверителей, заметок, сроков и сторон.")
            hint.setToolTip("При утечке отзовите прежнюю ссылку.\n" + CAL.IPHONE_HOWTO)
            hint.setAccessibleDescription(hint.toolTip())
            self.feed_on.setText("Публиковать заседания по незакрытой ссылке-подписке")
        f9.addRow("", hint)
        self._pages["sync"].addWidget(g9)

        # --- календарь iPhone ---
        g8 = QGroupBox("Календарь iPhone (iCloud)"); f8 = QFormLayout(g8)
        self.cal_on = QCheckBox("Заносить заседания и процессуальные сроки в календарь iPhone (после каждой проверки)")
        self.cal_on.setChecked(db.get_setting("caldav_enabled", "0") == "1")
        f8.addRow("", self.cal_on)
        self.cal_user = QLineEdit(db.get_setting("caldav_user", "")); self.cal_user.setPlaceholderText("Apple ID (адрес электронной почты)")
        self.cal_pass = QLineEdit(db.get_setting("caldav_password", "")); self.cal_pass.setEchoMode(QLineEdit.Password)
        self.cal_pass.setPlaceholderText("пароль приложения вида xxxx-xxxx-xxxx-xxxx")
        self.cal_name = QLineEdit(db.get_setting("caldav_calendar", "") or "Судебные дела")
        f8.addRow("Apple ID:", self.cal_user); f8.addRow("Пароль приложения:", self.cal_pass); f8.addRow("Календарь:", self.cal_name)
        f8.addRow("", help_label("Нужен пароль приложения, не пароль Apple ID. События передаются в iCloud.", "Пароль приложения создаётся на appleid.apple.com → «Вход и безопасность» → «Пароли приложений» "
                             "(обычный пароль Apple ID календарь не принимает). Программа ведёт отдельный календарь с указанным "
                             "названием: заседания — с напоминаниями за сутки и за 2 часа, сроки — событиями на весь день "
                             "с напоминаниями за 3 дня и накануне."))
        cb = QHBoxLayout()
        b_cs = QPushButton("Синхронизировать сейчас"); b_cs.clicked.connect(self.cal_sync)
        b_cf = QPushButton("Сохранить файл .ics…"); b_cf.clicked.connect(self.cal_file)
        cb.addWidget(b_cs); cb.addWidget(b_cf); cb.addStretch()
        f8.addRow("", cb)
        self.cal_info = QLabel(("Последняя синхронизация: " + db.get_setting("caldav_last", "")) if db.get_setting("caldav_last", "") else "")
        f8.addRow("", self.cal_info)
        self._pages["sync"].addWidget(g8)

        # --- нагрузка на компьютер ---
        from . import resources as R
        gl = QGroupBox("Нагрузка на компьютер"); fl_ = QFormLayout(gl)
        self.eco = QCheckBox("Экономный режим (рекомендуется)")
        self.eco.setChecked(R.economy(db))
        self.eco.setToolTip("Синхронизация с другими компьютерами — раз в 2 минуты; календарь по ссылке — раз в 15 минут; "
                            "проверка дел — не более 3 сайтов одновременно; окно браузера, открытое программой для "
                            "ежедневного чтения ГАС и личного кабинета mos-gorsud.ru, закрывается после чтения")
        self.eco.toggled.connect(lambda on: self.db.set_setting("economy_mode", "1" if on else "0"))
        fl_.addRow("", self.eco)
        eco_note = help_label("Экономный режим снижает нагрузку и ограничивает параллельные проверки.", "Синхронизация с другими компьютерами — раз в 2 минуты (вместо 30 секунд), календарь по ссылке — "
                          "раз в 15 минут, проверка дел — не более 3 сайтов судов одновременно, окно браузера программы "
                          "после ежедневного чтения ГАС и личного кабинета закрывается. Снимок для телефона и календарь "
                          "пересобираются, только если данные изменились (всегда).")
        eco_note.setWordWrap(True); eco_note.setObjectName("dialogDescription"); fl_.addRow("", eco_note)
        self.load_label = QLabel("Нажмите «Замерить», чтобы увидеть, сколько памяти и процессора занимает программа.")
        self.load_label.setWordWrap(True); self.load_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b_load = QPushButton("Замерить"); b_load.clicked.connect(self.measure_load)
        b_log = QPushButton("Журнал нагрузки")
        b_log.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(R.log_path()))))
        lh = QHBoxLayout(); lh.addWidget(b_load); lh.addWidget(b_log); lh.addStretch()
        fl_.addRow("", lh)
        fl_.addRow("Сейчас:", self.load_label)
        # раздел «Производительность»: нагрузка (замер, пока раздел открыт; «Освободить память»), фоновые задачи,
        # рабочая папка в OneDrive, откат «загружать весь код при запуске» (W5-C, Ф3)
        from .ui_perf import PerfPanel
        self.perf = PerfPanel(self, self._pages["perf"], gl, fl_)

        # --- рабочая папка программы ---
        from .paths import app_dir
        gh = QGroupBox("Рабочая папка программы"); fh = QFormLayout(gh)
        self.home_label = QLabel(str(app_dir())); self.home_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b_move = QPushButton("Перенести…"); b_move.clicked.connect(self.move_home)
        from .product_scope import commercial
        if commercial():
            b_move.setEnabled(False)
            b_move.setToolTip("Перенос коммерческой рабочей папки пока недоступен. Данные не изменяются.")
        b_home = QPushButton("Открыть")
        b_home.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_dir()))))
        hh = QHBoxLayout(); hh.addWidget(self.home_label, 1); hh.addWidget(b_move); hh.addWidget(b_home)
        fh.addRow("Папка:", hh)
        note = help_label("Рабочая папка содержит локальные данные. OneDrive синхронизирует их в облако.", "База дел, журналы, резервные копии, сохранённые акты. Папка внутри OneDrive выгружается в облако "
                      "при каждом изменении базы — её лучше держать вне OneDrive (например, на диске D). Совместная "
                      "работа компьютеров идёт через отдельную общую папку и от этого не зависит.")
        note.setWordWrap(True); note.setObjectName("dialogDescription"); fh.addRow("", note)
        from .ui_perf import onedrive_notice, warn_label
        od = onedrive_notice()
        self.home_warning = warn_label(od) if od else None
        if od:
            fh.addRow("", self.home_warning)
        lay.addWidget(gh)

        # --- резервные копии ---
        from . import backup
        g7 = QGroupBox("Резервные копии базы"); f7 = QFormLayout(g7)
        from .product_scope import commercial
        if commercial():
            try:
                backup_display = backup.read_backup_setting(db.path)
                if not backup_display.strip():
                    backup_display = str(backup.backup_dir(db))
            except backup.BackupDestinationUnavailable:
                backup_display = ""
        else:
            backup_display = db.get_setting("backup_dir", "") or str(backup.backup_dir(db))
        self.backup_dir = QLineEdit(backup_display)
        self._initial_backup_display = backup_display
        bdb = QPushButton("Обзор…"); bdb.clicked.connect(self.browse_backup_dir)
        bdh = QHBoxLayout(); bdh.addWidget(self.backup_dir); bdh.addWidget(bdb)
        f7.addRow("Папка для копий:", bdh)
        f7.addRow("", help_label("Автоматическая ежедневная копия. Папка OneDrive передаёт копии в облако.", f"Копия делается автоматически раз в сутки (при запуске программы и далее ежедневно); "
                             f"хранятся {backup.KEEP} последних копий. Для защиты от поломки диска укажите папку "
                             "в OneDrive — копии будут уходить в облако."))
        kb = QHBoxLayout()
        b_now = QPushButton("Сделать копию сейчас"); b_now.clicked.connect(lambda: (self.svc.backup_now(), self._backup_info()))
        b_res = QPushButton("Восстановить из копии…"); b_res.clicked.connect(self.restore_backup)
        b_open = QPushButton("Открыть папку копий")
        b_open.clicked.connect(self._open_backup_folder)
        kb.addWidget(b_now); kb.addWidget(b_res); kb.addWidget(b_open); kb.addStretch()
        f7.addRow("", kb)
        self.backup_label = QLabel(""); f7.addRow("Последние копии:", self.backup_label)
        self._backup_info()
        lay.addWidget(g7)

        # --- ИИ ---
        from . import ai
        g6 = QGroupBox("ИИ-помощник"); f6 = QFormLayout(g6)
        self.ai_provider = QComboBox()
        for k, p in ai.PROVIDERS.items():
            self.ai_provider.addItem(p["title"], k)
        self.ai_provider.setCurrentIndex(max(0, self.ai_provider.findData(db.get_setting("ai_provider", "anthropic"))))
        self.ai_base, self.ai_key, self.ai_model = QLineEdit(), QLineEdit(), QLineEdit()
        self.ai_key.setEchoMode(QLineEdit.Password)
        self.ai_proxy = QLineEdit(db.get_setting("ai_proxy", "")); self.ai_proxy.setPlaceholderText("необязательно")
        self.ai_context = QLineEdit(db.get_setting("ai_context", "")); self.ai_context.setPlaceholderText("по умолчанию — по выбранному сервису")
        self.ai_provider.currentIndexChanged.connect(self._ai_load)
        f6.addRow("Сервис:", self.ai_provider); f6.addRow("Адрес:", self.ai_base); f6.addRow("Ключ доступа:", self.ai_key)
        f6.addRow("Модель:", self.ai_model); f6.addRow("Прокси:", self.ai_proxy)
        f6.addRow("Объём материалов, знаков:", self.ai_context)
        at = QPushButton("Проверить подключение к модели"); at.clicked.connect(self.ai_test)
        self.ai_web_btn = QPushButton("Открыть DeepSeek в окне браузера и войти"); self.ai_web_btn.clicked.connect(self.ai_web_open)
        ah = QHBoxLayout(); ah.addWidget(at); ah.addWidget(self.ai_web_btn); ah.addStretch()
        f6.addRow("", ah)
        self.ai_web_note = help_label("DeepSeek через браузер передаёт материалы дела, включая персональные данные, за пределы РФ (ст. 12 152-ФЗ).", "DeepSeek через браузер: программа пишет запросы в чат chat.deepseek.com во вкладке своего "
                                  "окна браузера и читает ответы — ключ API не нужен. Один раз войдите в DeepSeek в этом окне "
                                  "(вход сохраняется). Работает медленнее, чем через API; одновременно — один запрос; "
                                  "объём материалов в одном сообщении ограничен (около 90 000 знаков). Материалы дела, "
                                  "включая персональные данные, передаются сервису DeepSeek (серверы за пределами РФ — "
                                  "учитывайте правила трансграничной передачи персональных данных, ст. 12 Федерального "
                                  "закона № 152-ФЗ).")
        self.ai_web_note.setWordWrap(True)
        f6.addRow("", self.ai_web_note)
        f6.addRow("", QLabel("При облачном сервисе материалы дела (включая персональные данные) передаются этому сервису; "
                             "при локальной модели (Ollama, LM Studio) — остаются на компьютере."))
        f6.addRow("", help_label("Ключ API Claude создаётся отдельно; API оплачивается отдельно.", "Claude: ключ API создаётся на console.anthropic.com (API Keys); оплата API — отдельно от "
                             "подписки Claude Pro/Max, по объёму запросов. Модели: claude-sonnet-5 (по умолчанию), "
                             "claude-opus-5-5 (сложный анализ), claude-haiku-4-5-20251001 (быстро и дёшево). Из России "
                             "сервис может быть недоступен без прокси — укажите его в поле «Прокси»."))
        self.rep_name = QLineEdit(db.get_setting("rep_name", "")); self.rep_address = QLineEdit(db.get_setting("rep_address", ""))
        self.rep_phone = QLineEdit(db.get_setting("rep_phone", "")); self.rep_email = QLineEdit(db.get_setting("rep_email", ""))
        f6.addRow("Представитель (ФИО):", self.rep_name); f6.addRow("Адрес для извещений:", self.rep_address)
        f6.addRow("Телефон:", self.rep_phone); f6.addRow("Электронная почта:", self.rep_email)
        self._pages["portals"].addWidget(g6)
        self._ai_load()

        # --- Claude Desktop ---
        g11 = QGroupBox("Claude Desktop (настольное приложение Claude)"); f11 = QFormLayout(g11)
        from .product_scope import commercial
        if commercial():
            from . import mcp_policy as MP
            scope,consultant=MP.current(db)
            info=QLabel("MCP передаёт выбранные сведения внешнему ИИ-клиенту. По умолчанию доступ выключен; "
                        "изменение дел, заполнение форм, управление программой и произвольные вызовы API запрещены. "
                        "Разрешение привязано к текущему входу в личный кабинет.")
            info.setWordWrap(True);f11.addRow("",info)
            self.mcp_scope=QComboBox()
            for title,key in (("Запрещено","off"),("Реестр и сведения о делах","metadata"),
                              ("Реестр и материалы документов","documents")):
                self.mcp_scope.addItem(title,key)
            self.mcp_scope.setCurrentIndex(self.mcp_scope.findData(scope))
            self.mcp_consultant=QCheckBox("Разрешить поиск в КонсультантПлюс")
            self.mcp_consultant.setChecked(consultant)
            f11.addRow("Доступ к делам:",self.mcp_scope)
            f11.addRow("",self.mcp_consultant)
            mcp_save=QPushButton("Применить разрешения MCP")
            mcp_save.clicked.connect(self._apply_mcp_policy)
            f11.addRow("",mcp_save)
            ai_connections = QPushButton("ИИ-подключения…")
            ai_connections.setObjectName("aiConnectionsButton")
            ai_connections.setToolTip("Настройки локальных ИИ-клиентов. Разрешение MCP общее; "
                                      "отзыв: выберите «Запрещено» и примените разрешения.")
            ai_connections.setAccessibleDescription(ai_connections.toolTip())
            ai_connections.clicked.connect(self._open_ai_connections)
            f11.addRow("", ai_connections)
        else:
            f11.addRow("", QLabel("Программа подключается к Claude Desktop как набор инструментов (MCP): в чате Claude видит "
                                  "реестр дел, движение, сроки, судебные акты, обращения ГАС «Правосудие» и документы "
                                  "личного кабинета mos-gorsud.ru, сохраняет подготовленные документы в папку дела и заполняет "
                                  "формы обращений и подачи документов в окне браузера программы. Отправляете вы сами — "
                                  "программа кнопку «Отправить» не нажимает. Сведения о делах при этом передаются Claude."))
        self.cd_state = QLabel("")
        f11.addRow("Состояние:", self.cd_state)
        cb = QHBoxLayout()
        b_on = QPushButton("Подключить к Claude Desktop"); b_on.clicked.connect(self.claude_connect)
        b_off = QPushButton("Отключить"); b_off.clicked.connect(self.claude_disconnect)
        cb.addWidget(b_on); cb.addWidget(b_off); cb.addStretch()
        f11.addRow("", cb)
        self._pages["sync"].addWidget(g11)
        self._claude_state()

        # --- КонсультантПлюс ---
        from . import consultant as CONS
        gk = QGroupBox("КонсультантПлюс (API и флешка)"); fk = QFormLayout(gk)
        self.cons_mode = QComboBox()
        for k, t in CONS.MODES.items():
            self.cons_mode.addItem(t, k)
        self.cons_mode.setCurrentIndex(max(0, self.cons_mode.findData(CONS.mode(db))))
        fk.addRow("Источник:", self.cons_mode)
        self.kplus_dir = QLineEdit(db.get_setting("kplus_dir", ""))
        self.kplus_dir.setPlaceholderText("необязательно: папка Consultant на флешке (по умолчанию ищется на всех дисках)")
        fk.addRow("Папка на флешке:", self.kplus_dir)
        self.kplus_state = QLabel(""); self.kplus_state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fk.addRow("Флешка:", self.kplus_state)
        kb3 = QHBoxLayout()
        b_kp = QPushButton("Проверить КонсультантПлюс на флешке"); b_kp.clicked.connect(self.kplus_test)
        kb3.addWidget(b_kp); kb3.addStretch()
        fk.addRow("", kb3)
        fk.addRow("", help_label("КонсультантПлюс на флешке работает локально. Не используйте клавиатуру при открытии документа.", "КонсультантПлюс на флешке работает без интернета: программа сама вводит запрос в окно "
                             "КонсультантПлюс и копирует результаты (буфер обмена затем восстанавливается). При открытии "
                             "документа окно КонсультантПлюс на несколько секунд выходит на передний план — в это время "
                             "не пользуйтесь клавиатурой. Если КонсультантПлюс спросит, какую версию открыть, выберите "
                             "«Перейти в локальную версию»."))
        fk.addRow("", help_label("Для API нужны логин, пароль и файлы .proto; запросы уходят в КонсультантПлюс.", "Поиск в СПС КонсультантПлюс из программы (окно «Поиск в КонсультантПлюс», Ctrl+Shift+L), "
                             "из Telegram-бота (/kp) и для Claude (инструмент consultant_search). Нужны логин и пароль "
                             "API и файлы описания API (consult_ext_service.proto и common.proto) — их присылает "
                             "КонсультантПлюс. Пароль хранится в зашифрованном виде; запросы уходят только на сервер "
                             "КонсультантПлюс."))
        self.cons_login = QLineEdit(db.get_setting("cons_login", ""))
        self.cons_password = QLineEdit(db.get_setting("cons_password", ""))
        self.cons_password.setEchoMode(QLineEdit.Password)
        show_k = QCheckBox("показать")
        show_k.toggled.connect(lambda on: self.cons_password.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        kh = QHBoxLayout(); kh.addWidget(self.cons_password); kh.addWidget(show_k)
        self.cons_host = QLineEdit(db.get_setting("cons_host", ""))
        self.cons_host.setPlaceholderText(f"по умолчанию {CONS.DEFAULT_HOST}")
        fk.addRow("Логин:", self.cons_login); fk.addRow("Пароль:", kh); fk.addRow("Адрес сервера:", self.cons_host)
        self.cons_proto = QLabel(""); self.cons_proto.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fk.addRow("Файлы .proto:", self.cons_proto)
        kb2 = QHBoxLayout()
        b_pick = QPushButton("Выбрать файлы .proto…"); b_pick.clicked.connect(self.cons_pick)
        b_dir = QPushButton("Открыть папку")
        b_dir.clicked.connect(lambda: (CONS.settings(self.db).proto_dir.mkdir(parents=True, exist_ok=True),
                                       QDesktopServices.openUrl(QUrl.fromLocalFile(str(CONS.settings(self.db).proto_dir)))))
        b_test = QPushButton("Проверить подключение"); b_test.clicked.connect(self.cons_test)
        kb2.addWidget(b_pick); kb2.addWidget(b_dir); kb2.addWidget(b_test); kb2.addStretch()
        fk.addRow("", kb2)
        self._pages["portals"].addWidget(gk)
        self._cons_state()

        # --- обновления ---
        from . import updater
        g4 = QGroupBox("Обновления программы"); f4 = QFormLayout(g4)
        f4.addRow("Установлена:", QLabel(f"версия {__version__}, сборка {updater.current_build() or 'не определена'}"))
        self.auto_update = QCheckBox("Проверять новые версии автоматически (при запуске и каждый час)")
        self.auto_update.setChecked(setting(db, "auto_update") == "1")
        f4.addRow("", self.auto_update)
        self.auto_install = QCheckBox("Устанавливать обновления автоматически и сразу перезапускать программу")
        self.auto_install.setChecked(setting(db, "auto_install") == "1")
        f4.addRow("", self.auto_install)
        self.gh_token = QLineEdit(db.get_setting("gh_token", "")); self.gh_token.setEchoMode(QLineEdit.Password)
        self.gh_token.setPlaceholderText("нужен, пока репозиторий программы закрытый (токен только для чтения)")
        f4.addRow("Токен GitHub:", self.gh_token)
        ub = QPushButton("Проверить обновления"); ub.clicked.connect(self.check_updates)
        f4.addRow("", ub)
        if LIC.COMMERCIAL_BUILD:
            # The private release token never reaches a commercial customer's settings.
            self.gh_token.hide()
            if f4.labelForField(self.gh_token):
                f4.labelForField(self.gh_token).hide()
            self.gh_token.setText("")
            rb = QPushButton("Откат на предыдущую подписанную версию…")
            rb.clicked.connect(lambda: __import__("courtmon.ui_maintenance", fromlist=["rollback_now"]).rollback_now(self.window()))
            f4.addRow("", rb)
        self._pages["look"].addWidget(g4)

        self._settings_home = str(app_dir())
        self._paths_info = QLabel()
        self._paths_info.setTextFormat(Qt.RichText); self._paths_info.setWordWrap(True)
        self._update_paths_info(effective_cases_dir or root_error)
        self._pages["look"].addWidget(self._paths_info)
        if LIC.COMMERCIAL_BUILD:
            from .offline_help import user_guide_button
            help_button = user_guide_button(self.window())
            self._pages["look"].addWidget(help_button, alignment=Qt.AlignLeft)
        eb = QPushButton("Открыть папку отчётов об ошибках")
        def _open_reports():
            from . import actionlog
            actionlog.reports_dir().mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(actionlog.reports_dir())))
        eb.clicked.connect(_open_reports)
        self._pages["look"].addWidget(eb, alignment=Qt.AlignLeft)
        ob = QPushButton("Открыть рабочую папку")
        ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_dir()))))
        self._pages["look"].addWidget(ob, alignment=Qt.AlignLeft)

        # --- подвкладки «Блоки функций», «Уведомления» (по типам), «Лицензия» ---
        self._build_blocks_page()
        self._build_notify_page()
        self._build_license_page()
        if LIC.COMMERCIAL_BUILD:
            from .ui_settings_extras import AppDownloadsGroup, InformationGroup
            self._pages["look"].addWidget(AppDownloadsGroup())
            self._pages["look"].addWidget(InformationGroup(self.db))

        for pl in self._pages.values():
            pl.addStretch()
        for lbl in self.findChildren(QLabel):
            lbl.setWordWrap(True)
        from .settings_layout import compact_fields, compact_page_groups, compact_settings_page
        compact_fields(self, excluded=(self._page_widgets["license"],))
        for key, pl in self._pages.items():
            if key != "license":  # account panel keeps its own layout contract
                compact_page_groups(pl)

        # кнопка сохранения — вне подвкладок, всегда видна
        save = QPushButton("Сохранить настройки"); save.clicked.connect(self.save)
        save.setObjectName("settingsSaveButton")
        save.setAccessibleName("Сохранить настройки")
        save.setDefault(True)            # главное действие вкладки — оформлено как главная кнопка
        bottom = QHBoxLayout(); bottom.setContentsMargins(8, 4, 8, 4); bottom.addWidget(save); bottom.addStretch()
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0)
        # Full section names stay readable when the tab strip cannot fit.
        self._settings_nav_row = QWidget()
        nav_row = QHBoxLayout(self._settings_nav_row)
        nav_row.setContentsMargins(8, 4, 8, 0)
        nav_label = QLabel("Раздел настроек:")
        self._settings_nav = QComboBox()
        self._settings_nav.setObjectName("settingsSectionSelector")
        self._settings_nav.setAccessibleName("Раздел настроек")
        self._settings_nav.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._settings_nav.setMinimumContentsLength(12)
        self._settings_nav.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        nav_label.setBuddy(self._settings_nav)
        for i in range(self.subtabs.count()):
            self._settings_nav.addItem(self.subtabs.tabText(i))
        self._settings_nav.currentIndexChanged.connect(self.subtabs.setCurrentIndex)
        self.subtabs.currentChanged.connect(self._settings_nav.setCurrentIndex)
        self._settings_nav.setCurrentIndex(self.subtabs.currentIndex())
        nav_row.addWidget(nav_label)
        nav_row.addWidget(self._settings_nav, 1)
        outer.addWidget(self._settings_nav_row)
        outer.addWidget(self.subtabs, 1); outer.addLayout(bottom)
        self._update_settings_navigation()
        self.refresh_users()
        for key, page in self._page_widgets.items():
            if key != "license":
                compact_settings_page(page.widget())

    def _update_settings_navigation(self):
        bar = self.subtabs.tabBar()
        compact = self.width() < bar.sizeHint().width() + 16
        self._settings_nav_row.setVisible(compact)
        bar.setVisible(not compact)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_settings_nav_row"):
            self._update_settings_navigation()

    # ---------- подвкладки «Блоки функций», «Уведомления», «Лицензия» ----------
    def _build_blocks_page(self):
        g = QGroupBox("Блоки функций"); v = QVBoxLayout(g)
        v.addWidget(QLabel("Отключённый блок скрывает свои вкладки и кнопки в окне программы и не запускает свои "
                           "фоновые проверки. Изменения вступают в силу после сохранения и перезапуска программы."))
        self.block_checks = {}
        for name, title, note in BLK.BLOCKS:
            cb = QCheckBox(title); cb.setChecked(BLK.block_enabled(self.db, name))
            cb.setToolTip(note)
            self.block_checks[name] = cb
            v.addWidget(cb)
            # Full descriptions are available on hover and via assistive technology.
            cb.setAccessibleDescription(note)
        self._pages["blocks"].addWidget(g)

    def _build_notify_page(self):
        from .bot_views import NOTIFY_KINDS, NOTIFY_MODES, notify_pref
        g = QGroupBox("Уведомления Telegram по типам изменений"); v = QVBoxLayout(g)
        v.addWidget(help_label("Выберите типы сообщений и время отправки. Служебные сообщения по умолчанию выключены.", "Для каждого типа изменения: слать ли в Telegram и когда - сразу или только в утренней сводке. "
                           "Служебные сообщения (сбой проверки, восстановление, ошибка) по умолчанию выключены."))
        grid = QGridLayout(); grid.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(QLabel("<b>Тип изменения</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Слать</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Когда</b>"), 0, 2)
        self.notify_rows = {}
        for r, kind in enumerate(NOTIFY_KINDS, start=1):
            send, mode = notify_pref(self.db, kind)
            lbl = QLabel(kind); lbl.setWordWrap(True)
            cb = QCheckBox(); cb.setChecked(bool(send))
            combo = QComboBox()
            for mk, mt in NOTIFY_MODES:
                combo.addItem(mt, mk)
            combo.setCurrentIndex(max(0, combo.findData(mode)))
            grid.addWidget(lbl, r, 0); grid.addWidget(cb, r, 1); grid.addWidget(combo, r, 2)
            self.notify_rows[kind] = (cb, combo)
        grid.setColumnStretch(0, 1)
        holder = QWidget(); holder.setLayout(grid)
        v.addWidget(holder)
        self._pages["notify"].addWidget(g)

    def open_personal_cabinet(self):
        """Navigate to the single existing account panel; no network or new form."""
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            self.subtabs.setCurrentWidget(self._page_widgets["license"])
            self.license_panel.refresh_panel()

    def open_support(self):
        """Use the existing support page and reveal the single About group."""
        page = self._page_widgets["look"]
        self.subtabs.setCurrentWidget(page)
        page.ensureWidgetVisible(self.about_group)

    def _build_license_page(self):
        from . import license as LIC
        g = QGroupBox("Личный кабинет CourtMonitor" if LIC.COMMERCIAL_BUILD else "Лицензия"); v = QVBoxLayout(g)
        from .ui_license import LicensePanel
        self.license_panel = LicensePanel(self.db)
        v.addWidget(self.license_panel)
        self._pages["license"].addWidget(g)
        from . import __version__, author
        g2 = QGroupBox("О программе"); v2 = QVBoxLayout(g2)
        from . import theme as _th
        lab = QLabel(author.about_html(__version__, _th.color("accentText", "")))
        lab.setWordWrap(True); lab.setOpenExternalLinks(True)
        lab.setTextInteractionFlags(Qt.TextBrowserInteraction)
        v2.addWidget(lab)
        self.about_group = g2
        self._pages["look"].addWidget(g2)

    def refresh(self):
        self.refresh_users()
        self._backup_info()

    def browse_diploma(self):
        from PySide6.QtWidgets import QFileDialog
        f, _ = QFileDialog.getOpenFileName(self, "Скан диплома", "", "Документы (*.pdf *.jpg *.png *.tif);;Все файлы (*)")
        if f:
            self.diploma.setText(f)

    def _sync_browse(self):
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "Общая папка для синхронизации", self.sync_dir.text() or "")
        if d:
            self.sync_dir.setText(d)

    def _sync_state(self):
        from . import sync as SY, license as LIC
        from datetime import datetime
        if LIC.COMMERCIAL_BUILD:
            return
        try:
            st = SY.status(self.db)
        except Exception as ex:  # noqa
            self.sync_info.setText(f"ошибка: {ex}"); return
        if not st["enabled"]:
            self.sync_info.setText("не подключено"); self.b_sync_on.setText("Подключить этот компьютер"); return
        self.b_sync_on.setText("Переподключить (сменить папку или фразу)")
        rows = [f"включено · последняя синхронизация: {st['last'] or '—'} · в очереди: {st['outbox']}"
                + (f" · ожидают связанных записей: {st['pending']}" if st["pending"] else "")
                + (f" · одновременных правок: {st['conflicts']}" if st["conflicts"] else "")]
        for n in st["nodes"]:
            seen = datetime.fromtimestamp(float(n.get("ts", 0))).strftime("%d.%m %H:%M")
            mark = "🟢" if n.get("alive") else "⚪"
            rows.append(f"{mark} {n.get('name', '')}" + (" (этот компьютер)" if n.get("node") == st["node"] else "")
                        + f" — {seen}" + (" · ведёт Telegram-бота" if n.get("bot_since") and n.get("alive") else "")
                        + (f" · версия {n['version']}" if n.get("version") else ""))
        if st.get("pending_notice"):      # давние отложенные записи (sync.pending_notice): текст как есть
            from html import escape
            from . import theme
            rows.append(f"<span style='color:{theme.color('warningText', '#8A4B00')}'>⚠ "
                        f"{escape(st['pending_notice'])}</span>")
        self.sync_info.setText("<br>".join(rows))

    def _tg_sync_save(self):
        """Сохранить opt-in и переходы канала до обработки Wi-Fi."""
        from . import sync as SY, license as LIC
        from . import telegram_channel
        if LIC.COMMERCIAL_BUILD:
            return
        on = self.tg_sync_on.isChecked()
        chat_id = self.tg_sync_chat.text().strip()
        if on and not telegram_channel.CHAT_RE.fullmatch(chat_id):
            raise ValueError("Укажите положительный числовой ID приватного чата Telegram.")
        self.db.set_setting("tg_sync_chat_id", chat_id)
        self.db.set_setting("tg_sync_enabled", "1" if on else "0")
        mode = (self.db.get_setting("sync_channel", "") or "").strip().lower()
        if on and mode not in ("auto", "relay"):
            self.db.set_setting("sync_channel", "telegram")
        elif not on and mode == "telegram":
            self.db.set_setting("sync_channel", "wifi" if self.wifi_on.isChecked() else "")
            if not self.wifi_on.isChecked() and not self.sync_dir.text().strip():
                SY.disable(self.db)

    def _wifi_save(self):
        """Сохранить явный выбор Wi-Fi, не отключая существующий PC↔PC канал."""
        from . import sync as SY, license as LIC
        if LIC.COMMERCIAL_BUILD:
            return
        on = self.wifi_on.isChecked()
        self.db.set_setting("wifi_enabled", "1" if on else "0")
        mode = (self.db.get_setting("sync_channel", "") or "").strip().lower()
        if on:
            if mode in ("relay", "telegram") or (mode not in ("auto", "wifi") and self.sync_dir.text().strip()):
                self.db.set_setting("sync_channel", "auto")
            elif mode not in ("auto", "wifi"):
                self.db.set_setting("sync_channel", "wifi")
        else:
            stop = getattr(self.svc, "wifi_stop", None)
            if stop is not None:
                stop()
            if mode == "wifi":
                telegram = self.tg_sync_on.isChecked()
                self.db.set_setting("sync_channel", "telegram" if telegram else "")
                if not telegram and not self.sync_dir.text().strip():
                    SY.disable(self.db)
            elif mode == "auto" and self.tg_sync_on.isChecked() and not self.sync_dir.text().strip():
                from . import relay_channel
                try:
                    relay_ready = relay_channel.ready(self.db)
                except Exception:  # noqa — неполный auto после Wi-Fi становится ручным Telegram
                    relay_ready = False
                if not relay_ready:
                    self.db.set_setting("sync_channel", "telegram")

    def sync_enable(self):
        from . import sync as SY
        folder = self.sync_dir.text().strip()
        local_only = (self.wifi_on.isChecked() or self.tg_sync_on.isChecked()) and not folder
        if not folder and not local_only:
            QMessageBox.warning(self, "Совместная работа",
                                "Укажите общую папку (в OneDrive), включите прямой Wi-Fi или Telegram-резерв.")
            return
        if QMessageBox.question(self, "Совместная работа",
                                "Данные этого компьютера будут объединены с данными других подключённых компьютеров "
                                "(одинаковые дела объединяются по ссылке на карточку дела). Перед подключением "
                                "будет сохранена резервная копия базы. Продолжить?") != QMessageBox.Yes:
            return
        try:
            from . import backup
            from .product_scope import commercial
            if commercial():
                backup.make_backup(backup.backup_dir(self.db), note="перед подключением синхронизации",
                                   require_existing=True)
            else:
                backup.make_backup(backup.backup_dir(self.db), note="перед подключением синхронизации")
        except Exception as ex:  # noqa
            if QMessageBox.question(self, "Совместная работа", f"Не удалось сохранить резервную копию: {ex}\n"
                                    "Подключить без резервной копии?") != QMessageBox.Yes:
                return
        try:
            old_key = self.db.get_setting("sync_key", "")
            if local_only:
                r = SY.enable_local(self.db, self.sync_pass.text(), self.sync_name.text())
            else:
                r = SY.enable(self.db, folder, self.sync_pass.text(), self.sync_name.text())
            self._tg_sync_save()
            self._wifi_save()
            if self.wifi_on.isChecked():
                self.svc.wifi_apply()
            if old_key and old_key != self.db.get_setting("sync_key", ""):
                revoke_all = getattr(self.svc, "wifi_revoke_all", None)
                if revoke_all is not None:
                    revoke_all()
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Совместная работа", str(ex)); return
        self.sync_pass.clear()
        QMessageBox.information(self, "Совместная работа", f"Компьютер подключён. Передано записей: {r['exported']}, "
                                f"получено с других компьютеров: {r['applied']}.")
        self._sync_state()
        self.svc.sync_now()

    def sync_phone(self):
        """Код подключения приложения для iPhone (QR-код и текст)."""
        from . import mobile, sync as SY
        if not SY.enabled(self.db):
            QMessageBox.information(self, "Приложение для iPhone", "Сначала подключите этот компьютер к совместной работе: "
                                    "по прямому Wi-Fi или через общую папку OneDrive с одинаковой парольной фразой.")
            return
        try:
            self._tg_sync_save()
        except ValueError as ex:
            QMessageBox.warning(self, "Приложение для iPhone", str(ex))
            return
        self._wifi_save()
        if not SY.enabled(self.db):
            QMessageBox.information(self, "Приложение для iPhone", "Совместная работа отключена. Включите Wi-Fi или укажите OneDrive.")
            return
        self.db.set_setting("mobile_gist_enabled", "1" if self.mobile_gist.isChecked() else "0")
        self.db.set_setting("mobile_token", self.mobile_token.text().strip())
        self.db.set_setting("mobile_gist_error", "")
        try:
            if self.wifi_on.isChecked():
                self.svc.wifi_apply()
            mobile.publish(self.db, force=True)
            if self.mobile_gist.isChecked() and self.db.get_setting("mobile_gist_error", ""):
                raise RuntimeError("Канал через интернет не включён: " + self.db.get_setting("mobile_gist_error", ""))
            code = self.svc.wifi_pair_code() if self.wifi_on.isChecked() else mobile.pair_code(self.db)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Приложение для iPhone", str(ex)); return
        from PySide6.QtGui import QImage, QPixmap, QColor
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QLineEdit
        import qrcode
        q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M); q.add_data(code); q.make(fit=True)
        m = q.get_matrix(); n = len(m); scale = max(4, 300 // n)
        img = QImage(n * scale, n * scale, QImage.Format_RGB32); img.fill(QColor("white"))
        for y, row in enumerate(m):
            for x, v in enumerate(row):
                if v:
                    for dy in range(scale):
                        for dx in range(scale):
                            img.setPixelColor(x * scale + dx, y * scale + dy, QColor("black"))
        d = QDialog(self); d.setWindowTitle("Подключить iPhone")
        lay = QVBoxLayout(d)
        if self.wifi_on.isChecked():
            help_text = ("1. Подключите iPhone и этот компьютер к одной частной сети Wi-Fi.\n"
                         "2. В приложении «Мониторинг дел» отсканируйте QR-код или вставьте код ниже.\n"
                         "3. Код действует 5 минут и одну привязку; OneDrive и интернет для обмена не нужны.\n\n"
                         "Код содержит ключ шифрования и одноразовый секрет: не пересылайте его посторонним.")
        else:
            help_text = ("1. На iPhone в приложении «Мониторинг дел» выберите общую папку синхронизации в OneDrive "
                         f"(папка «{SY.DIR_NAME}» внутри «{self.db.get_setting('sync_dir', '')}»).\n"
                         "2. Отсканируйте этот QR-код камерой из приложения (или вставьте код ниже).\n"
                         "Если включён канал через интернет, папку на телефоне можно не выбирать.\n\n"
                         "Код — это ключ шифрования ваших данных: не пересылайте его посторонним.")
        info = QLabel(help_text)
        info.setWordWrap(True)
        pic = QLabel(); pic.setPixmap(QPixmap.fromImage(img)); pic.setAlignment(Qt.AlignCenter)
        txt = QLineEdit(code); txt.setReadOnly(True)
        lay.addWidget(info); lay.addWidget(pic); lay.addWidget(txt)
        from .ui_windows import show_window
        show_window(d, key=("pair_iphone",))

    def wifi_pairs(self):
        """Список локальных сопряжений; токены и их хеши никогда не показываются."""
        try:
            items = self.svc.wifi_pairs()
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Wi-Fi", str(ex)); return
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton
        d = QDialog(self); d.setWindowTitle("Сопряжённые телефоны по Wi-Fi")
        lay = QVBoxLayout(d)
        if not items:
            lay.addWidget(QLabel("Сопряжённых телефонов нет. Нажмите «Подключить iPhone…» и покажите новый QR."))
        for item in items:
            row = QHBoxLayout()
            node = str(item.get("node", ""))
            name = str(item.get("name") or node)
            created = str(item.get("created_at") or "")
            row.addWidget(QLabel(f"{name} · {node}" + (f" · {created}" if created else "")), 1)
            revoke = QPushButton("Отозвать")
            def do_revoke(_checked=False, node_id=node, title=name):
                if QMessageBox.question(self, "Wi-Fi", f"Отозвать доступ телефона «{title}»?\n"
                                        "Данные на телефоне и компьютере сохранятся. Для повторного доступа нужен новый QR.") \
                        != QMessageBox.Yes:
                    return
                try:
                    self.svc.wifi_revoke(node_id)
                except Exception as ex:  # noqa
                    QMessageBox.warning(self, "Wi-Fi", str(ex)); return
                d.accept()
                self.wifi_pairs()
            revoke.clicked.connect(do_revoke)
            row.addWidget(revoke)
            lay.addLayout(row)
        close = QPushButton("Закрыть"); close.clicked.connect(d.accept); lay.addWidget(close)
        from .ui_windows import show_window
        show_window(d, key=("wifi_pairs",))

    def install_iphone(self):
        """Установка приложения для iPhone через xtool: свежая сборка из выпусков ios-buildN и установщик."""
        from .ui_iphone import install_on_iphone
        token = self.gh_token.text().strip() if hasattr(self, "gh_token") else ""
        install_on_iphone(self, token or self.db.get_setting("gh_token", ""))

    def sync_run(self):
        if not self.svc.sync_now():
            QMessageBox.information(self, "Совместная работа", "Синхронизация уже выполняется.")

    def sync_disable(self):
        from . import sync as SY
        if QMessageBox.question(self, "Совместная работа", "Отключить этот компьютер от совместной работы? Данные "
                                "в программе сохранятся, но изменения перестанут передаваться.") != QMessageBox.Yes:
            return
        SY.disable(self.db)
        self.db.set_setting("wifi_enabled", "0")
        self.db.set_setting("tg_sync_enabled", "0")
        self.db.set_setting("sync_channel", "")
        self.wifi_on.setChecked(False)
        self.tg_sync_on.setChecked(False)
        stop = getattr(self.svc, "wifi_stop", None)
        if stop is not None:
            stop()
        self._sync_state()

    def _feed_save(self):
        from . import calendar_sync as CAL
        self.db.set_setting(CAL._feed_key("enabled"), "1" if self.feed_on.isChecked() else "0")
        self.db.set_setting("cal_feed_token", self.feed_token.text().strip())
        full = "1" if self.feed_full.isChecked() else "0"
        key = CAL.public_party_setting()
        if self.db.get_setting(key, "0") != full:
            self.db.set_setting(key, full); self.db.set_setting(CAL._feed_key("digest"), "")

    def feed_publish(self):
        from . import calendar_sync as CAL
        self._feed_save()
        try:
            url, _changed = CAL.publish_feed(self.db, force=True)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Календарь по ссылке", str(ex)); return
        self.feed_link.setText(url)
        QMessageBox.information(self, "Календарь по ссылке", "Календарь опубликован. Ссылка:\n\n" + url + "\n\n" + CAL.IPHONE_HOWTO)

    def _web_save(self):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            return
        self.db.set_setting("web_enabled", "1" if self.web_on.isChecked() else "0")
        self.db.set_setting("web_password", self.web_pw.text().strip())
        self.db.set_setting("web_pages_token", self.web_pages_token.text().strip())
        self.db.set_setting("web_tunnel", "1" if self.web_tunnel.isChecked() else "0")
        self.db.set_setting("web_lan", "1" if self.web_lan.isChecked() else "0")
        port = self.web_port.text().strip()
        self.db.set_setting("web_port", port if port.isdigit() and 1024 <= int(port) <= 65000 else "8912")

    def web_apply(self):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            return
        if self.web_on.isChecked() and len(self.web_pw.text().strip()) < 8:
            QMessageBox.warning(self, "Веб-версия", "Задайте пароль для входа не короче 8 знаков: по адресу веб-версии "
                                                     "страница входа открывается из интернета.")
            return
        self._web_save()
        self.web_state.setText("применяется…")
        self.svc.web_apply()
        self._web_status()

    def _web_status(self):
        try:
            st = self.svc.web.status()
        except Exception:  # noqa
            return
        if not self.web_on.isChecked() and not st.get("running"):
            self.web_state.setText("выключена"); return
        url = st.get("stable") or st.get("url") or ""
        if url and self.web_url.text() != url:
            self.web_url.setText(url)
        parts = []
        if st.get("running"):
            parts.append(f"работает на этом компьютере: {st.get('local')}")
        if st.get("error"):
            parts.append(st["error"])
        elif self.web_tunnel.isChecked() and not url and st.get("running"):
            parts.append("туннель запускается…")
        perr = self.db.get_setting("web_pages_error", "")
        if perr:
            parts.append("GitHub Pages: " + perr)
        self.web_state.setText("; ".join(parts) or "не запущена")

    def web_stable_setup(self):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            return
        from . import cfworker
        tok = self.cf_token.text().strip()
        if not tok:
            QMessageBox.information(self, "Постоянный адрес", "Вставьте токен API Cloudflare (как его получить — "
                                                               "написано под полем).")
            return
        from PySide6.QtCore import Qt as _Qt
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(_Qt.WaitCursor)
        try:
            url = cfworker.setup(self.db, tok)
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Постоянный адрес", f"Не удалось создать постоянный адрес:\n{ex}")
            return
        QApplication.restoreOverrideCursor()
        self.svc.web.retarget()
        self.web_url.setText(url)
        try:
            if self.db.get_setting("tg_token", ""):
                self.svc.web.tell_owner(self.db, "🌐 <b>Веб-версия: постоянный адрес</b>\n" + url + "\n\nНа iPhone: "
                                        "откройте ссылку в Safari → «Поделиться» → «На экран „Домой“». Адрес больше "
                                        "не меняется.")
        except Exception:  # noqa
            pass
        QMessageBox.information(self, "Постоянный адрес", "Постоянный адрес создан:\n\n" + url + "\n\nОн начнёт "
                                "открываться через 1-2 минуты. Адрес отправлен вам в Telegram. Добавьте его на экран "
                                "«Домой» iPhone: Safari → «Поделиться» → «На экран „Домой“».")

    def web_copy(self):
        from PySide6.QtGui import QGuiApplication
        if self.web_url.text():
            QGuiApplication.clipboard().setText(self.web_url.text())

    def feed_copy(self):
        from PySide6.QtGui import QGuiApplication
        if self.feed_link.text():
            QGuiApplication.clipboard().setText(self.feed_link.text())

    def feed_rotate(self):
        from . import calendar_sync as CAL
        if QMessageBox.question(self, "Новая ссылка", "Прежняя ссылка перестанет работать у всех, кто её добавил. "
                                "Создать новую?") != QMessageBox.Yes:
            return
        self._feed_save()
        try:
            self.feed_link.setText(CAL.rotate_feed(self.db))
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Календарь по ссылке", str(ex))

    def _cal_save(self):
        self._feed_save()
        self.db.set_setting("caldav_enabled", "1" if self.cal_on.isChecked() else "0")
        self.db.set_setting("caldav_user", self.cal_user.text().strip())
        self.db.set_setting("caldav_password", self.cal_pass.text().strip())
        self.db.set_setting("caldav_calendar", self.cal_name.text().strip() or "Судебные дела")

    def cal_sync(self):
        from PySide6.QtWidgets import QApplication
        self._cal_save()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = self.svc.sync_calendar(self.db, raise_errors=True)
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Календарь", str(ex)); return
        QApplication.restoreOverrideCursor()
        put, removed = res or (0, 0)
        self.cal_info.setText(f"Последняя синхронизация: {self.db.get_setting('caldav_last', '')} "
                              f"(обновлено событий {put}, удалено {removed})")

    def cal_file(self):
        from PySide6.QtWidgets import QFileDialog
        from . import calendar_sync as CAL
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить календарь", str(app_dir() / "Судебные дела.ics"), "Календарь (*.ics)")
        if path:
            with open(path, "wb") as f:
                f.write(CAL.ics_bytes(self.db, self.cal_name.text().strip() or "Судебные дела"))
            QMessageBox.information(self, "Календарь", "Файл сохранён. Его можно открыть на iPhone (например, переслав себе "
                                    "в Telegram) — события будут добавлены в календарь. Для постоянного обновления "
                                    "используйте синхронизацию с iCloud.")

    def _backup_info(self):
        from . import backup
        try:
            items = backup.list_backups(backup.backup_dir(self.db))[:3]
        except backup.BackupDestinationUnavailable as ex:
            self.backup_label.setText(str(ex))
            self.backup_label.setWordWrap(True)
            return
        self.backup_label.setText("; ".join(f"{t:%d.%m.%Y %H:%M}" for _f, t in items) or "копий ещё нет")

    def _open_backup_folder(self):
        from . import backup
        try:
            folder = backup.backup_dir(self.db)
        except backup.BackupDestinationUnavailable as ex:
            QMessageBox.warning(self, "Резервные копии", str(ex))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def measure_load(self):
        """Замер в фоне (1 секунда): память и процессор программы, окна браузера, копии для Claude Desktop;
        самые долгие фоновые операции за время работы программы (строка - в журнал нагрузки)."""
        self.perf.measure(log=True)

    def move_home(self):
        """Перенос рабочей папки: выбор новой папки → проверка → перенос при перезапуске программы."""
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        from . import datamove
        from .product_scope import commercial
        if commercial():
            QMessageBox.warning(self, "Перенос рабочей папки", "Перенос коммерческой рабочей папки пока недоступен. Данные не изменены.")
            return
        from .paths import app_dir
        src = app_dir()
        start = "D:\\" if Path("D:\\").exists() else str(src.parent)
        d = QFileDialog.getExistingDirectory(self, "Куда перенести рабочую папку программы", start)
        if not d:
            return
        dst = Path(d)
        if dst.exists() and any(dst.iterdir()):
            dst = dst / src.name                     # выбран непустой диск или папка — внутри неё «Мониторинг дел»
        err = datamove.check_target(src, dst) or datamove.busy_text(datamove.other_processes())
        if err:
            QMessageBox.warning(self, "Перенос рабочей папки", err); return
        size = sum(f.stat().st_size for f in src.rglob("*") if f.is_file()) / 2**20
        if QMessageBox.question(
                self, "Перенос рабочей папки",
                f"Перенести рабочую папку программы ({size:.0f} МБ)\n\nиз: {src}\nв: {dst}\n\n"
                "Программа перезапустится и перенесёт файлы до открытия базы; после проверки копии прежняя папка "
                "будет удалена (из OneDrive — в корзину OneDrive). Если открыт Claude Desktop — закройте его "
                "полностью (значок в трее → Quit) до переноса.") != QMessageBox.Yes:
            return
        datamove.schedule(src, dst)
        w = self.window()
        if hasattr(w, "restart_app"):
            w.restart_app()

    def browse_backup_dir(self):
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "Папка для резервных копий", self.backup_dir.text())
        if d:
            from .product_scope import commercial
            if commercial():
                from . import backup
                try:
                    backup.configured_backup_path(d)
                    backup.read_backup_setting(self.db.path)
                except backup.BackupDestinationUnavailable as ex:
                    QMessageBox.warning(self, "Резервные копии", str(ex))
                    return
            self.backup_dir.setText(d)
            self.db.set_setting("backup_dir", d)
            self._initial_backup_display = d
            self._backup_info()

    def restore_backup(self):
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog
        from . import backup
        try:
            folder = str(backup.backup_dir(self.db))
        except backup.BackupDestinationUnavailable as ex:
            QMessageBox.warning(self, "Резервные копии", str(ex))
            return
        path, _ = QFileDialog.getOpenFileName(self, "Восстановить базу из копии", folder,
                                              "Копии базы (*.db)")
        if not path:
            return
        problem = backup.check_backup(Path(path))
        if problem:
            QMessageBox.warning(self, "Восстановление", f"Эту копию использовать нельзя: {problem}."); return
        if QMessageBox.question(self, "Восстановление базы",
                                f"Восстановить базу из копии «{Path(path).name}»?\n\nВсе изменения после создания этой копии "
                                "будут утеряны (текущая база предварительно сохранится в копию «перед восстановлением»). "
                                "Документы в папках дел и отдельный календарь эта копия не восстанавливает. "
                                "Программа перезапустится.") != QMessageBox.Yes:
            return
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from . import commercial_install, layout, maintenance, selfproc
            from .paths import launcher_path
            from .ui_maintenance import begin
            source, database_path = Path(path).resolve(), self.db.path
            owner = []

            def action(token):
                maintenance.stage_restore(database_path, source, token)
                owner.append(token)

            def launch():
                try:
                    commercial_install.verify_active_history(layout.version_root())
                    selfproc.spawn([str(launcher_path()), "--restart"])
                except Exception:
                    if owner:
                        maintenance.cancel_restore_request(source, owner[0])
                    raise

            if not begin(self.window(), action,
                         lambda error: QMessageBox.warning(self, "Восстановление", error),
                         launch=launch):
                QMessageBox.information(self, "Восстановление",
                                        "Завершите фоновые операции и закройте другие окна, затем повторите. "
                                        "Заявка на восстановление не создана.")
            return
        backup.request_restore(Path(path))
        self.window().restart_app()

    def refresh_users(self):
        def role(u):
            if u["role"] == "owner":
                return "владелец"
            if u["role"] == "client":
                return f"доверитель: {u['client'] or ''}"
            return "коллега"
        rows = [(u["name"], role(u), u["muted"], ("u", u["user_id"]), u["role"] == "owner") for u in self.db.tg_users()]
        rows += [(g["title"], "группа", g["muted"], ("g", g["chat_id"]), False) for g in self.db.tg_groups()]
        self.users.setRowCount(len(rows))
        self._ics_scope_keys = []
        from . import license as LIC
        for r, (name, role, muted, key, owner) in enumerate(rows):
            scope = None
            if LIC.COMMERCIAL_BUILD:
                from . import telegram_ics_scope as S
                scope = S.grant(self.db, *key)
            self._ics_scope_keys.append((name or "", scope))
            for col, value in enumerate((name or "", role, "выключены" if muted else "включены")):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if col == 0 and scope is not None:
                    item.setToolTip(value + "\n" + ("Состав календаря: подтверждённые реквизиты дела." if scope.scope == S.DETAILS else "Состав календаря: минимум."))
                self.users.setItem(r, col, item)
            if not owner:
                b = QPushButton("Удалить")
                b.clicked.connect(lambda _=False, k=key: self.remove(k))
                self.users.setCellWidget(r, 3, b)

    def choose_ics_scope(self):
        from . import telegram_ics_scope as S
        row = self.users.currentRow()
        if not 0 <= row < len(self._ics_scope_keys):
            return QMessageBox.warning(self, "Разрешение на календарь", "Получатель не выбран или доступ изменился. Обновите список.")
        name, expected = self._ics_scope_keys[row]
        if expected is None:
            return QMessageBox.warning(self, "Разрешение на календарь", "Получатель не выбран или доступ изменился. Обновите список.")
        labels = ["Минимум: дата, время и официальный источник", "Подробно: также подтверждённый номер дела и суд"]
        choice, ok = QInputDialog.getItem(self, "Разрешение на календарь", name + "\n" + "Выберите данные разового календаря /ics для этого получателя:",
                                         labels, int(expected.scope == S.DETAILS), False)
        if not ok or choice not in labels:
            return
        scope = S.SCOPES[labels.index(choice)]
        if scope == expected.scope:
            return
        if QMessageBox.question(self, "Разрешение на календарь",
                                name + "\n" + choice + "\n\n" + "Разрешить указанному чату выбранный состав разового календаря? Все участники этого чата смогут прочитать файл. Имена, внутренние сроки, заметки и закрытые ссылки передаваться не будут.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not S.set_scope(self.db, expected, scope):
            QMessageBox.warning(self, "Разрешение на календарь", "Доступ или учётная запись изменились. Настройка не сохранена.")
        self.refresh_users()

    def remove(self, key):
        kind, ident = key
        if QMessageBox.question(self, "Удаление", "Отозвать доступ?") != QMessageBox.Yes:
            return
        (self.db.tg_remove_user if kind == "u" else self.db.tg_remove_group)(ident)
        self.refresh_users()

    def _browser_info(self):
        from . import browser
        k = self.browser.currentData()
        self.browser_path.setEnabled(k == "custom")
        if k in ("system", "custom"):
            self.browser_info.setText("")
            return
        p = browser.find(k)
        self.browser_info.setText(f"Найден: {p}" if p else
                                  f"{browser.CHOICES[k]} на компьютере не найден — ссылки будут открываться браузером Windows по умолчанию.")

    def _engine_info(self):
        from . import ego
        if self.browser_engine.currentData() != "ego":
            self.engine_info.setText("Сайты открываются в отдельном окне Chrome программы (свой профиль, свои входы).")
            return
        cli = ego.cli_path()
        self.engine_info.setText(f"ego lite найден: {cli}. Входы на сайты (Госуслуги, mos.ru) выполняются один раз "
                                 "в ego и сохраняются в его профиле." if cli else
                                 "ego lite не найден (нет команды ego-browser) - пока он не установлен и не настроен, "
                                 "программа работает в окне Chrome.")

    def test_engine(self):
        from . import cdp
        self.db.set_setting("browser_engine", self.browser_engine.currentData())
        cdp.set_engine(self.browser_engine.currentData())
        ch = cdp.Chrome()
        try:
            ch.launch("about:blank")
            n = len(ch.pages())
            QMessageBox.information(self, "Браузер", ("Браузер ego отвечает" if getattr(ch, "kind", "") == "ego"
                                                      else "Окно Chrome программы отвечает") + f" (вкладок программы: {n}).")
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Браузер", f"Не удалось подключиться: {ex}")

    def browse_browser(self):
        from PySide6.QtWidgets import QFileDialog
        f, _ = QFileDialog.getOpenFileName(self, "Браузер", "", "Программы (*.exe)")
        if f:
            self.browser_path.setText(f)
            self.browser.setCurrentIndex(self.browser.findData("custom"))

    def test_browser(self):
        self.db.set_setting("browser", self.browser.currentData())
        self.db.set_setting("browser_path", self.browser_path.text().strip())
        from .browser import open_url
        open_url("https://sudrf.ru", self.db)

    def browse_case_root(self):
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "Корень папок дел", "")
        if d:
            lines = [x for x in self.case_roots.toPlainText().splitlines() if x.strip()]
            if d not in lines:
                lines.append(str(Path(d)))
            self.case_roots.setPlainText("\n".join(lines))

    def _update_paths_info(self, location):
        from html import escape
        self._paths_info.setText(
            f"<b>Мониторинг судебных дел</b>, версия {__version__}<br>"
            f"Рабочая папка: {escape(self._settings_home)}<br>Папки дел и судебные акты: {escape(location)}<br>"
            "Все сведения хранятся только на этом компьютере; для резервной копии скопируйте рабочую папку.")

    def browse_cases_dir(self):
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "Папка для дел", self.cases_dir.text())
        if d:
            self.cases_dir.setText(d)

    def _cons_state(self):
        from . import consultant as CONS
        d = CONS.settings(self.db).proto_dir
        self.cons_proto.setText(f"{CONS.proto_state(d)}\nПапка: {d}")
        try:
            from . import kplus_local as KL
            st = KL.status(self.db)
            self.kplus_state.setText(
                (f"найдена: {st['folder']}" if st["folder"] else "папка Consultant не найдена (вставьте флешку)")
                + (f"; последнее пополнение {st['last_update']}" if st.get("last_update") else "")
                + ("; КонсультантПлюс запущен" if st.get("running") else ""))
        except Exception as ex:  # noqa
            self.kplus_state.setText(f"не определено: {ex}")

    def kplus_test(self):
        import time
        from PySide6.QtWidgets import QApplication
        from . import consultant as CONS
        from . import kplus_local as KL
        self._cons_save()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        t0 = time.time()
        try:
            items = KL.KPlus(self.db).search("трудовой договор", "law", 5)
            QApplication.restoreOverrideCursor()
            QMessageBox.information(self, "КонсультантПлюс на флешке",
                                    f"Поиск работает ({time.time() - t0:.0f} с). Найдено, первые документы:\n\n" +
                                    "\n".join(f"{it['index']}. {it['title'][:120]}" for it in items[:5]))
        except CONS.ConsultantError as ex:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "КонсультантПлюс на флешке", str(ex))
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "КонсультантПлюс на флешке", f"{type(ex).__name__}: {ex}\n\nПодробности — в "
                                f"файле kplus.log в рабочей папке программы.")
        self._cons_state()

    def _cons_save(self):
        self.db.set_setting("cons_mode", self.cons_mode.currentData() or "auto")
        self.db.set_setting("kplus_dir", self.kplus_dir.text().strip())
        self.db.set_setting("cons_login", self.cons_login.text().strip())
        self.db.set_setting("cons_password", self.cons_password.text())
        self.db.set_setting("cons_host", self.cons_host.text().strip())

    def cons_pick(self):
        from PySide6.QtWidgets import QFileDialog
        from . import consultant as CONS
        files, _ = QFileDialog.getOpenFileNames(self, "Файлы описания API КонсультантПлюс (consult_ext_service.proto "
                                                      "и common.proto)", str(Path.home() / "Downloads"),
                                                "Описание API (*.proto)")
        if not files:
            return
        try:
            names = CONS.install_protos(files, CONS.settings(self.db).proto_dir)
        except OSError as ex:
            QMessageBox.warning(self, "КонсультантПлюс", f"Не удалось скопировать файлы: {ex}"); return
        self._cons_state()
        QMessageBox.information(self, "КонсультантПлюс", "Скопированы в папку программы: " + ", ".join(names))

    def cons_test(self):
        from PySide6.QtWidgets import QApplication
        from . import consultant as CONS
        self._cons_save()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            text = CONS.check(CONS.settings(self.db))
            QApplication.restoreOverrideCursor()
            QMessageBox.information(self, "КонсультантПлюс", text)
        except CONS.ConsultantError as ex:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "КонсультантПлюс", str(ex))
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "КонсультантПлюс", f"{type(ex).__name__}: {ex}")
        self._cons_state()

    def _ai_load(self):
        from . import ai
        k = self.ai_provider.currentData()
        p = ai.PROVIDERS[k]
        self.ai_base.setText(self.db.get_setting(f"ai_base_{k}", "") or p["base"])
        self.ai_key.setText(self.db.get_setting(f"ai_key_{k}", ""))
        self.ai_key.setEnabled(p["key"])
        self.ai_model.setText(self.db.get_setting(f"ai_model_{k}", "") or p["model"])
        from PySide6.QtWidgets import QCompleter
        comp = QCompleter(p.get("models", [])); comp.setCaseSensitivity(Qt.CaseInsensitive)
        comp.setCompletionMode(QCompleter.UnfilteredPopupCompletion) if p.get("models") else None
        self.ai_model.setCompleter(comp)
        self.ai_model.setToolTip("Модели: " + ", ".join(p["models"]) if p.get("models") else "")
        web = bool(p.get("web"))
        for w in (self.ai_base, self.ai_model, self.ai_proxy):
            w.setEnabled(not web)
        self.ai_web_btn.setVisible(web); self.ai_web_note.setVisible(web)
        self._ai_current = k

    def _ai_save(self):
        k = self._ai_current
        self.db.set_setting("ai_provider", k)
        self.db.set_setting(f"ai_base_{k}", self.ai_base.text().strip())
        self.db.set_setting(f"ai_key_{k}", self.ai_key.text().strip())
        self.db.set_setting(f"ai_model_{k}", self.ai_model.text().strip())
        self.db.set_setting("ai_proxy", self.ai_proxy.text().strip())
        self.db.set_setting("ai_context", self.ai_context.text().strip())

    def ai_web_open(self):
        from . import gas, webchat, ai_policy as P
        if P.commercial():
            QMessageBox.information(self, "DeepSeek", "Браузерный ИИ пока недоступен в коммерческой версии.")
            return
        try:
            webchat.open_window(gas.port_of(self.db))
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "DeepSeek", f"Не удалось открыть окно браузера: {ex}")

    def ai_test(self):
        from PySide6.QtWidgets import QApplication
        from . import ai, ai_policy as P
        try:
            self._ai_save()
            cfg = ai.settings(self.db)
            grant = None
            if P.commercial():
                notice = P.consent_text(cfg, "Проверка отправит только тестовую фразу, без материалов дела. "
                                        "Для API используется ваш ключ доступа.")
                if QMessageBox.question(self, "Проверка подключения", notice, QMessageBox.Yes | QMessageBox.No,
                                        QMessageBox.No) != QMessageBox.Yes:
                    return
                grant = P.approve(self.db, cfg, "test")
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                with P.operation(self.db, cfg, grant):
                    ans = ai.test(cfg)
            finally:
                QApplication.restoreOverrideCursor()
            QMessageBox.information(self, "ИИ-помощник", "Подключение работает." if grant else f"Модель ответила: «{ans}». Подключение работает.")
        except (ai.AIError, P.Denied) as ex:
            QMessageBox.warning(self, "ИИ-помощник", str(ex))
        except Exception:
            QMessageBox.warning(self, "ИИ-помощник", "Не удалось проверить подключение.")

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
        from .ui_windows import show_info
        show_info(self, "Код приглашения", f"Передайте коллеге. Ему нужно открыть бота и отправить:\n\n/start {code}\n\n"
                  "Код одноразовый, действует 48 часов.")

    def client_invite(self):
        from .groups import NO_CLIENT
        names = sorted({(c["client"] or "").strip() for c in self.db.cases()} - {"", NO_CLIENT})
        name, ok = QInputDialog.getItem(self, "Доступ доверителя", "Доверитель (как указан в карточках дел):", names, 0, True)
        name = (name or "").strip()
        if not ok or not name:
            return
        code = self.svc.new_invite("client", name)
        from .ui_windows import show_info
        show_info(self, "Код доступа доверителя", f"Передайте доверителю ({name}). Ему нужно открыть бота и "
                  f"отправить:\n\n/start {code}\n\nКод одноразовый, действует 48 часов. Доверитель увидит только свои дела.")

    # ---------- Claude Desktop ----------
    def _claude_state(self):
        from . import claude_desktop as CD
        try:
            st = CD.status()
        except Exception as ex:  # noqa
            st = f"error: {ex}"
        self.cd_state.setText({"ok": "подключено (после подключения перезапустите Claude Desktop)",
                               "other": "подключена другая копия программы — нажмите «Подключить»",
                               "none": "не подключено"}.get(st, st))

    def claude_connect(self):
        from . import claude_desktop as CD
        try:
            paths = CD.install()
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Claude Desktop", f"Не удалось записать настройки Claude Desktop: {ex}"); return
        self.db.set_setting("claude_desktop", "1")
        self._claude_state()
        from .product_scope import commercial
        if commercial():
            QMessageBox.information(self,"Claude Desktop","Коммерческие коннекторы добавлены. "
                "Перезапустите Claude Desktop. Выберите и примените разрешения чтения MCP в этой вкладке; "
                "до этого доступ к делу запрещён.")
            return
        QMessageBox.information(self, "Claude Desktop",
                                "Программа добавлена в настройки Claude Desktop:\n" + "\n".join(str(p) for p in paths) +
                                "\n\nПолностью закройте Claude Desktop (значок в трее → Выход) и запустите снова. В чате "
                                "появятся коннекторы «court-monitor» (дела), «consultant» (КонсультантПлюс онлайн через "
                                "ego и API) и «consultant-flash» (КонсультантПлюс на флешке, без интернета). "
                                "Примеры просьб:\n"
                                "• «Какие заседания у меня на этой неделе?»\n"
                                "• «Подготовь ходатайство об ознакомлении по делу 2-7201/2026 и сохрани в папку дела»\n"
                                "• «Составь обращение в Люберецкий суд о выдаче решения и заполни форму в ГАС «Правосудие»».")

    def _open_ai_connections(self):
        from .product_scope import commercial
        if not commercial():
            return
        from .ui_ai_connections import AIConnectionsDialog
        from .mcp_launcher_preview import installed_commercial_launcher
        launcher = installed_commercial_launcher()
        AIConnectionsDialog(str(launcher) if launcher is not None else None,
                            launcher_verified=launcher is not None, parent=self).exec()

    def _apply_mcp_policy(self):
        from . import mcp_policy as MP
        scope=self.mcp_scope.currentData()
        consultant=self.mcp_consultant.isChecked()
        prior=MP.current(self.db)
        level={"off":0,"metadata":1,"documents":2}
        if level[scope]>level[prior[0]] or (consultant and not prior[1]):
            if QMessageBox.question(self,"Разрешить внешний MCP?",
                "Внешний ИИ-клиент сможет получить сведения дел и/или документы выбранного уровня, "
                "включая персональные данные, и передать их своему провайдеру. Запросы к КонсультантПлюс "
                "могут обращаться к внешней системе. Разрешение действует до его отзыва или нового входа. Продолжить?",
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                self.mcp_scope.setCurrentIndex(self.mcp_scope.findData(prior[0]))
                self.mcp_consultant.setChecked(prior[1])
                return
        try:
            MP.set_policy(self.db,scope,consultant)
        except Exception:
            QMessageBox.warning(self,"MCP","Не удалось сохранить разрешение. Проверьте вход в личный кабинет.")
            return
        QMessageBox.information(self,"MCP","Разрешение сохранено. Следующие вызовы будут проверяться по нему.")

    def claude_disconnect(self):
        from .product_scope import commercial
        if commercial():
            from . import mcp_policy as MP
            try:
                MP.set_policy(self.db,"off",False)
                self.mcp_scope.setCurrentIndex(self.mcp_scope.findData("off"))
                self.mcp_consultant.setChecked(False)
            except Exception:
                QMessageBox.warning(self,"MCP","Не удалось отозвать разрешение в базе.")
                return
        from . import claude_desktop as CD
        try:
            CD.uninstall()
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Claude Desktop", f"Не удалось изменить настройки Claude Desktop: {ex}"); return
        self.db.set_setting("claude_desktop", "0")
        self._claude_state()

    def save(self):
        from .secretstore import SecretProtectionError
        try:
            return self._save_impl()
        except SecretProtectionError as ex:
            QMessageBox.warning(self, "Защита настроек", f"{ex}\nЧасть обычных настроек могла быть сохранена.")
            return None

    def _save_impl(self):
        from .service import parse_times
        from . import telegram_channel
        from .product_scope import commercial
        cases_changed = commercial() and self.cases_dir.text().strip() != self._cases_dir_initial
        if commercial() and cases_changed:
            try:
                configured_cases_directory(self.cases_dir.text())
            except CasesRootUnavailable as ex:
                QMessageBox.warning(self, "Папка материалов дел", str(ex))
                return
        if self.tg_sync_on.isChecked() and not telegram_channel.CHAT_RE.fullmatch(self.tg_sync_chat.text().strip()):
            QMessageBox.warning(self, "Telegram-резерв", "Укажите положительный числовой ID приватного чата Telegram.")
            return
        if not parse_times(self.check_times.text()) and self.check_times.text().strip():
            QMessageBox.warning(self, "Проверьте", "Время проверок укажите через запятую, например: 07:30, 13:00, 18:00")
            return
        from .product_scope import commercial
        if commercial() and self.backup_dir.text().strip() != self._initial_backup_display.strip():
            from . import backup
            try:
                backup.read_backup_setting(self.db.path)
                backup.configured_backup_path(self.backup_dir.text().strip())
            except backup.BackupDestinationUnavailable as ex:
                QMessageBox.warning(self, "Резервные копии", str(ex))
                return
        self.db.set_setting("check_times", ", ".join(parse_times(self.check_times.text())))
        self.db.set_setting("summary_time", (parse_times(self.summary_time.text()) or ["08:00"])[0])
        self.db.set_setting("summary_enabled", "1" if self.summary_on.isChecked() else "0")
        self.db.set_setting("tg_greeting", "1" if self.greet_on.isChecked() else "0")
        self.db.set_setting("tg_client_notify", "1" if self.client_notify.isChecked() else "0")
        self.db.set_setting("tray_notify", "1" if self.win_notify.isChecked() else "0")
        w = self.window()
        if hasattr(w, "tray_notify_action"):
            w.tray_notify_action.blockSignals(True); w.tray_notify_action.setChecked(self.win_notify.isChecked())
            w.tray_notify_action.blockSignals(False)
        self.db.set_setting("close_to_tray", "1" if self.to_tray.isChecked() else "0")
        self.db.set_setting("toolbar_labels", "1" if self.toolbar_labels.isChecked() else "0")
        self.db.set_setting("auto_chain", "1" if self.auto_chain.isChecked() else "0")
        self.db.set_setting("auto_update", "1" if self.auto_update.isChecked() else "0")
        self.db.set_setting("auto_install", "1" if self.auto_install.isChecked() else "0")
        self.db.set_setting("browser", self.browser.currentData())
        self.db.set_setting("browser_engine", self.browser_engine.currentData())
        from . import cdp as _cdp
        _cdp.set_engine(self.browser_engine.currentData())
        if self.backup_dir.text().strip() and (not commercial() or
                self.backup_dir.text().strip() != self._initial_backup_display.strip()):
            self.db.set_setting("backup_dir", self.backup_dir.text().strip())
            if commercial():
                self._initial_backup_display = self.backup_dir.text().strip()
                self._backup_info()
        self._cal_save()
        self.db.set_setting("gas_enabled", "1" if self.gas_on.isChecked() else "0")
        self.db.set_setting("gas_interval", self.gas_interval.text().strip() or "30")
        self.db.set_setting("portals_mode", self.portals_mode.currentData() or "daily")
        from .service import parse_times as _pt
        self.db.set_setting("portals_time", (_pt(self.portals_time.text()) or ["09:00"])[0])
        self.db.set_setting("rep_diploma", self.diploma.text().strip())
        self.db.set_setting("phonebook_enabled", "1" if self.pb_on.isChecked() else "0")
        self.db.set_setting("phonebook_days", self.pb_days.text().strip() or "7")
        self.db.set_setting("phonebook_moscow", "1" if self.pb_moscow.isChecked() else "0")
        self.db.set_setting("gas_login_method", self.gas_method.currentData() or "password")
        self.db.set_setting("esia_login", self.esia_login.text().strip())
        self.db.set_setting("esia_password", self.esia_password.text())
        self.db.set_setting("esia_totp", self.esia_totp.text().strip())
        self.db.set_setting("mos_role", self.mos_role.currentText().strip() or "Частное лицо")
        self.db.set_setting("gas_autologin", "1" if self.gas_auto.isChecked() else "0")
        self.db.set_setting("browser_path", self.browser_path.text().strip())
        # A missing/unreadable location is not permission to reset the setting.
        if not commercial() or cases_changed:
            self.db.set_setting("cases_dir", self.cases_dir.text().strip())
            self._cases_dir_initial = self.cases_dir.text().strip()
            if cases_changed:
                if self._cases_dir_warning is not None:
                    self._cases_dir_warning.clear()
                    self._cases_dir_warning.hide()
                self._update_paths_info(self._cases_dir_initial)
        self.db.set_setting("case_roots", "\n".join(x.strip() for x in self.case_roots.toPlainText().splitlines() if x.strip()))
        self.db.set_setting("acts_to_inbox", "1" if self.acts_inbox.isChecked() else "0")
        self.db.set_setting("inbox_autosort", "1" if self.inbox_auto.isChecked() else "0")
        self.db.set_setting("inbox_threshold", self.inbox_threshold.currentData() or "medium")
        self.db.set_setting("file_index", "1" if self.file_index.isChecked() else "0")
        self._ai_save()
        self._cons_save()
        for k, w in (("rep_name", self.rep_name), ("rep_address", self.rep_address),
                     ("rep_phone", self.rep_phone), ("rep_email", self.rep_email)):
            self.db.set_setting(k, w.text().strip())
        self.db.set_setting("gh_token", self.gh_token.text().strip())
        self._tg_sync_save()
        self._wifi_save()
        if self.wifi_on.isChecked():
            try:
                self.svc.wifi_apply()
            except Exception as ex:  # noqa — остальные настройки сохранены; порт не остаётся открытым
                QMessageBox.warning(self, "Wi-Fi", str(ex))
        # блоки функций
        for name, cb in getattr(self, "block_checks", {}).items():
            BLK.set_block(self.db, name, cb.isChecked())
        # уведомления Telegram по типам изменений
        from .bot_views import set_notify_pref
        for kind, (cb, combo) in getattr(self, "notify_rows", {}).items():
            set_notify_pref(self.db, kind, cb.isChecked(), combo.currentData() or "instant")
        try:
            set_autostart(self.autostart.isChecked())
        except OSError as ex:
            QMessageBox.warning(self, "Автозапуск", f"Не удалось изменить автозапуск: {ex}")
        from . import theme as _theme
        if self.theme.currentData() != _theme.current():
            win = self.window()
            if hasattr(win, "set_theme"):
                win.set_theme(self.theme.currentData())
            else:
                self.db.set_setting("theme", self.theme.currentData())
        QMessageBox.information(self, "Настройки", "Настройки сохранены.")
