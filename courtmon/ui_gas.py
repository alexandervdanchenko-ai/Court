"""Вкладка «ГАС «Правосудие»»: обращения, поданные в электронном виде, и подготовка обращений граждан (59-ФЗ)."""
import json
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QSplitter, QTableWidget,
    QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)

from . import gas
from .ui_windows import show_window

COLS = ["Дата", "Номер обращения", "Суд", "Дело (в обращении)", "Вид", "Статус", "Изменено",
        "Дело в реестре (актуальный номер)"]
STATUS_COLORS = {"Отклонено": "#F4B8B8", "Возвращено": "#F4B8B8", "Отказано": "#F4B8B8",
                 "Зарегистрировано": "#DCEFD8", "Передано на рассмотрение судье": "#D5E8F7",
                 "Отправлено в суд": "#FFF3C4", "Проверка ЭП пройдена": "#FFF3C4"}


class _Sig(QObject):
    done = Signal(object, str)


class _Text(QObject):
    """Передача текста о ходе работы из фоновой задачи в окно."""
    text = Signal(str)


def _run(fn, cb):
    """Выполнение fn в фоне; cb(результат, ошибка) — в основном потоке."""
    sig = _Sig()
    sig.done.connect(cb)

    def work():
        try:
            sig.done.emit(fn(), "")
        except Exception as ex:  # noqa
            sig.done.emit(None, str(ex))
    from . import ui_jobs
    ui_jobs.start(work, paid=True, denied=lambda: sig.done.emit(None, "Работа остановлена или недоступна."))
    return sig


