"""Окно добавления и редактирования дела.

Достаточно вставить ссылку на карточку дела (или УИД и выбрать суд): программа загрузит карточку с сайта
и заполнит суд, номер, УИД, вид дела, инстанцию, стороны, судью, ближайшее заседание и состояние.
Все поля остаются доступными для правки; доверитель, процессуальный статус и примечания — Ваши."""
import threading
from datetime import datetime
from urllib.parse import urlparse

from . import hearing_slots as HS
from PySide6.QtCore import QDateTime, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from . import kartoteki as K
from .constants import CASE_STATES, CATEGORIES, INSTANCES, STATUSES
from .parsing_input import detect
from .kad_search_controller import ManualKadSearchController
from .kad_search_session import run_owned_search

DT_FMT = "yyyy-MM-dd HH:mm"
NO_COURT = "— суд будет определён по ссылке или выберите из списка —"


class _Row(dict):
    """Минимальная «строка дела» для поиска карточки до сохранения дела."""
    def keys(self):
        return list(super().keys())


class _Fetcher(QObject):
    done = Signal(object, str)   # карточка или None, текст ошибки

    def run(self, url, court, uid, category, number="", port=None):
        def work():
            from . import monitor, sudrf
            from . import mosgorsud as MG
            try:
                s = sudrf.Session()
                s.browser_port = port
                from . import highcourts as HC
                from . import kad_autofill as KA
                if KA.is_kad_input(url):
                    card = KA.fetch_card(s, url, port)
                elif url and HC.is_supported(url) or court and court["platform"] in ("vsrf", "ksrf"):
                    target = url or HC.url_for(court, number)
                    if not target:
                        raise sudrf.SudrfError("Для Верховного и Конституционного Суда укажите ссылку на карточку "
                                               "(обращение) или номер производства (обращения).")
                    card = HC.fetch(s, target)
                    from . import highcourt_search as HS
                    platform = HC.platform_of(target)
                    if HS.number_matches(platform, number) and card.number.casefold() != number.strip().casefold():
                        raise sudrf.SudrfError("Номер карточки высшего суда отличается от указанного. Проверьте ссылку.")
                elif url and MG.is_card_url(url):
                    card = MG.fetch_card(s, url, port)
                elif url and sudrf.is_card_url(url):
                    card = sudrf.fetch_card(s, url)
                elif (uid or number) and court and court["platform"] == "mos-gorsud":
                    from .db import Database
                    from .paths import db_path
                    tdb = Database(db_path())
                    fake = {"uid": uid, "number": number, "court_id": court["id"]}
                    found = monitor.find_mos_card(s, tdb, _Row(fake))
                    card = MG.fetch_card(s, found, port)
                elif uid and court and court["url"]:
                    kart = K.for_case_any(court, category)
                    found = monitor.uid_candidates(s, court, uid, kart) if kart else []
                    if not found:
                        raise sudrf.SudrfError("Дело с таким УИД на сайте этого суда не найдено.")
                    card = found[0][1]
                    card.url = found[0][0]
                else:
                    raise sudrf.SudrfError("Нужна ссылка на карточку дела либо УИД и суд с адресом сайта.")
                self.done.emit(card, "")
            except Exception as ex:  # noqa
                self.done.emit(None, str(ex))
        from . import ui_jobs
        ui_jobs.start(work, paid=True, denied=lambda: self.done.emit(None, "Работа остановлена или недоступна."))


class _KadSearchWorker(QObject):
    done=Signal(object,object)

    def run(self,ticket):
        from .kad_search import CaseSearchResult
        from . import ui_jobs
        def emit(result):
            try:
                self.done.emit(ticket,result)
            except RuntimeError:
                pass  # dialog destroyed
        def work():
            if ticket.cancel.is_set():
                emit(CaseSearchResult("cancelled"))
                return
            try:
                result=run_owned_search(ticket)
            except Exception:
                result=CaseSearchResult("unavailable")
            emit(result)
        # Same commercial paid-operation/maintenance admission as _Fetcher.
        ui_jobs.start(work,paid=True,denied=lambda:emit(CaseSearchResult("unavailable")),
                      name="КАД: ручной поиск")