class GasTab(QWidget):
    def __init__(self, db, service, parent=None):
        super().__init__(parent)
        self.db, self.svc = db, service
        self._sigs = []
        self.open_case = None
        top = QHBoxLayout()
        for text, slot in (("Открыть ГАС «Правосудие» и войти", self.open_site), ("Обновить обращения", self.refresh_site),
                           ("Загрузить архив…", self.load_archive),
                           ("Связать с делами", self.relink_all),
                           ("Новое обращение (59-ФЗ)…", self.new_letter), ("Первоначальная настройка", self.setup_help)):
            b = QPushButton(text); b.clicked.connect(slot); top.addWidget(b)
            if slot == self.open_site:
                self.open_btn = b
        top.addStretch()
        self.state = QLabel("—"); self.state.setWordWrap(True)
        self.find = QLineEdit(); self.find.setPlaceholderText("номер, суд, дело, вид, статус…")
        self.find.textChanged.connect(self.refresh)
        self.status_f = QComboBox(); self.status_f.addItem("Все статусы", "")
        for s in ("Отправлено в суд", "Проверка ЭП пройдена", "Зарегистрировано", "Передано на рассмотрение судье", "Отклонено"):
            self.status_f.addItem(s, s)
        self.status_f.currentIndexChanged.connect(self.refresh)
        fl = QHBoxLayout(); fl.addWidget(QLabel("Найти:")); fl.addWidget(self.find, 3); fl.addWidget(self.status_f, 1)
        packet = QPushButton("Сверить пакет…")
        packet.setObjectName("gasPacketCheck")
        packet.setToolTip("Создание описи и локальная сверка документов без отправки")
        packet.clicked.connect(self.open_packet)
        fl.addWidget(packet)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        for i, w in enumerate([110, 190, 250, 120, 260, 190, 110]):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSortIndicator(0, Qt.DescendingOrder)  # новые обращения — сверху
        self.table.itemSelectionChanged.connect(self.show_history)
        self.table.doubleClicked.connect(self.open_linked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        self.history = QTextBrowser(); self.history.setOpenLinks(False)
        self.history.anchorClicked.connect(self._link)
        self.log = QTextBrowser()
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        bottom = QSplitter(Qt.Horizontal); bottom.addWidget(self.history); bottom.addWidget(self.log)
        bottom.setSizes([600, 400])
        split.addWidget(bottom); split.setSizes([420, 260])
        lay = QVBoxLayout(self); lay.addLayout(top); lay.addWidget(self.state); lay.addLayout(fl); lay.addWidget(split)
        self.svc.gas_status.connect(self._status)
        self.svc.gas_done.connect(self.refresh)
        self._status(("Последнее обновление: " + db.get_setting("gas_last", "")) if db.get_setting("gas_last", "") else
                     "Нажмите «Открыть ГАС «Правосудие» и войти» — программа войдёт по логину и паролю Госуслуг из настроек и будет читать раздел «Обращения».")
        from .ui_common import wrap_rows
        _compact_form_combo(self.status_f)
        wrap_rows(self)
        self.refresh()

    # ---------- действия ----------
    def _status(self, text):
        self.state.setText(text)

    def open_site(self):
        def done(msg, err):
            self.open_btn.setEnabled(True)
            self._status(f"Не удалось открыть окно: {err}" if err else (msg or "Окно ГАС «Правосудие» открыто."))
            if not err and msg and "выполнен" in msg:
                self.refresh_site()
        port = gas.port_of(self.db)          # база читается здесь, в основном потоке
        cfg = gas.login_config(self.db)
        if cfg["method"] == "password" and not cfg["password"]:
            QMessageBox.information(self, "ГАС «Правосудие»",
                                    "Укажите логин и пароль от Госуслуг: Настройки → ГАС «Правосудие». "
                                    "Окно будет открыто, войдите в нём вручную.")
            cfg = None
        self.open_btn.setEnabled(False)
        self._status("Открываю окно ГАС «Правосудие»…")
        status = self.svc.gas_status.emit          # сигнал — передача текста из фоновой задачи в окно
        self._sigs.append(_run(lambda: gas.open_site(port, cfg, status), done))

    def load_archive(self):
        from PySide6.QtWidgets import QSpinBox
        try:
            default = int(self.db.get_setting("gas_archive_years", "3") or 3)
        except ValueError:
            default = 3
        prompt = QDialog(self)
        prompt.setWindowTitle("Архив обращений")
        layout = QVBoxLayout(prompt)
        notice = QLabel("Сайт ищет обращения за периоды не длиннее шести месяцев. Программа переберёт "
                                        "периоды от сегодняшнего дня назад.\n\nЗагрузить обращения за последние (лет):")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        years_box = QSpinBox(prompt)
        years_box.setRange(1, 15)
        years_box.setValue(default)
        notice.setBuddy(years_box)
        years_box.setAccessibleName(notice.text())
        layout.addWidget(years_box)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(prompt.accept)
        buttons.rejected.connect(prompt.reject)
        layout.addWidget(buttons)
        from .ui_common import fit_to_screen
        fit_to_screen(prompt, 530, 220)
        years_box.setFocus()
        ok = prompt.exec() == QDialog.Accepted
        years = years_box.value()
        prompt.deleteLater()
        if not ok:
            return
        self.db.set_setting("gas_archive_years", str(years))
        self._status(f"Загружаю обращения за {years} г. (по шестимесячным периодам)…")
        if not self.svc.gas_refresh(manual=True, archive_years=years):
            self._status("Обновление уже выполняется — повторите позже.")

    def refresh_site(self):
        self._status("Читаю раздел «Обращения»…")
        if not self.svc.gas_refresh(manual=True):
            self._status("Обновление уже выполняется…")

    def setup_help(self):
        QMessageBox.information(self, "ГАС «Правосудие» — настройка", (
            "Программа работает в отдельном окне Google Chrome со своим постоянным профилем: вход и файлы cookie "
            "сохраняются между запусками. Основной профиль Chrome использовать нельзя — начиная с версии 136 Chrome "
            "не позволяет программам управлять им, а сохранённые в нём пароли и cookie зашифрованы ключом этого профиля. "
            "Вместо сохранённых в Chrome паролей программа вводит логин и пароль из своих настроек.\n\n"
            "Вход по логину и паролю Госуслуг (по умолчанию):\n"
            "1. Настройки → ГАС «Правосудие»: способ входа, логин (телефон, эл. почта или СНИЛС) и пароль.\n"
            "2. Нажмите «Открыть ГАС «Правосудие» и войти»: программа отметит согласие, перейдёт на Госуслуги, "
            "введёт логин и пароль.\n"
            "3. Введите одноразовый код из приложения-аутентификатора в окне браузера. Если в настройках указан "
            "секретный ключ аутентификатора, код программа введёт сама — вход полностью автоматический.\n"
            "Когда сеанс завершится, программа при очередной проверке войдёт заново сама (если нужен код — "
            "напомнит в Telegram).\n\n"
            "Вход по электронной подписи: в окне программы один раз установите расширение «CryptoPro Extension "
            "for CAdES Browser Plug-in» и входите через «Войти с помощью электронной подписи» (PIN-код Рутокена).\n\n"
            "Обновление: сайт показывает обращения только после нажатия «Найти» и ищет за период не длиннее шести "
            "месяцев. Программа сама нажимает «Найти» (последние шесть месяцев), а при первом обновлении и по кнопке "
            "«Загрузить архив…» перебирает шестимесячные периоды назад (по умолчанию за 3 года).\n\n"
            "Обновление (по умолчанию): один раз в день — через минуту после запуска программы она открывает окно, "
            "входит в ГАС «Правосудие», читает обращения, затем личный кабинет mos-gorsud.ru; в этот день вход больше "
            "не повторяется. Если программа работает с вечера — обновление в 09:00 (Настройки → ГАС «Правосудие»). "
            "Кнопка «Обновить обращения» — обновить сейчас. Обращения программа только заполняет — отправляете их вы "
            "сами.\n\nСвязь с делами: программа ищет дело по номеру из обращения, номеру материала (М-…), УИД и по "
            "номеру, который суд указал в истории рассмотрения; столбец «Дело в реестре» показывает актуальный номер. "
            "Неопознанные обращения свяжите вручную: правой кнопкой → «Связать с делом…»."))

    def open_packet(self):
        from .ui_form_packet import PacketDialog
        show_window(PacketDialog(self), key="gas-local-packet")

    def new_letter(self):
        show_window(LetterDialog(self.db, self))

    # ---------- таблица ----------
    def refresh(self):
        q = self.find.text().strip().lower()
        st = self.status_f.currentData()
        rows = self.db.conn.execute(
            """SELECT gas_appeals.*, cases.number AS reg_case, courts.name AS reg_court FROM gas_appeals
               LEFT JOIN cases ON cases.id = gas_appeals.case_id LEFT JOIN courts ON courts.id = cases.court_id
               ORDER BY gas_appeals.id""").fetchall()
        from . import deadlines as DL
        rows = sorted(rows, key=lambda r: DL.parse_date(r["reg_date"]) or DL.parse_date("01.01.2000"), reverse=True)
        rows = [r for r in rows if (not st or r["status"] == st) and
                (not q or q in " ".join(str(r[k] or "") for k in ("number", "court", "case_number", "kind", "status")).lower())]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            d = DL.parse_date(r["reg_date"])
            vals = [(r["reg_date"], d.isoformat() + (r["reg_date"] or "")[10:] if d else ""), (r["number"], r["number"]),
                    (r["court"], r["court"]), (r["case_number"], r["case_number"]), (r["kind"], r["kind"]),
                    (r["status"], r["status"]), (r["updated_at"], r["updated_at"]),
                    (self._reg_text(r), r["reg_case"] or "~")]
            for col, (text, key) in enumerate(vals):
                it = _Item(text, key or "", r["id"])
                if col == 7:
                    if not r["case_id"]:
                        it.setToolTip("Обращение не связано с делом реестра — правой кнопкой: «Связать с делом…»")
                    elif r["case_manual"]:
                        it.setToolTip("Связано вручную")
                if col == 5 and r["status"] in STATUS_COLORS:
                    from . import theme as _t
                    it.setBackground(QBrush(QColor(_t.tint(STATUS_COLORS[r["status"]]))))
                self.table.setItem(i, col, it)
        self.table.setSortingEnabled(True)
        logs = self.db.conn.execute("SELECT * FROM gas_log ORDER BY id DESC LIMIT 100").fetchall()
        self.log.setHtml("<b>Журнал изменений обращений</b><br>" + "<br>".join(
            f"{_h(x['detected_at'])} — {_h(x['text'])}" for x in logs) if logs else "<i>Изменений пока нет.</i>")

    @staticmethod
    def _reg_text(r):
        if not r["case_id"]:
            return "— не связано"
        from .display import court_short
        num = (r["reg_case"] or "").split("~")[0].strip()
        changed = num and r["case_number"] and num.lower().replace(" ", "") not in (r["case_number"] or "").lower().replace(" ", "")
        return (f"№ {num}" + (" ⟵ новый номер" if changed else "") + (f" · {court_short(r['reg_court'])}" if r["reg_court"] else "")
                + (" ✎" if r["case_manual"] else ""))

    def table_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        a = self.current()
        if a is None:
            return
        m = QMenu(self)
        m.addAction("Связать с делом…", self.link_case)
        if a["case_id"]:
            m.addAction("Открыть дело", self.open_linked)
        if a["case_manual"] or a["case_id"]:
            m.addAction("Отвязать (определить дело автоматически)", lambda: self._unlink(a["id"]))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def link_case(self):
        a = self.current()
        if a is None:
            return
        from .ui_pick import pick_case

        def picked(cid):
            fresh = self.db.conn.execute("SELECT * FROM gas_appeals WHERE id = ?", (a["id"],)).fetchone()
            if fresh is None or any(fresh[k] != a[k] for k in ("court", "region", "case_number", "process_id")):
                QMessageBox.warning(self, "Обращение изменилось", "Обновите список и подтвердите связь заново.")
                return
            try:
                gas.link_manual(self.db, a["id"], cid)
            except ValueError as exc:
                QMessageBox.warning(self, "Не удалось связать", str(exc))
                return
            try:
                self._after_link()
            except RuntimeError:
                pass
        pick_case(self.db, self, "Связать обращение с делом",
                  f"Обращение № {a['number']} от {a['reg_date']} ({a['court']}); номер дела в обращении: "
                  f"{a['case_number'] or 'не указан'}. Выберите дело реестра:",
                  (a["case_number"] or "").split("~")[0].strip(), on_pick=picked, require_explicit=True)

    def _unlink(self, appeal_id):
        gas.link_manual(self.db, appeal_id, None)
        self._after_link()

    def relink_all(self):
        n = gas.relink(self.db, full=True)
        try:
            from . import writs
            writs.refresh_all(self.db)
        except Exception:  # noqa
            pass
        left = self.db.conn.execute("SELECT COUNT(*) FROM gas_appeals WHERE case_id IS NULL").fetchone()[0]
        self._status(f"Привязка обращений к делам обновлена: изменено {n}; без дела — {left} "
                     "(их можно связать вручную: правой кнопкой → «Связать с делом…»).")
        self.refresh()

    def _after_link(self):
        try:
            from . import writs
            writs.refresh_all(self.db)
        except Exception:  # noqa
            pass
        self.refresh()

    def current(self):
        r = self.table.currentRow()
        if r < 0 or not self.table.item(r, 0):
            return None
        return self.db.conn.execute("SELECT * FROM gas_appeals WHERE id = ?", (self.table.item(r, 0).data(Qt.UserRole),)).fetchone()

    def show_history(self):
        a = self.current()
        if a is None:
            self.history.setHtml(""); return
        hist = json.loads(a["history"] or "[]")
        parts = [f"<b>№ {_h(a['number'])}</b> от {_h(a['reg_date'])}<br>{_h(a['court'])}"
                 + (f", дело № {_h(a['case_number'])}" if a["case_number"] else "") + f"<br>{_h(a['kind'])}<br>"]
        for h in hist:
            parts.append(f"<p><b>{_h(h['time'])} — {_h(h['status'])}</b>" + (f"<br><i>{_h(h['comment'])}</i>" if h.get("comment") else ""))
            for f in h.get("files", []):
                url = f["url"] if f["url"].startswith("http") else gas.EJ + f["url"]
                parts.append(f"<br>&nbsp;&nbsp;<a href='{_h(url)}'>{_h(f['name'])}</a>" + (" (подписано УКЭП)" if f.get("signed") else ""))
            parts.append("</p>")
        if not hist:
            parts.append("<i>История ещё не загружена — нажмите «Обновить обращения».</i>")
        parts.append(f"<p><a href='{gas.APPEALS_URL}'>Открыть раздел «Обращения» на сайте</a></p>")
        self.history.setHtml("".join(parts))

    def _link(self, url):
        """Файлы из истории открываются в окне ГАС «Правосудие» (там действует вход), остальные ссылки — в браузере."""
        u = url.toString()
        if u.startswith(gas.EJ):
            def done(_r, err):
                if err:
                    from .browser import open_url
                    open_url(u, self.db)
            port = gas.port_of(self.db)
            self._sigs.append(_run(lambda: _open_in_gas(port, u), done))
        else:
            from .browser import open_link
            open_link(url, self.db)

    def open_linked(self, *_):
        a = self.current()
        if a is not None and a["case_id"] and self.open_case:
            self.open_case(a["case_id"], "card")


def _open_in_gas(db, url):
    ch = gas.chrome(db)
    if not ch.running():
        raise RuntimeError("окно не открыто")
    with ch.tab(gas.EJ, url) as t:
        t.eval(f"window.open({json.dumps(url)}, '_blank')")
        t.call("Page.bringToFront")


def _h(s):
    import html
    return html.escape(str(s or ""))


class _Item(QTableWidgetItem):
    def __init__(self, text, key, rid):
        super().__init__("" if text is None else str(text))
        self.key = key
        self.setFlags(self.flags() & ~Qt.ItemIsEditable)
        self.setData(Qt.UserRole, rid)

    def __lt__(self, other):
        return str(self.key) < str(other.key)


def _compact_form_combo(combo):
    from PySide6.QtWidgets import QSizePolicy
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(8)
    combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    combo.currentTextChanged.connect(combo.setToolTip)
    combo.setToolTip(combo.currentText())


def _compact_check(form, check, title):
    full = check.text()
    check.setText(title)
    check.setAccessibleName(full)
    check.setToolTip(full)
    form.addRow(check)
    detail = QLabel(full)
    detail.setWordWrap(True)
    detail.setBuddy(check)
    form.addRow(detail)


def _scroll_dialog_body(form, *before_after):
    from PySide6.QtWidgets import QScrollArea
    body = QWidget()
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    for item in before_after:
        if item is form:
            layout.addLayout(form)
        else:
            layout.addWidget(item)
    scroller = QScrollArea()
    scroller.setFrameShape(QScrollArea.NoFrame)
    scroller.setWidgetResizable(True)
    scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroller.setWidget(body)
    return scroller


class LetterDialog(QDialog):
    """Обращение гражданина (59-ФЗ): программа заполняет форму на сайте, отправляете вы."""

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._sigs = []
        self.setWindowTitle("Обращение в суд (Федеральный закон № 59-ФЗ) через ГАС «Правосудие»")
        self.court = QComboBox(); self.court.setEditable(True); self.court.setInsertPolicy(QComboBox.NoInsert)
        from .ui_common import court_groups
        self.court.addItem("", None)
        for _t, cs in court_groups(db.courts()):
            for c in cs:
                self.court.addItem(c["name"], c["id"])
        self.court.completer().setFilterMode(Qt.MatchContains)
        self.court.currentIndexChanged.connect(self._court_changed)
        self.region = QComboBox(); self.region.addItem(""); self.region.addItems(gas.REGIONS)
        self.subject = QLineEdit(); self.subject.setPlaceholderText("заполняется из текста («ЖАЛОБА на …»); например: Жалоба на действия сотрудников аппарата суда")
        self.subject.editingFinished.connect(self._auto_subject)
        self.text = QPlainTextEdit(); self.text.setMinimumHeight(220)
        self.text.setPlaceholderText("Текст обращения. Можно загрузить из файла .docx или .txt кнопкой ниже.")
        lt = QPushButton("Загрузить текст из файла…"); lt.clicked.connect(self.load_text)
        self.files = QListWidget(); self.files.setMaximumHeight(110)
        fb = QHBoxLayout()
        b1 = QPushButton("Добавить файлы…"); b1.clicked.connect(self.add_files)
        b2 = QPushButton("Убрать"); b2.clicked.connect(lambda: [self.files.takeItem(self.files.row(i)) for i in self.files.selectedItems()])
        fb.addWidget(b1); fb.addWidget(b2); fb.addStretch()
        self.r_email = QRadioButton("по электронной почте"); self.r_post = QRadioButton("в письменной форме по почте")
        self.r_email.setChecked(True)
        rb = QVBoxLayout(); rb.addWidget(self.r_email); rb.addWidget(self.r_post)
        self.count = QLabel(""); self.text.textChanged.connect(self._count)
        from PySide6.QtWidgets import QCheckBox
        self.addr_actual = QCheckBox("Почтовый адрес в форме — фактический (из профиля Госуслуг), а не адрес регистрации")
        self.addr_actual.setChecked(self.db.get_setting("letter_address", "addressActual") == "addressActual")
        self.auto_send = QCheckBox("Отправить обращение после заполнения (программа спросит подтверждение)")
        self.auto_send.setChecked(self.db.get_setting("letter_auto_send", "1") == "1")
        for combo in (self.court, self.region):
            _compact_form_combo(combo)
        f = QFormLayout()
        f.setRowWrapPolicy(QFormLayout.WrapAllRows)
        f.addRow("Суд (получатель):", self.court); f.addRow("Регион на сайте:", self.region)
        f.addRow("Тема:", self.subject); f.addRow("Содержание:", self.text); f.addRow("", lt)
        f.addRow("", self.count)
        f.addRow("Файлы:", self.files); f.addRow("", fb); f.addRow("Ответ направить:", rb)
        _compact_check(f, self.addr_actual, "Фактический адрес")
        _compact_check(f, self.auto_send, "Отправить после заполнения")
        note = QLabel("Фамилия, имя, отчество, адрес, телефон и электронная почта подставляются сайтом из вашей учётной записи "
                      "(ЕСИА). Программа заполнит форму в окне ГАС «Правосудие»; проверьте её и нажмите «Отправить» сами.")
        note.setWordWrap(True); from . import theme as _t; note.setStyleSheet(f"color:{_t.tint('#555')}")
        self.result = QLabel(""); self.result.setWordWrap(True)
        bb = QDialogButtonBox()
        self.go = bb.addButton("Заполнить форму на сайте", QDialogButtonBox.AcceptRole)
        bb.addButton("Закрыть", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.fill); bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self); lay.addWidget(_scroll_dialog_body(f, f, note, self.result), 1); lay.addWidget(bb)
        self.resize(760, 720)

    def _confirm_send(self, data, todo):
        """Отправка из программы — после подтверждения; при незаполненных пунктах — только вручную."""
        if todo:
            self.result.setText(self.result.text() + "<br>Автоматическая отправка не выполнена: не всё заполнено.")
            return
        files = [Path(f).name for f in data.get("files") or []]
        msg = (f"Получатель: {data['court']}\nТема: {data['subject']}\nТекст: {gas.letter_length(data['text'])} знаков\n"
               f"Файлы ({len(files)}): " + (", ".join(files) if files else "нет") + "\n"
               f"Ответ: {'по электронной почте' if data['response'] == 'email' else 'по почте'}\n\n"
               "Форма заполнена в окне ГАС «Правосудие» — её можно просмотреть перед отправкой. Отправить обращение сейчас?")
        if QMessageBox.question(self, "Отправить обращение?", msg) != QMessageBox.Yes:
            self.result.setText(self.result.text() + "<br>Не отправлено — при необходимости нажмите «Отправить» на сайте.")
            return
        self.result.setText("Отправляю обращение…")
        port = gas.port_of(self.db)

        def sent(res, err):
            try:
                if err:
                    self.result.setText(f"<span style='color:#B00000'>Отправка не подтверждена: {_h(err)}</span>"
                                        "<br>Проверьте окно ГАС «Правосудие» и раздел «Обращения».")
                else:
                    self.result.setText("<b>Обращение отправлено.</b> " + _h((res or {}).get("message") or "")
                                        + "<br>Номер и движение появятся на вкладке после обновления раздела «Обращения».")
            except RuntimeError:
                pass                         # окно закрыто
        self._sigs.append(_run(lambda: gas.send_letter(port), sent))

    def _court_changed(self, *_):
        cid = self.court.currentData()
        c = self.db.court(cid) if cid else None
        if c:
            r = gas.region_for(c["region"])
            if r:
                self.region.setCurrentText(r)

    def load_text(self):
        path, _ = QFileDialog.getOpenFileName(self, "Текст обращения", "", "Документы (*.docx *.txt)")
        if not path:
            return
        try:
            if path.lower().endswith(".docx"):
                import docx
                text = "\n".join(p.text for p in docx.Document(path).paragraphs)
            else:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Файл", f"Не удалось прочитать файл: {ex}"); return
        self.text.setPlainText(text.strip())
        self._auto_subject()

    def _auto_subject(self, *_):
        """Тема — из текста («ЖАЛОБА» + следующая строка), если не указана; склеенные слова разделяются."""
        cur = self.subject.text()
        fixed = gas.clean_subject(cur) if cur.strip() else gas.subject_from_text(self.text.toPlainText())
        if fixed and fixed != cur:
            self.subject.setText(fixed)

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Файлы к обращению", "",
            "Принимаются сайтом (*.pdf *.rtf *.doc *.docx *.xls *.xlsx *.odt *.jpg *.jpeg *.png);;Все файлы (*)")
        bad = []
        for p in paths:
            why = gas.letter_file_problem(p)
            if why:
                bad.append(f"{Path(p).name}: {why}")
                continue
            if not self.files.findItems(p, Qt.MatchExactly):
                self.files.addItem(p)
        if bad:
            QMessageBox.warning(self, "Файлы", "Не добавлены (сайт их не примет):\n" + "\n".join(bad))

    def _count(self):
        n = gas.letter_length(self.text.toPlainText().strip())
        over = n > gas.LETTER_MAX
        self.count.setText(f"Знаков: {n} из {gas.LETTER_MAX}" + (" — больше допустимого на сайте: полный текст можно "
                                                                    "приложить файлом (программа предложит при заполнении)" if over else ""))
        self.count.setStyleSheet("color:#B42318; font-weight:bold" if over else "color:#667085")

    def fill(self):
        self._auto_subject()
        court = self.court.currentText().strip()
        if not court or not self.subject.text().strip() or not self.text.toPlainText().strip():
            QMessageBox.information(self, "Проверьте данные", "Укажите суд, тему и содержание обращения."); return
        self.db.set_setting("letter_address", "addressActual" if self.addr_actual.isChecked() else "addressRegistration")
        self.db.set_setting("letter_auto_send", "1" if self.auto_send.isChecked() else "0")
        text = self.text.toPlainText().strip()
        files = [self.files.item(i).text() for i in range(self.files.count())]
        n = gas.letter_length(text)
        if n > gas.LETTER_MAX:
            from datetime import datetime
            name = f"Текст обращения {datetime.now():%d.%m.%Y}.docx"
            if QMessageBox.question(
                    self, "Текст длиннее 5000 знаков",
                    f"В тексте {n} знаков, а сайт ГАС «Правосудие» принимает в поле «Содержание обращения» не более "
                    f"{gas.LETTER_MAX}.\n\nПриложить полный текст файлом «{name}» (первым вложением), а в форму "
                    "поставить краткий текст со ссылкой на приложенный файл?\n\n«Нет» — вернуться и сократить текст.")\
                    != QMessageBox.Yes:
                return
            path = gas.letter_docx(text, gas.files_dir() / "Обращения" / name)
            files = [str(path)] + [f for f in files if f != str(path)]
            text = gas.letter_short_text(text, self.subject.text().strip(), name)
        data = {"region": self.region.currentText(), "court": court, "subject": self.subject.text().strip(),
                "text": text, "response": "email" if self.r_email.isChecked() else "post", "files": files,
                "address": "addressActual" if self.addr_actual.isChecked() else "addressRegistration"}
        self.go.setEnabled(False)
        self.result.setText("Заполняю форму в окне ГАС «Правосудие»…")

        def done(report, err):
            try:
                self.go.setEnabled(True)
            except RuntimeError:
                return                       # окно обращения закрыто до окончания заполнения
            if err:
                from . import theme as _t
                self.result.setText(f"<span style='color:{_t.tint('#B00000')}'>{_h(err)}</span>"); return
            ok = [x for x in report if not x.startswith("!")]
            todo = [x[1:] for x in report if x.startswith("!")]
            self.result.setText("Заполнено: " + ", ".join(_h(x) for x in ok) + "."
                                + ("<br><b>Сделайте вручную:</b> " + "; ".join(_h(x) for x in todo) if todo else "")
                                + "<br><b>Проверьте форму в окне браузера и нажмите «Отправить».</b> После отправки обращение "
                                  "появится на вкладке при следующем обновлении.")
            if self.auto_send.isChecked():
                self._confirm_send(data, todo)
        port = gas.port_of(self.db)
        cfg = gas.login_config(self.db)
        cfg["interactive"] = True
        progress = _Text(); progress.text.connect(self.result.setText)
        self._sigs.append(progress)
        self._sigs.append(_run(lambda: gas.fill_letter(port, data, cfg, progress.text.emit), done))