class CaseDialog(QDialog):
    def __init__(self, db, case=None, parent=None, prefill=None):
        super().__init__(parent)
        self.db = db
        self._case_id = case["id"] if case else None
        self.setWindowTitle("Карточка дела" if case else "Новое дело")
        self.site_data = {}

        self.smart = QLineEdit()
        self.smart.setPlaceholderText("Вставьте ссылку на карточку дела (или УИД, или номер дела)")
        self.smart.textChanged.connect(self._recognize)
        self.fetch_btn = QPushButton("Заполнить с сайта суда")
        self.fetch_btn.clicked.connect(self.fetch)
        sh = QHBoxLayout(); sh.setContentsMargins(0, 0, 0, 0); sh.addWidget(self.smart); sh.addWidget(self.fetch_btn)
        sw = QWidget(); sw.setLayout(sh)
        self.hint = QLabel(""); self.hint.setWordWrap(True); from . import theme as _t; self.hint.setStyleSheet(f"color: {_t.tint('#555')};")

        self.category = QComboBox(); self.category.addItems(CATEGORIES)
        self.court = QComboBox(); self.court.setEditable(True)
        self.court.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.court.setMinimumContentsLength(12)
        self.court.currentTextChanged.connect(self.court.setToolTip)
        self.court.setInsertPolicy(QComboBox.NoInsert)
        self.court.addItem(NO_COURT, None)
        from .ui_common import court_groups
        for title, courts in court_groups(db.courts()):
            for c in courts:
                self.court.addItem(c["name"], c["id"])
        self.court.setCurrentIndex(0)
        self.court.completer().setFilterMode(Qt.MatchContains)
        self.court.completer().setCompletionMode(self.court.completer().CompletionMode.PopupCompletion)
        self.number = QLineEdit()
        self.kad_controller=ManualKadSearchController()
        self.kad_worker=_KadSearchWorker(self)
        self.kad_worker.done.connect(self._kad_done)
        self._kad_ticket=None
        self._kad_form_state=None
        self._kad_timer=QTimer(self)
        self._kad_timer.setInterval(500)
        self._kad_timer.timeout.connect(self._kad_recheck)
        controller=self.kad_controller
        self.finished.connect(lambda _result:controller.cancel())
        self.destroyed.connect(lambda *_args:controller.cancel())
        self.kad_search_btn=QPushButton("Найти в КАД")
        self.kad_search_btn.setToolTip("Поиск по номеру в отдельном пространстве EGO; без сохранения дела")
        self.kad_search_btn.clicked.connect(self._kad_find)
        self.kad_search_btn.setVisible(not bool(case))
        self.uid = QLineEdit()
        self.url = QLineEdit()
        self.client = QLineEdit(); self.client.setPlaceholderText("ФИО или наименование доверителя")
        self.status = QComboBox(); self.status.setEditable(True); self.status.addItems(STATUSES)
        self.instance = QComboBox(); self.instance.addItems(INSTANCES)
        self.state = QComboBox(); self.state.addItems(CASE_STATES)
        self.judge = QLineEdit()
        self.staff = QLabel(""); self.staff.setWordWrap(True); self.staff.setVisible(False)
        self.staff.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.staff.setToolTip("Из телефонного справочника судов (вкладка «Суды» → «Телефонный справочник судов»)")
        self.parties = QPlainTextEdit(); self.parties.setFixedHeight(70)
        self.parties.setPlaceholderText("Заполняется с сайта; можно дописать предмет спора")
        self.opponent = QLineEdit()
        self.opponent.setPlaceholderText("определяется по сторонам автоматически; укажите, если ответчика на сайте нет "
                                         "(например, орган, чьи действия обжалуются)")
        self.opponent.setToolTip("Показывается в ответах бота о делах и заседаниях («Ответчик: …»)")
        self.site_info = QLabel(""); self.site_info.setWordWrap(True)
        self.site_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        from . import theme as _t; self.site_info.setStyleSheet(f"color: {_t.tint('#333')};")

        self.has_hearing = QCheckBox("назначено")
        self.hearing = QDateTimeEdit(QDateTime.currentDateTime())
        self.hearing.setDisplayFormat("dd.MM.yyyy HH:mm")
        self.hearing.setCalendarPopup(True)
        self.hearing.setEnabled(False)
        self.unknown_hearing_time = QCheckBox("Без времени")
        self.unknown_hearing_time.setToolTip("Суд не указал время; сохраняется только дата.")
        self.unknown_hearing_time.setEnabled(False)
        self.has_hearing.toggled.connect(self.hearing.setEnabled)
        self.has_hearing.toggled.connect(self.unknown_hearing_time.setEnabled)
        self.unknown_hearing_time.toggled.connect(lambda checked: self.hearing.setDisplayFormat(
            "dd.MM.yyyy" if checked else "dd.MM.yyyy HH:mm"))
        from .ui_common import FlowLayout
        hbox = FlowLayout(); hbox.setContentsMargins(0, 0, 0, 0)
        hbox.addWidget(self.has_hearing); hbox.addWidget(self.hearing)
        hbox.addWidget(self.unknown_hearing_time)
        hw = QWidget(); hw.setLayout(hbox)

        self.notes = QPlainTextEdit(); self.notes.setFixedHeight(80)
        self.folder = QLineEdit(); self.folder.setPlaceholderText("папка с материалами дела (например, в OneDrive); по умолчанию создаётся автоматически")
        fb = QPushButton("Обзор…"); fb.clicked.connect(self.browse_folder)
        ff = QPushButton("Найти"); ff.setToolTip("Найти папку дела в «Папке для дел» по номеру или фамилии доверителя")
        ff.clicked.connect(self.find_folder)
        fh = QHBoxLayout(); fh.setContentsMargins(0, 0, 0, 0); fh.addWidget(self.folder); fh.addWidget(fb); fh.addWidget(ff)
        self.folder_w = QWidget(); self.folder_w.setLayout(fh)
        # несколько папок у одного дела (например, папки по обособленным спорам банкротного дела или на разных дисках)
        self.folders_list = QListWidget(); self.folders_list.setFixedHeight(96)
        self.folders_list.setToolTip("Папки, привязанные к делу. Основная (помечена «основная») - куда скачиваются "
                                     "судебные акты и «Входящие»; по всем папкам идёт разбор и поиск.")
        self.folders_list.itemDoubleClicked.connect(lambda *_: self.open_selected_folder())
        fa = QPushButton("Добавить…"); fa.clicked.connect(self.add_folder)
        fd = QPushButton("Удалить"); fd.setProperty("class", "danger"); fd.clicked.connect(self.remove_folder)
        fp_ = QPushButton("Сделать основной"); fp_.clicked.connect(self.make_primary_folder)
        fbl = QHBoxLayout(); fbl.setContentsMargins(0, 0, 0, 0)
        fbl.addWidget(fa); fbl.addWidget(fd); fbl.addWidget(fp_); fbl.addStretch()
        fblw = QWidget(); fblw.setLayout(fbl)
        flv = QVBoxLayout(); flv.setContentsMargins(0, 0, 0, 0); flv.addWidget(self.folders_list); flv.addWidget(fblw)
        self.folders_w = QWidget(); self.folders_w.setLayout(flv)
        self.monitored = QCheckBox("Отслеживать изменения по делу"); self.monitored.setChecked(True)

        # Selectable labels may be long; preserve full values in popup/tooltip.
        for combo in (self.category, self.instance, self.state, self.status):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(12)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)
        self.court.setToolTip(self.court.currentText())
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.addRow("Быстрый ввод:", sw)
        form.addRow("", self.hint)
        form.addRow("Суд:", self.court)
        number_layout=QHBoxLayout();number_layout.setContentsMargins(0,0,0,0)
        number_layout.addWidget(self.number,1);number_layout.addWidget(self.kad_search_btn)
        number_widget=QWidget();number_widget.setLayout(number_layout)
        form.addRow("Номер дела:", number_widget)
        form.addRow("УИД:", self.uid)
        form.addRow("Ссылка на карточку:", self.url)
        form.addRow("Вид дела:", self.category)
        form.addRow("Инстанция:", self.instance)
        form.addRow("Судья:", self.judge)
        form.addRow("", self.staff)
        form.addRow("Стороны, предмет:", self.parties)
        form.addRow("Ответчик:", self.opponent)
        form.addRow("Состояние:", self.state)
        form.addRow("Ближайшее заседание:", hw)
        form.addRow("Сведения с сайта:", self.site_info)
        form.addRow("Доверитель:", self.client)
        form.addRow("Процессуальный статус:", self.status)
        form.addRow("Примечания:", self.notes)
        form.addRow("Папка дела:", self.folder_w)
        if self._case_id is not None:
            form.addRow("Все папки дела:", self.folders_w)
        else:
            self.folders_w.setVisible(False)
        form.addRow("", self.monitored)

        inner = QWidget(); inner.setLayout(form)
        scroll = QScrollArea(); scroll.setObjectName("caseContentScroll")
        scroll.setWidgetResizable(True); scroll.setWidget(inner)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Сохранить")
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        if case is not None:
            # все производства по делу (объединение по УИД и цепочке) — сразу при открытии карточки
            from PySide6.QtWidgets import QTabWidget
            self.tabs = QTabWidget()
            self.all_view = self._all_instances_tab(case["id"])
            all_short = self._all_title.replace("Все производства", "Производства") if self._all_title.startswith("Все производства") else "Сведения"
            self.tabs.setTabToolTip(self.tabs.addTab(self.all_view, all_short), self._all_title)
            self.tabs.setTabToolTip(self.tabs.addTab(scroll, "Карточка"), "Карточка (редактирование)")
            try:
                from .ui_money import MoneyPanel
                self.money_panel = MoneyPanel(db, case["id"], self)
                self.tabs.addTab(self.money_panel, "Суммы")
            except Exception:  # noqa — вкладка не должна мешать открытию карточки
                pass
            try:
                from .ui_writs import WritsPanel
                self.writs_panel = WritsPanel(db, case["id"], self)
                self.tabs.setTabToolTip(self.tabs.addTab(self.writs_panel, "Исп. листы"), "Исполнительные листы")
            except Exception:  # noqa — вкладка не должна мешать открытию карточки
                pass
            self.primary_button = QPushButton("Основная папка")
            self.primary_button.setAutoDefault(False)
            self.primary_button.setToolTip("Открыть сохранённую основную папку дела (Ctrl+O)")
            self.primary_button.setAccessibleName("Открыть основную папку дела")
            self.primary_button.setShortcut("Ctrl+O")
            self.primary_button.clicked.connect(self._open_primary_folder)
            self.tabs.setCornerWidget(self.primary_button)
            from . import theme
            if theme.current() == "courtmonitor_light":
                # Keep the corner button's top border inside the tab strip.
                self.tabs.tabBar().setStyleSheet("QTabBar::tab { min-height: 20px; }")
            lay.addWidget(self.tabs)
        else:
            lay.addWidget(scroll)
        lay.addWidget(buttons)

        self._hotkeys(buttons)
        self.fetcher = _Fetcher()
        self.fetcher.done.connect(self._fetched)
        if case:
            self._load(case)
        if prefill:
            self._prefill(prefill)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1200 if case is not None else 760, 860 if case is not None else 820)

    # ---------- горячие клавиши (F1–F12 не используются) ----------
    def _hotkeys(self, buttons):
        from . import hotkeys as HK
        save = buttons.button(QDialogButtonBox.Save)
        HK.bind(self, "Ctrl+S", self._accept); HK.hint(save, "Ctrl+S")
        HK.hint(buttons.button(QDialogButtonBox.Cancel), "Esc")
        HK.bind(self, "Ctrl+Shift+R", self.fetch); HK.hint(self.fetch_btn, "Ctrl+Shift+R")
        if hasattr(self, "tabs"):
            for i in range(min(self.tabs.count(), 9)):
                HK.bind(self, f"Ctrl+{i + 1}", lambda i=i: self.go_edit() if i == 1 else self.tabs.setCurrentIndex(i))
                title = self.tabs.tabToolTip(i) or self.tabs.tabText(i)
                self.tabs.setTabToolTip(i, HK.with_key(title, f"Ctrl+{i + 1}"))
            HK.bind(self, "Ctrl+Shift+P", self.open_parties)
            HK.bind(self, "Ctrl+Shift+X", self.make_report)
            HK.hint_tree(self, {"Стороны спора…": "Ctrl+Shift+P", "Сводный отчёт по УИД (Word)…": "Ctrl+Shift+X"})

    def go_edit(self):
        """Вкладка «Карточка (редактирование)», курсор — в поле номера дела."""
        if hasattr(self, "tabs"):
            self.tabs.setCurrentIndex(1)
        self.number.setFocus(); self.number.selectAll()

    # ---------- все инстанции ----------
    def _all_instances_tab(self, case_id):
        from PySide6.QtWidgets import QTextBrowser
        from . import dossier
        self._case_id = case_id
        d = dossier.collect(self.db, case_id)
        n = len(d["procs"])
        self._all_title = f"Все производства ({n})" if n > 1 else "Сведения по делу"
        w = QWidget(); v = QVBoxLayout(w); v.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        rep = QPushButton("Сводный отчёт по УИД (Word)…"); rep.clicked.connect(self.make_report)
        rep.setToolTip("Все сведения по всем инстанциям, общая хронология и тексты сохранённых судебных актов — в одном документе")
        parties = QPushButton("Стороны спора…"); parties.clicked.connect(self.open_parties)
        parties.setToolTip("Сведения об участниках для искового заявления (ст. 131 ГПК РФ) и форм подачи документов")
        top.addWidget(rep); top.addWidget(parties)
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            clients = QPushButton("Клиенты…"); clients.clicked.connect(self.open_clients)
            top.addWidget(clients)
        top.addStretch()
        v.addLayout(top)
        self.browser = QTextBrowser(); self.browser.setOpenLinks(False)
        from PySide6.QtGui import QTextOption, QTextTable, QTextLength
        self.browser.setLineWrapMode(QTextBrowser.WidgetWidth)
        self.browser.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.browser.anchorClicked.connect(self._open_link)
        self.browser.setHtml(dossier.to_html(d))
        # Reserve a small layout margin for Qt table borders at narrow widths.
        # Only the rendered table width changes; text and link targets stay intact.
        for table in self.browser.document().rootFrame().childFrames():
            if isinstance(table, QTextTable):
                fmt = table.format()
                fmt.setWidth(QTextLength(QTextLength.PercentageLength, 98))
                table.setFormat(fmt)
        v.addWidget(self.browser)
        return w

    def open_parties(self):
        from .ui_case_parties import PartiesWindow
        from .ui_windows import show_window
        show_window(PartiesWindow(self.db, self._case_id, self.window()), key=("parties", self._case_id))

    def open_clients(self):
        from .ui_client_directory_integration import open_case_clients
        cid = self._case_id
        if cid is not None:
            open_case_clients(self, self.db, cid, source_current=lambda: self.isVisible() and self._case_id == cid)

    def _open_link(self, url):
        from .browser import open_link
        open_link(url, self.db)        # веб-адрес — в браузере; локальный документ — но не программа и не сетевой путь

    def make_report(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QApplication, QFileDialog
        from . import dossier
        path, _ = QFileDialog.getSaveFileName(self, "Сводный отчёт по делу", str(dossier.report_path(self.db, self._case_id)),
                                              "Документ Word (*.docx)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            dossier.make_report(self.db, self._case_id, path)
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Сводный отчёт", f"Не удалось сформировать отчёт: {ex}"); return
        QApplication.restoreOverrideCursor()
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ---------- распознавание ввода ----------
    def _set_court_by_host(self, url):
        court = self.db.court_by_host(urlparse(url).netloc)
        if court:
            self.court.setCurrentIndex(self.court.findData(court["id"]))
            return True
        return False

    def _recognize(self, text):
        r = detect(text)
        if r["kind"] == "unknown":
            self.hint.setText("Не распознано. Заполните поля вручную." if text.strip() else "")
            return
        parts = []
        if r["url"] and r["platform"] == "kad":
            from . import kad_autofill as KA
            target = KA.canonical_url(r["url"])
            self._kad_expected_number = None
            self._kad_numeric_intent = None
            self.url.setText(target or r["url"])
            if not target:
                self.hint.setText("Вставьте официальный адрес карточки КАД вида https://kad.arbitr.ru/Card/…")
                return
            self.hint.setText("Распознана карточка КАД.")
            return self.fetch()
        if r["url"]:
            self.url.setText(r["url"]); parts.append("ссылка")
            if self._set_court_by_host(r["url"]):
                parts.append("суд определён по адресу сайта")
        if r["uid"]:
            self.uid.setText(r["uid"]); parts.append("УИД")
        if r["number"] and r["platform"] == "kad":
            self.number.setText(r["number"])
            # Quick input by number is an explicit new request, even if an old URL
            # still occupies the form. Preserve the URL until a result is confirmed.
            self._kad_numeric_intent = (r["number"], self.url.text())
            self.category.setCurrentText("Арбитражное дело (АПК РФ)")
            self.hint.setText("Номер дела КАД распознан. Нажмите «Найти в КАД» или «Заполнить с сайта суда».")
            return
        if r["number"] and r["platform"] in ("vsrf", "ksrf"):
            self.number.setText(r["number"]); parts.append("номер производства в " + ("Верховном Суде РФ" if r["platform"] == "vsrf"
                                                                                    else "Конституционном Суде РФ"))
            court = next((c for c in self.db.courts() if c["platform"] == r["platform"]), None)
            if court:
                self.court.setCurrentIndex(self.court.findData(court["id"]))
            self.instance.setCurrentText("Верховный Суд РФ" if r["platform"] == "vsrf" else "Конституционный Суд РФ")
            self.hint.setText("Распознано: " + ", ".join(parts) + ".")
            return self.fetch()
        if r["number"]:
            self.number.setText(r["number"]); parts.append("номер дела")
            n = r["number"].lower()
            if n.startswith(("3/", "4/")):
                self.category.setCurrentText("Материал по УПК РФ")
            elif n.startswith(("1-", "01-", "7у")):
                self.category.setCurrentText("Уголовное дело (УПК РФ)")
            elif "а-" in n or "a-" in n or n.startswith("8а"):
                self.category.setCurrentText("Административное дело (КАС РФ)")
            elif n.startswith(("5-", "05-", "12-")):
                self.category.setCurrentText("Дело об административном правонарушении (КоАП РФ)")
            if n.startswith(("33-", "33а")):
                self.instance.setCurrentText("Апелляция")
            elif n.startswith(("8г", "8а", "7у", "88-")):
                self.instance.setCurrentText("Кассация")
        self.hint.setText("Распознано: " + ", ".join(parts) + ".")
        if r["url"]:
            self.fetch()   # по ссылке сведения загружаются сразу

    # ---------- ручной поиск по номеру КАД ----------
    def _kad_allowed(self):
        try:
            from . import license as LIC, maintenance
            return not LIC.COMMERCIAL_BUILD or (LIC.background_allowed(self.db) and not maintenance.pending(self.db))
        except Exception:
            return False

    def _kad_form(self):
        return (self.number.text(),self.url.text(),self.uid.text(),self.court.currentData(),
                self.court.currentText(),self.category.currentText(),self.instance.currentText())

    def _kad_recheck(self):
        if self._kad_ticket is not None and (not self._kad_allowed() or not self.isVisible()
                                              or self._kad_form()!=self._kad_form_state):
            self.kad_controller.cancel()
            self._kad_timer.stop()
            self.hint.setText("Поиск отменён: доступ или реквизиты изменились.")

    def showEvent(self, event):
        super().showEvent(event)
        queued = getattr(self, "_kad_prefill_state", None)
        self._kad_prefill_state = None
        if queued and queued == self._kad_form():
            self.fetch()
        queued = getattr(self, "_remote_prefill_state", None)
        self._remote_prefill_state = None
        if queued and queued == self._kad_form():
            self.fetch()

    def hideEvent(self,event):
        # A hard licence lock hides owned modeless windows before draining.
        # Cancel only this task, never close a human-controlled browser tab.
        if getattr(self,"_kad_ticket",None) is not None:
            self.kad_controller.cancel()
            self._kad_timer.stop()
        self._kad_fetch_state = None
        self._remote_fetch_state = None
        super().hideEvent(event)

    def _kad_find(self):
        if self._case_id is not None or self._kad_ticket is not None or not self.isVisible():
            return
        if not self._kad_allowed():
            self.hint.setText("Поиск недоступен: проверьте лицензию или дождитесь завершения обслуживания.")
            return
        from .kad_search import parse_query
        query = parse_query(self.number.text())
        intent = getattr(self, "_kad_numeric_intent", None)
        explicit = query is not None and intent == (query.number, self.url.text())
        if ((self.url.text().strip() or self.uid.text().strip()) and not explicit) or not self.fetch_btn.isEnabled():
            self.hint.setText("Для поиска по номеру откройте новую карточку без ссылки или УИД.")
            return
        ticket=self.kad_controller.begin(self.number.text())
        if ticket is None:
            self.hint.setText("Укажите номер арбитражного дела, например А50-5568/2008.")
            return
        self._kad_ticket=ticket
        self._kad_form_state=self._kad_form()
        self.kad_search_btn.setEnabled(False)
        self._kad_timer.start()
        self.hint.setText("Ищу в публичной картотеке КАД в отдельном пространстве EGO…")
        try:
            self.kad_worker.run(ticket)
        except Exception:
            self.kad_controller.cancel()
            self._kad_ticket=None
            self._kad_form_state=None
            self._kad_timer.stop()
            self.kad_search_btn.setEnabled(True)
            self.hint.setText("Не удалось начать ручной поиск.")

    def _kad_done(self,ticket,result):
        if ticket is not self._kad_ticket:
            return
        self._kad_timer.stop()
        if not self._kad_allowed() or not self.isVisible() or self._kad_form()!=self._kad_form_state:
            self.kad_controller.cancel()
        review=self.kad_controller.complete(ticket,result,self.number.text())
        if review.status=="confirm":
            match=review.match
            answer=QMessageBox.question(self,"Карточка найдена в КАД",
                f"Номер: {match.number}\n{match.url}\n\n"
                "Вставить этот номер и ссылку в форму? Суд и вид дела проверьте отдельно.",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)
            # The nested confirmation event loop can observe revocation/hide
            # or changed form state; recheck before applying any result.
            if (answer==QMessageBox.Yes and self._kad_allowed() and self.isVisible()
                    and self._kad_form()==self._kad_form_state):
                fields=self.kad_controller.confirm(ticket,self.number.text())
                if fields:
                    self.number.setText(fields["number"])
                    self.url.setText(fields["url"])
                    self._kad_expected_number = (fields["url"], fields["number"])
                    self._kad_numeric_intent = None
                    self.hint.setText("Номер и ссылка подтверждены. Загружаю сведения карточки КАД…")
                    self._kad_ticket=None;self._kad_form_state=None
                    self.kad_search_btn.setEnabled(True)
                    self.fetch()
                    return
            self.kad_controller.reject(ticket)
            self.hint.setText("Привязка не выполнена.")
        else:
            hints={
                "stale":"Результат устарел: реквизиты изменены либо поиск отменён.",
                "ambiguous":"Несколько совпадений; автоматическая привязка невозможна.",
                "manual_required":"КАД требует действий пользователя. Проверьте отдельное пространство EGO.",
                "unavailable":"Не удалось надёжно выполнить поиск в отдельном пространстве EGO.",
                "cancelled":"Поиск отменён.",
            }
            self.hint.setText(hints.get(review.status,"Результат не подтверждён. Это не означает, что дела нет."))
        self._kad_ticket=None;self._kad_form_state=None
        self.kad_search_btn.setEnabled(True)

    # ---------- загрузка с сайта ----------
    def fetch(self):
        from . import sudrf
        if not self.fetch_btn.isEnabled() or self._kad_ticket is not None:
            return
        url = self.url.text().strip() or (self.smart.text().strip() if self.smart.text().startswith("http") else "")
        url = sudrf.canonical_card_url(url) or url
        court_id = self.court.currentData()
        court = self.db.court(court_id) if court_id else None
        uid = K.normalize_uid(self.uid.text())
        from .kad_search import parse_query
        from . import kad_autofill as KA
        query = parse_query(self.number.text())
        intent = getattr(self, "_kad_numeric_intent", None)
        if query is not None and (not url or intent == (query.number, self.url.text())):
            return self._kad_find()
        self._kad_numeric_intent = None
        self._kad_fetch_state = None
        self._remote_fetch_state = None
        from . import license as LIC
        is_kad = KA.is_kad_input(url)
        if is_kad:
            if not self._kad_allowed() or not self.isVisible():
                self.hint.setText("Загрузка КАД сейчас недоступна.")
                return
            self._kad_fetch_state = self._kad_form()
        high_number = False
        if court and court["platform"] in ("vsrf", "ksrf"):
            from . import highcourt_search as HS
            high_number = HS.number_matches(court["platform"], self.number.text())
        if not url and not (uid and court) and not high_number:
            self.hint.setText("Для загрузки с сайта вставьте ссылку на карточку дела либо укажите УИД и выберите суд. "
                              "Для ВС РФ и КС РФ можно указать точный номер.")
            return
        if not is_kad and LIC.COMMERCIAL_BUILD:
            if not self._kad_allowed() or not self.isVisible():
                self.hint.setText("Загрузка карточки сейчас недоступна.")
                return
            self._remote_fetch_state = self._kad_form()
        from .gas import port_of
        port = port_of(self.db)
        # Recheck at dispatch; the worker independently admits its paid operation.
        if is_kad and (not self._kad_allowed() or not self.isVisible()
                       or self._kad_fetch_state != self._kad_form()):
            self._kad_fetch_state = None
            self.hint.setText("Загрузка КАД сейчас недоступна.")
            return
        if not is_kad and LIC.COMMERCIAL_BUILD and (not self._kad_allowed() or not self.isVisible()
                                                    or self._remote_fetch_state != self._kad_form()):
            self._remote_fetch_state = None
            self.hint.setText("Загрузка карточки сейчас недоступна.")
            return
        self.fetch_btn.setEnabled(False)
        self.hint.setText("Загружаю карточку дела с сайта суда…")
        self.fetcher.run(url, court, uid, self.category.currentText(), self.number.text().strip(), port)

    def _fetched(self, card, err, prefilled=False):
        self.fetch_btn.setEnabled(True)
        from . import kad, kad_autofill as KA
        pending = getattr(self, "_kad_fetch_state", None)
        self._kad_fetch_state = None
        remote_pending = getattr(self, "_remote_fetch_state", None)
        self._remote_fetch_state = None
        if isinstance(card, kad.ArbCard):
            if not pending or pending != self._kad_form() or not self._kad_allowed() or not self.isVisible():
                self.hint.setText("Результат КАД устарел или доступ отозван.")
                return
            return self._fetched_kad(card)
        if card is not None and KA.is_kad_input(self.url.text().strip()):
            self.hint.setText("Результат устарел: сейчас выбрана карточка КАД.")
            return
        if card is None:
            self.hint.setText(f"Не удалось загрузить с сайта: {err} Поля можно заполнить вручную.")
            return
        from . import license as LIC
        if not LIC.COMMERCIAL_BUILD:
            return self._apply_remote_fields(card)
        request_form = self._kad_form()
        if (not self._kad_allowed() or
                (not prefilled and (not remote_pending or remote_pending != request_form or not self.isVisible()))):
            self.hint.setText("Результат загрузки устарел или доступ отозван.")
            return
        # Resolve the known court read-only, before admitting any form/catalogue
        # mutation. A verified high-court prefill is intentionally applied before show.
        import sqlite3
        try:
            known_court = self.db.court_by_host(urlparse(card.url).netloc)
            with LIC.paid_operation(self.db):
                if request_form != self._kad_form() or (not prefilled and not self.isVisible()):
                    self.hint.setText("Результат загрузки устарел или доступ отозван.")
                    return
                self._remote_autofilled = True
                self._apply_remote_fields(card, lookup_done=True, known_court=known_court)
        except (LIC.LicenseDenied, sqlite3.Error):
            self.hint.setText("Результат загрузки устарел или доступ отозван.")

    def _apply_remote_fields(self, card, *, lookup_done=False, known_court=None):
        from .monitor import HEARING_RE
        self.url.setText(card.url)
        if lookup_done:
            matched = bool(known_court)
            if matched:
                self.court.setCurrentIndex(self.court.findData(known_court["id"]))
        else:
            matched = self._set_court_by_host(card.url)
        if not matched:
            court = self.db.ensure_court(card.url, card)
            if court:
                self.court.addItem(court["name"], court["id"])
                self.court.setCurrentIndex(self.court.findData(court["id"]))
                self.new_court_note = (f" Суд «{court['name']}» ({court['region']}) добавлен в справочник автоматически.")
        self.number.setText(card.number)
        if card.uid:
            self.uid.setText(K.normalize_uid(card.uid))
        kind, inst = K.classify_title(card.title)
        if kind:
            self.category.setCurrentText(K.KINDS[kind])
        if card.instance:
            self.instance.setCurrentText(card.instance)
        elif inst:
            self.instance.setCurrentText(K.INSTANCES[inst])
        if card.info.get("Судья"):
            self.judge.setText(card.info["Судья"])
        if card.parties:
            self.parties.setPlainText("; ".join(f"{a.capitalize()}: {b}" for a, b in card.parties))
        now = datetime.now()
        fut = [HS.event_slot(e.date, e.time) for e in card.events if HEARING_RE.search(e.name)]
        fut = [slot for slot in fut if HS.pending(slot, now)]
        if fut:
            self._set_hearing_slot(min(fut, key=HS.order))
        from .monitor import case_result
        res, res_date = case_result(card)
        if res or card.info.get("Дата рассмотрения"):
            self.state.setCurrentText("Рассмотрено")
        elif card.events and "приостановлен" in (card.events[-1].result + card.events[-1].basis).lower():
            self.state.setCurrentText("Приостановлено")
        self.site_data = {k: v for k, v in {
            "fi_number": card.lower("Номер дела в первой инстанции"),
            "fi_court": card.lower("Суд (судебный участок) первой инстанции"),
            "entry_date": card.info.get("Дата поступления"),
            "decision_date": res_date,
            "result": res,
            "judge": card.info.get("Судья")}.items() if v}
        self.site_info.setText("; ".join(x for x in (
            f"поступило {card.info.get('Дата поступления')}" if card.info.get("Дата поступления") else "",
            f"рассмотрено {res_date}" if res_date else "", f"результат: {res}" if res else "") if x) or "—")
        last = card.events[-1] if card.events else None
        self.hint.setText(f"Загружено с сайта: {card.title}, дело № {card.number}; событий в движении: {len(card.events)}"
                          + (f"; последнее — {last.date} {last.name}" if last else "")
                          + "." + getattr(self, "new_court_note", "")
                          + " Проверьте сведения и укажите доверителя и процессуальный статус.")
        if not self.client.text().strip():
            self.client.setFocus()

    def _fetched_kad(self, card):
        from . import kad, kad_autofill as KA
        requested = self.url.text().strip()
        request_form = self._kad_form()
        previous = KA.canonical_url(getattr(self, "_kad_autofill_url", ""))
        selected = self.db.court(self.court.currentData()) if self.court.currentData() else None
        selected_court = (selected["name"] if selected and selected["platform"] == "kad"
                          and (not previous or previous == KA.canonical_url(requested)) else "")
        selected_stage = self.instance.currentText()
        expected = getattr(self, "_kad_expected_number", None)
        expected_number = expected[1] if expected and KA.canonical_url(expected[0]) == KA.canonical_url(requested) else ""
        try:
            fields = KA.form_fields(requested, card, selected_stage=selected_stage,
                                    selected_court=selected_court, expected_number=expected_number)
        except kad.KadError as ex:
            self.hint.setText(str(ex))
            return
        # All identity checks precede any form changes or court catalogue writes.
        original = self.db.case(self._case_id) if self._case_id is not None else None
        same = previous == fields.url or (original is not None and
                KA.canonical_url(original["url"]) == fields.url and original["number"] == fields.number)
        same_proceeding = (same and bool(fields.instance and fields.court) and selected_stage == fields.instance and
                           KA._court_key(selected_court) == KA._court_key(fields.court))
        # The background reader may have finished under an older lease.
        # Admit the new GUI/court-catalog transaction after all pure identity checks.
        from . import license as LIC
        import sqlite3
        try:
            with LIC.paid_operation(self.db):
                if not self.isVisible() or request_form != self._kad_form():
                    self.hint.setText("Результат КАД устарел или доступ отозван.")
                    return
                self._apply_kad_fields(fields, same, same_proceeding)
        except (LIC.LicenseDenied, sqlite3.Error):
            self.hint.setText("Результат КАД устарел или доступ отозван.")

    def _apply_kad_fields(self, fields, same, same_proceeding):
        from . import kad_autofill as KA
        if self.category.findText(KA.CATEGORY) < 0:
            self.category.addItem(KA.CATEGORY)
        self.category.setCurrentText(KA.CATEGORY)
        self.url.setText(fields.url)
        self.number.setText(fields.number)
        self.uid.clear()  # a KAD card UUID is not a ГАС УИД
        court = None
        if fields.court:
            import sqlite3
            try:
                court = self.db.ensure_arb_court(fields.court)
            except sqlite3.Error:
                # A catalogue conflict cannot be treated as confirmation of some
                # unrelated court. Keep the remaining verified form fields.
                pass
        if court:
            idx = self.court.findData(court["id"])
            if idx < 0:
                self.court.addItem(court["name"], court["id"])
                idx = self.court.findData(court["id"])
            self.court.setCurrentIndex(idx)
        else:
            self.court.setCurrentIndex(0)
        if fields.instance:
            self.instance.setCurrentText(fields.instance)
        else:
            self.instance.setCurrentIndex(-1)
        if fields.judge or not same_proceeding:
            self.judge.setText(fields.judge)
        if fields.parties or not same:
            self.parties.setPlainText(fields.parties)
        if not same_proceeding:
            self.has_hearing.setChecked(False)
        if fields.next_hearing:
            self._set_hearing_slot(fields.next_hearing)
        self.site_data = {"entry_date": fields.entry_date} if fields.entry_date else {}
        self.site_info.setTextFormat(Qt.PlainText)
        self.site_info.setText(fields.summary or "—")
        self._kad_autofill_url = fields.url
        suffix = "" if court and fields.instance else " Суд или инстанцию необходимо уточнить вручную."
        if fields.partial:
            suffix += " Хронология получена не полностью."
        self.hint.setText(f"Загружена карточка КАД: дело № {fields.number}." + suffix +
                          " Проверьте сведения и сохраните дело вручную.")
        if not self.client.text().strip():
            self.client.setFocus()

    # ---------- папка дела ----------
    def _show_staff(self, c):
        """Контакты суда и аппарата судьи по делу (телефонный справочник судов)."""
        try:
            from . import phonebook as PB
            info = PB.case_contacts(self.db, c)
        except Exception:  # noqa
            info = None
        if not info:
            self.staff.setVisible(False)
            return
        lines = []
        for e in info["staff"]:
            lines.append(" — ".join(x for x in (e.get("position"), e.get("name"), e.get("phone"),
                                                ("каб. " + e["room"]) if e.get("room") else "") if x))
        if info["phones"]:
            lines.append("Суд: " + ", ".join(info["phones"]) + (f" · {info['email']}" if info.get("email") else ""))
        self.staff.setText("\n".join(lines) + (f"\n(справочник от {info['updated']})" if info.get("updated") else ""))
        self.staff.setVisible(True)

    def browse_folder(self):
        from PySide6.QtWidgets import QFileDialog
        from .paths import cases_root, CasesRootUnavailable
        try:
            start = self.folder.text() or str(cases_root())
        except CasesRootUnavailable as ex:
            QMessageBox.warning(self, "Папка дела", str(ex))
            return
        d = QFileDialog.getExistingDirectory(self, "Папка дела", start)
        if d:
            self.folder.setText(d)

    def _reload_folders(self):
        """Обновить список всех папок дела из базы (основная - первой, помечена)."""
        self._primary_path = None
        if hasattr(self, "primary_button"):
            self.primary_button.setEnabled(False)
        self.folders_list.clear()
        if self._case_id is None:
            return
        primary = None
        for r in self.db.case_folders(self._case_id):
            label = r["path"] + ("   - основная" if r["is_primary"] else "")
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, r["path"])
            self.folders_list.addItem(it)
            if r["is_primary"]:
                primary = r["path"]
        # поле «Папка дела» показывает основную папку
        self.folder.setText(primary or "")
        if primary and primary.strip() and hasattr(self, "primary_button"):
            self._primary_path = primary
            self.primary_button.setEnabled(True)

    def _open_primary_folder(self):
        from pathlib import Path
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        path = self._primary_path
        if not path:
            return
        try:
            if Path(path).is_absolute() and Path(path).is_dir():
                if QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                    return
        except (OSError, ValueError):
            pass
        QMessageBox.warning(self, "Основная папка", "Не удалось открыть папку. Проверьте путь и доступ к ней.")

    def _selected_folder(self):
        it = self.folders_list.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    def open_selected_folder(self):
        path = self._selected_folder()
        if path:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def add_folder(self):
        """Привязать к делу ещё одну папку (первая становится основной)."""
        from PySide6.QtWidgets import QFileDialog
        from .paths import cases_root, CasesRootUnavailable
        if self._case_id is None:
            return
        try:
            start = self.folder.text() or str(cases_root())
        except CasesRootUnavailable as ex:
            QMessageBox.warning(self, "Папка дела", str(ex))
            return
        d = QFileDialog.getExistingDirectory(self, "Добавить папку дела", start)
        if not d:
            return
        self.db.add_case_folder(self._case_id, d)
        self._reload_folders()

    def remove_folder(self):
        path = self._selected_folder()
        if not path or self._case_id is None:
            return
        if QMessageBox.question(self, "Отвязать папку", f"Отвязать папку от дела?\n\n{path}\n\n"
                                "(папка и файлы на диске не удаляются)") != QMessageBox.Yes:
            return
        self.db.remove_case_folder(self._case_id, path)
        self._reload_folders()

    def make_primary_folder(self):
        path = self._selected_folder()
        if not path or self._case_id is None:
            return
        self.db.set_primary_folder(self._case_id, path)
        self._reload_folders()

    def find_folder(self):
        """Папка дела: поиск там, где лежат папки других дел, — по доверителю, ответчику, номеру, году, инстанции."""
        from . import folders as F
        cid = getattr(self, "_case_id", None)
        c = {"id": cid, "number": self.number.text(), "client": self.client.text(), "uid": self.uid.text(),
             "opponent": self.opponent.text(), "parties": self.parties.toPlainText(),
             "instance": self.instance.currentText(), "court_name": self.court.currentText(), "folder": ""}
        s = F.suggest(self.db, c)
        if s:
            self.folder.setText(s["path"])
            self.hint.setText(f"Найдена папка ({'уверенно' if s['strong'] else 'проверьте'}: {s['why']}): {s['path']}")
        else:
            self.hint.setText("Подходящая папка не найдена (поиск — там, где лежат папки других дел, по фамилии "
                              "доверителя); укажите её кнопкой «Обзор…».")

    # ---------- загрузка и сохранение ----------
    def _prefill(self, p):
        if p.get("category"):
            self.category.setCurrentText(p["category"])
        idx = self.court.findData(p.get("court_id"))
        if idx >= 0:
            self.court.setCurrentIndex(idx)
        self.number.setText(p.get("number", ""))
        self.url.setText(p.get("url", ""))
        self.parties.setPlainText(p.get("parties", ""))
        if p.get("instance"):
            self.instance.setCurrentText(p["instance"])
        if p.get("client"):
            self.client.setText(p["client"])
        verified = p.get("verified_highcourt_card")
        if verified is not None:
            # Карточка уже загружена и подтверждена в отдельном диалоге; повторно сеть не вызываем.
            self._verified_highcourt = (p["court_id"], verified.number, verified.url)
            self._remote_prefilled_from_search = True
            self._fetched(verified, "", prefilled=True)
        elif p.get("url"):
            from . import kad_autofill as KA
            if KA.is_kad_input(p["url"]):
                # Search-prefilled public KAD data needs paid save admission even
                # when the subsequent card fetch has not returned yet.
                self._kad_prefilled_from_search = True
                if not self.isVisible():
                    # Batch prefill is constructed before show; no background paid
                    # fetch until the owned dialog is visible.
                    self._kad_prefill_state = self._kad_form()
                else:
                    self.fetch()
            else:
                self._remote_prefilled_from_search = True
                from . import license as LIC
                if LIC.COMMERCIAL_BUILD and not self.isVisible():
                    self._remote_prefill_state = self._kad_form()
                else:
                    self.fetch()
        else:
            # This constructor prefill is supplied by the search-result callback;
            # a manual/local case is constructed without prefill.
            self._remote_prefilled_from_search = True

    def _load(self, c):
        self.category.setCurrentText(c["category"] or CATEGORIES[0])
        idx = self.court.findData(c["court_id"])
        if idx >= 0:
            self.court.setCurrentIndex(idx)
        self.number.setText(c["number"] or "")
        self.uid.setText(c["uid"] or "")
        self.url.setText(c["url"] or "")
        self.client.setText(c["client"] or "")
        self.status.setCurrentText(c["status"] or "")
        self.instance.setCurrentText(c["instance"] or INSTANCES[0])
        self.state.setCurrentText(c["state"] or CASE_STATES[0])
        self.judge.setText(c["judge"] or "" if "judge" in c.keys() else "")
        self._show_staff(c)
        self.parties.setPlainText(c["parties"] or "")
        from .display import defendant
        self.opponent.setText(c["opponent"] or "")
        auto = defendant(c["parties"])
        if auto:
            self.opponent.setPlaceholderText(f"по сторонам: {auto} (оставьте пустым, чтобы использовать это)")
        self._show_site_info(c)
        if c["next_hearing"]:
            self._set_hearing_slot(c["next_hearing"])
        self.notes.setPlainText(c["notes"] or "")
        self.folder.setText((c["folder"] if "folder" in c.keys() else "") or "")
        self._reload_folders()
        self.monitored.setChecked(bool(c["monitored"]))

    def _set_hearing_slot(self, value):
        parsed = HS.parse_slot(value)
        if parsed:
            dt, unknown = parsed
            self.has_hearing.setChecked(True)
            self.unknown_hearing_time.setChecked(unknown)
            self.hearing.setDateTime(QDateTime.fromString(
                dt.strftime("%Y-%m-%d %H:%M"), DT_FMT))

    def _show_site_info(self, c):
        from html import escape as h
        parts = []
        if c["entry_date"]:
            parts.append(f"поступило {h(c['entry_date'])}")
        if c["decision_date"]:
            parts.append(f"рассмотрено {h(c['decision_date'])}")
        if c["result"]:
            parts.append(f"результат: <b>{h(c['result'])}</b>")
        st = c["check_status"] or ""
        if st in ("error", "partial"):
            from . import theme as _t
            parts.append(f"<span style='color:{_t.tint('#B00000')}'><b>сбой последней проверки</b>: "
                         f"{h(c['check_error'] or '')}"
                         + (f" (последняя полная проверка {h(c['last_ok'])})" if c["last_ok"] else "") + "</span>")
        elif c["last_ok"]:
            parts.append(f"последняя полная проверка {h(c['last_ok'])}")
        self.site_info.setText("; ".join(parts) or "—")

    def _accept(self):
        from contextlib import nullcontext
        from . import license as LIC
        import sqlite3
        # A normal local edit or manually entered case is not a paid remote operation.
        remote_kad = LIC.COMMERCIAL_BUILD and bool(getattr(self, "_kad_autofill_url", "")
                                                  or getattr(self, "_kad_expected_number", None)
                                                  or getattr(self, "_kad_prefilled_from_search", False))
        remote_paid = remote_kad or (LIC.COMMERCIAL_BUILD and bool(
            getattr(self, "_remote_autofilled", False) or getattr(self, "_remote_prefilled_from_search", False)))
        denied_message = ("Сохранение результата КАД недоступно: проверьте лицензию." if remote_kad else
                          "Сохранение загруженной карточки недоступно: проверьте лицензию.")
        def admission():
            return LIC.paid_operation(self.db) if remote_paid else nullcontext()
        if remote_paid and not self._kad_allowed():
            self.hint.setText(denied_message)
            return
        try:
            self._accept_fields(admission)
        except (LIC.LicenseDenied, sqlite3.Error):
            if not remote_paid:
                raise
            self.hint.setText(denied_message)

    def _accept_fields(self, admission):
        from . import sudrf
        url = self.url.text().strip()
        url = sudrf.canonical_card_url(url) or url
        court_id = self.court.currentData()
        if court_id is None:
            idx = self.court.findText(self.court.currentText())
            court_id = self.court.itemData(idx) if idx > 0 else None
        if court_id is None and url.startswith("http"):
            if not self._set_court_by_host(url):
                with admission():
                    court = self.db.ensure_court(url)
                if court:
                    self.court.addItem(court["name"], court["id"])
                    self.court.setCurrentIndex(self.court.findData(court["id"]))
            court_id = self.court.currentData()
        if court_id is None:
            QMessageBox.warning(self, "Проверьте данные", "Суд не определён. Вставьте ссылку на карточку дела на сайте суда "
                                "(суд будет добавлен автоматически) или выберите суд из списка.")
            return
        if not (self.number.text().strip() or self.uid.text().strip() or url):
            QMessageBox.warning(self, "Проверьте данные", "Укажите номер дела, УИД или ссылку на карточку дела.")
            return
        verified = getattr(self, "_verified_highcourt", None)
        if verified is not None:
            # Изменившиеся реквизиты нельзя сохранить под видом подтверждённой поиском карточки.
            if (court_id, self.number.text().strip(), url) != verified:
                QMessageBox.warning(self, "Выбор изменён", "Суд, номер или ссылка отличаются от подтверждённой карточки. "
                                    "Закройте окно и выполните новый поиск.")
                return
            from . import highcourt_search as HS
            from . import highcourts as HC
            if HS.existing_duplicate(self.db, HC.platform_of(url), verified[1], url, self._case_id):
                QMessageBox.warning(self, "Карточка уже существует", "Производство (обращение) уже есть в реестре.")
                return
        if url.startswith("http"):
            court = self.db.court(court_id)
            host = urlparse(url).netloc
            if not court["url"] and host.endswith("sudrf.ru"):
                with admission():
                    self.db.update_court(court["id"], url=f"https://{host}", platform="sudrf")
        data = dict({
            "category": self.category.currentText(),
            "court_id": court_id,
            "number": self.number.text().strip(),
            "uid": K.normalize_uid(self.uid.text()),
            "url": url,
            "client": self.client.text().strip(),
            "status": self.status.currentText().strip(),
            "instance": self.instance.currentText(),
            "state": self.state.currentText(),
            "parties": self.parties.toPlainText().strip(),
            "next_hearing": self.hearing.dateTime().toString("yyyy-MM-dd" if self.unknown_hearing_time.isChecked() else DT_FMT) if self.has_hearing.isChecked() else None,
            "notes": self.notes.toPlainText().strip(),
            "monitored": 1 if self.monitored.isChecked() else 0,
            "folder": self.folder.text().strip() or None,
            "opponent": self.opponent.text().strip() or None,
        }, **{k: v for k, v in self.site_data.items() if k != "judge"}, judge=self.judge.text().strip() or None)
        # Modeless on_accept callbacks execute synchronously on the GUI thread.
        # Fresh admission therefore covers the actual save_case commit as well.
        with admission():
            self.result_data = data
            self.accept()
