"""Главное окно программы."""
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from contextlib import contextmanager
from PySide6.QtCore import QDateTime, Qt, QUrl, QSignalBlocker
from PySide6.QtGui import QAction, QBrush, QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolBar, QVBoxLayout, QWidget, QDialog, QFormLayout, QDialogButtonBox,
)

from . import __version__
from . import blocks
from . import hearing_slots as HS
from .constants import CATEGORIES, PLATFORMS
from .paths import app_dir
from .product_scope import display_name
from .ui_windows import show_window
from .service import Service, setting
# диалоги (карточка дела, поиск, события), выгрузка, вкладки «Настройки», «ГАС», «Мосгорсуд», «Суды» и их библиотеки
# загружаются при первом открытии (план 7.2 п. 1, Н1, Н15; список запретов при запуске - tests/test_w4a_window_imports.py)

DT_FMT = "yyyy-MM-dd HH:mm"      # формат даты заседания в базе; тот же, что ui_case_dialog.DT_FMT (проверяет тест W4-A)

def _deadline_caption(date_text, days):
    if not date_text:
        return ""
    if days is not None and days < 0:
        return f"! Просрочено: {date_text}"
    if days == 0:
        return f"! Сегодня: {date_text}"
    return f"Срок: {date_text}"


# (ключ, заголовок, показывать по умолчанию, ширина)
COLUMNS = [
    ("hearing", "Заседание", True, 150),
    ("client", "Доверитель", True, 150),
    ("sides", "Стороны", True, 200),
    ("instance", "Инстанция", True, 115),
    ("court", "Суд", True, 210),
    ("number", "Номер дела", True, 150),
    ("uid", "УИД", True, 190),
    ("category", "Вид", True, 50),
    ("status", "Статус", True, 90),
    ("state", "Состояние", True, 105),
    ("judge", "Судья", False, 160),
    ("parties", "Стороны (полностью)", False, 280),
    ("notes", "Примечания", False, 200),
    ("checked", "Проверено", True, 115),
    # добавлены в 0.12.0 (в конце списка — чтобы сохранённый порядок столбцов пользователя не сбился)
    ("entry", "Поступило", True, 80),
    ("decided", "Рассмотрено", True, 85),
    ("result", "Результат", True, 220),
    ("opponent", "Ответчик", False, 160),
    ("check", "Проверка", True, 70),
    # добавлено в 0.14.0
    ("deadline", "Ближайший срок", True, 130),
    # добавлено в 0.27.0
    ("groups", "Группы", False, 150),
    # добавлено в 0.32.0
    ("plan", "План", True, 55),
    ("writ", "Исп. лист", True, 120),
    # добавлено в 0.44.0
    ("awarded", "Взыскано, ₽", True, 105),
    ("planned", "Заявлено к взысканию, ₽", True, 125),
    # добавлено в 0.46.0
    ("received", "Получено, ₽", True, 105),
    # добавлено в 0.46.1
    ("remaining", "Осталось получить, ₽", True, 125),
]


def toolbar_labels_on(db):
    """Показывать ли подписи рядом со значками кнопок на панели действий.
    По умолчанию да - вид как раньше; режим «только значки» включается в настройках
    (Внешний вид). Смысл кнопки при этом сохраняется во всплывающей подсказке."""
    try:
        return (db.get_setting("toolbar_labels", "1") or "1") != "0"
    except Exception:  # noqa
        return True


def _style_toolbar(tb, db):
    """Единый вид панели действий: значки 16 px; подписи рядом со значком - по настройке."""
    from PySide6.QtCore import QSize
    tb.setIconSize(QSize(16, 16))
    tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if toolbar_labels_on(db) else Qt.ToolButtonIconOnly)


GROUP_MODES = [("none", "Без группировки"), ("client", "По доверителям"), ("group", "По группам дел")]
GROUP_ROLE = Qt.UserRole + 1      # ключ группы в строке-заголовке группы
REGISTRY_IDENTITY_ROLE = Qt.UserRole + 2  # локальная идентичность выбранного дела


@contextmanager
def _registry_table_update(table):
    """Suppress intermediate repaint/selection events, restoring prior state."""
    previous_updates = table.updatesEnabled()
    blocker = QSignalBlocker(table)
    try:
        table.setUpdatesEnabled(False)
        yield
    finally:
        try:
            table.setUpdatesEnabled(previous_updates)
        finally:
            blocker.unblock()


def _registry_case_identity(case):
    # Row IDs may be reused after deletion. Require the exact old local identity;
    # a changed identity safely clears selection rather than selecting another case.
    keys = case.keys()
    if "created_at" not in keys or not case["created_at"]:
        return None
    return [case[k] if k in keys else None for k in ("id", "created_at", "number", "uid", "url")]


def _registry_matches_text(case, groups_of, text):
    """Match the normalized filter; avoid materializing fields for a blank filter."""
    if not text:
        return True
    hay = " ".join([str(case[k] or "") for k in ("client", "number", "uid", "court_name", "parties", "notes",
                                                  "result", "opponent")] + [g for _i, g in groups_of.get(case["id"], [])]).lower()
    return text in hay

STATE_FILTERS = [
    ("active", "Все, кроме архива"),
    ("control", "Требуют контроля (без рассмотренных, завершённых, архива)"),
    ("В производстве", "В производстве"),
    ("Приостановлено", "Приостановлено"),
    ("Рассмотрено", "Рассмотрено"),
    ("Передано по подсудности", "Передано по подсудности"),
    ("Обжалуется", "Обжалуется"),
    ("Завершено", "Завершено"),
    ("Архив", "Архив"),
    ("failed", "Сбои проверки"),
    ("all", "Все дела"),
]

SORTS = [
    ("chain", "По цепочкам и заседаниям", None, None),
    ("old", "По дате поступления: сначала старые", "entry", Qt.AscendingOrder),
    ("new", "По дате поступления: сначала новые", "entry", Qt.DescendingOrder),
    ("dec_old", "По дате рассмотрения: сначала давние", "decided", Qt.AscendingOrder),
    ("dec_new", "По дате рассмотрения: сначала недавние", "decided", Qt.DescendingOrder),
]


def date_key(s, empty="9999"):
    """«16.01.2026» -> «2026-01-16» (для сортировки); пустые даты — в конце списка."""
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else empty


CHECK_MARKS = {"ok": ("✓", None), "partial": ("⚠ частично", "#FFE0B2"), "error": ("✗ сбой", "#F8C8C8")}
# фирменное оформление: значок вместо символа; (значок, цвет, надпись, фон из theme.TOKENS)
CHECK_ICONS = {"ok": ("ok", "ok", "", None), "partial": ("partial", "warning", "частично", "check_partial"),
               "error": ("error", "danger", "сбой", "check_error")}
CASE_COLUMNS = [c[1] for c in COLUMNS]
HEADER_KEY = "cases_header_v2"


class SortItem(QTableWidgetItem):
    """Ячейка с собственным ключом сортировки (даты, номера дел — в естественном порядке)."""

    def __init__(self, text, key, case_id):
        super().__init__("" if text is None else str(text))
        self.key = key
        self.setFlags(self.flags() & ~Qt.ItemIsEditable)
        self.setData(Qt.UserRole, case_id)

    def __lt__(self, other):
        try:
            return self.key < other.key
        except TypeError:
            return str(self.key) < str(other.key)


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*]+', "-", s or "").strip(" .")
    return s or "без названия"


def ro_item(text, data=None):
    it = QTableWidgetItem("" if text is None else str(text))
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if data is not None:
        it.setData(Qt.UserRole, data)
    return it


def _calc_img():
    """Значок калькулятора для строки сумм (картинка в цвете оформления; без неё — прежний символ)."""
    try:
        from . import cm_icons, icons, theme
        from .paths import app_dir
        col = theme.color("accent", "#2D72D2")
        d = app_dir() / "theme"; d.mkdir(exist_ok=True)
        path = d / f"calc_{col.lstrip('#')}.png"
        if not path.exists():
            icons.save_png(cm_icons.svg("calculator", col), path, 18)
        return f"<img src='{path.as_posix()}' width='18' height='18' style='vertical-align:middle'>"
    except Exception:  # noqa: значок необязателен
        return "🧮"


class CasesTab(QWidget):
    def __init__(self, db, service, parent=None, *, desktop=False):
        super().__init__(parent)
        self.db = db
        self.svc = service
        self._captcha_status = {}       # снимок на время refresh: ячейки не обращаются к SQLite по отдельности
        from . import icons, theme
        tb = QToolBar(); _style_toolbar(tb, db)
        for text, slot, icon in [("Добавить дело", self.add_case, "add"),
                                 ("Добавить несколько…", self.add_many, "add_many"),
                                 ("Изменить", self.edit_case, "edit"),
                                 ("Удалить", self.delete_case, "delete"), (None, None, None),
                                 ("Проверить все", self.check_all, "refresh"),
                                 ("Поиск", self.search_cases, "search"),
                                 ("Векторный поиск", self.doc_search, "search"),
                                 ("ИИ-помощник", self.ai_helper, "ai"), (None, None, None),
                                 ("Папка дела", self.open_folder, "folder"),
                                 ("На сайте суда", self.open_url, "web"),
                                 ("В Excel", self.export_excel, "excel"),
                                 ("В календарь", self.export_ics, "calendar")]:
            if text is None:
                tb.addSeparator(); continue
            brand_primary = theme.is_branded() and icon == "add"
            a = QAction(icons.icon(icon, theme.color("onAccent", "#FFFFFF")) if brand_primary else icons.icon(icon), text, self)
            a.setToolTip(text)   # смысл кнопки сохраняется в подсказке (важно в режиме «только значки»)
            a.triggered.connect(slot); tb.addAction(a)
            if brand_primary:
                tb.widgetForAction(a).setObjectName("primaryAction")   # единственное главное действие окна
            elif icon == "delete":
                tb.widgetForAction(a).setObjectName("dangerAction")    # опасное действие: красная подсветка
        self.tb = tb
        if theme.current() in ("fluent_light", "courtmonitor_light"):
            # Scope compact spacing to registry actions, not the application theme.
            control_height = max(22, tb.fontMetrics().height() + 4)
            tb.setStyleSheet("QToolBar { padding:2px 6px; spacing:2px; } "
                             f"QToolButton {{ padding:3px 6px; min-height:{control_height}px; }} "
                             "QToolButton#primaryAction { padding:3px 8px; }")
        self.on_stats = None      # задаётся главным окном: сводка для фирменной полосы
        # значки те же, что на боковой панели задач - одно семейство на всю программу
        tb2 = QToolBar(); _style_toolbar(tb2, db)
        if theme.current() in ("fluent_light", "courtmonitor_light"):
            tb2.setStyleSheet(tb.styleSheet())
        for text, slot, icon in [("Проверить все", self.check_all, "refresh"),
                                 ("Проверить выбранное", self.check_selected, "check_one"),
                                 ("Движение дела", self.show_events, "events"),
                                 ("Найти карточку на сайте", self.find_card, "find_card"),
                                 ("Цепочка дела", self.show_chain, "instances"),
                                 ("Сводный отчёт по УИД", self.uid_report, "excel"),
                                 ("Телефоны суда", self.phonebook, "phonebook"),
                                 ("Найти во всех инстанциях", self.find_appeal, "courts"),
                                 ("Связать с делом…", self.link_case, "link"),
                                 ("Отвязать", self.unlink_case, "unlink"),
                                 ("Группы дела…", self.group_menu_here, "add_many"),
                                 (None, None, None), ("В архив / из архива", self.toggle_archive, "archive"),
                                 (None, None, None), ("Калькуляторы…", self.calculators, "excel"),
                                 ("КонсультантПлюс…", self.consultant, "book"),
                                 (None, None, None), ("Поиск дел по фамилии", self.search_cases, "person_search"),
                                 ("Подобрать папки дел…", self.match_folders, "folder_link")]:
            if text is None:
                tb2.addSeparator(); continue
            a = QAction(icons.icon(icon), text, self); a.setToolTip(text)
            a.triggered.connect(slot); tb2.addAction(a)
        from . import docsearch
        if not docsearch.available() and not docsearch.installable():   # компонент недоступен на этой системе
            for a in tb.actions():
                if a.text() == "Векторный поиск":
                    a.setVisible(False)
        if not blocks.block_enabled(db, "ai"):          # блок «ИИ-помощник» отключён — кнопка скрыта
            for a in tb.actions():
                if a.text() == "ИИ-помощник":
                    a.setVisible(False)
        if not blocks.block_enabled(db, "consultant"):  # блок «КонсультантПлюс» отключён — кнопка скрыта
            for a in tb2.actions():
                if a.text() == "КонсультантПлюс…":
                    a.setVisible(False)
        self.svc.checked.connect(self.check_done)
        self.svc.mos_done.connect(self.refresh)        # дела, добавленные из личного кабинета mos-gorsud.ru

        self.filter = QLineEdit(); self.filter.setPlaceholderText("доверитель, номер, УИД, суд, стороны…")
        self.filter.textChanged.connect(self.refresh)
        self.cat = QComboBox(); self.cat.addItem("Все категории"); self.cat.addItems(CATEGORIES)
        self.cat.currentIndexChanged.connect(self.refresh)
        self.state_f = QComboBox()
        for key, label in STATE_FILTERS:
            self.state_f.addItem(label, key)
        self.state_f.setToolTip("Какие дела показывать: рассмотренные и завершённые дела можно скрыть, "
                                "а неактуальные — перенести в архив (кнопка «В архив»)")
        i = self.state_f.findData(self.db.get_setting("cases_state_filter") or "active")
        self.state_f.setCurrentIndex(max(0, i))
        self.state_f.currentIndexChanged.connect(self._state_changed)
        self.sort_f = QComboBox()
        for key, label, _c, _o in SORTS:
            self.sort_f.addItem(label, key)
        self.sort_f.setToolTip("Порядок строк; также можно щёлкнуть по заголовку любого столбца")
        self.sort_f.currentIndexChanged.connect(self._apply_sort)
        self.group_f = QComboBox()
        for key, label in GROUP_MODES:
            self.group_f.addItem(label, key)
        self.group_f.setToolTip("Группировка строк: по доверителям или по группам дел, созданным вами "
                                "(правая кнопка мыши на деле — «Добавить в группу»). Щелчок по заголовку группы "
                                "сворачивает и разворачивает её.")
        self.group_f.setCurrentIndex(max(0, self.group_f.findData(self.db.get_setting("cases_group_mode") or "none")))
        self.group_f.currentIndexChanged.connect(self._group_mode_changed)
        compact_filters = desktop or theme.current() in ("fluent_light", "courtmonitor_light")
        self.filter.setMinimumWidth(120 if compact_filters else 220)
        for cb in (self.cat, self.state_f, self.sort_f, self.group_f):
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(9 if compact_filters else 16)
        if compact_filters:
            # Make the longest real sort label legible, with spare space
            # for the drop-down arrow. The flow layout wraps this group.
            self.sort_f.setMinimumWidth(max(
                self.sort_f.fontMetrics().horizontalAdvance(self.sort_f.itemText(i))
                for i in range(self.sort_f.count())
            ) + 36)
            from .ui_responsive_filters import ResponsiveFilterBar
            fl = ResponsiveFilterBar((("Найти:", self.filter), ("Категория:", self.cat),
                                      ("Показать:", self.state_f), ("Порядок:", self.sort_f),
                                      ("Группировать:", self.group_f)))
            self.responsive_filters = fl
        else:
            fl = QHBoxLayout(); fl.setContentsMargins(*((8, 6, 8, 6) if theme.is_branded() else (4, 2, 4, 2)))
            fl.addWidget(QLabel("Найти:")); fl.addWidget(self.filter, 3); fl.addWidget(self.cat, 1)
            fl.addWidget(QLabel("Показать:")); fl.addWidget(self.state_f, 1)
            fl.addWidget(QLabel("Порядок:")); fl.addWidget(self.sort_f, 1)
            fl.addWidget(QLabel("Группировать:")); fl.addWidget(self.group_f, 1)

        self.table = QTableWidget(0, len(CASE_COLUMNS))
        self.table.setHorizontalHeaderLabels(CASE_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionsMovable(True)
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setContextMenuPolicy(Qt.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self.header_menu)
        hdr.setToolTip("Щелчок — сортировка; перетаскивание — порядок столбцов; правая кнопка — выбор столбцов")
        self.table.verticalHeader().setVisible(False)
        if theme.is_branded():
            self.table.verticalHeader().setDefaultSectionSize(32)
            hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        from .ui_common import EmptyState
        self.empty = EmptyState(self.table)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(self.edit_case)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.table_menu)
        for i, col in enumerate(COLUMNS):
            self.table.setColumnWidth(i, col[3])
            self.table.setColumnHidden(i, not col[2])
        self._restore_header()
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QKeySequence, QShortcut
        # состояние столбцов сохраняется через 0,5 с после последнего изменения (а не при каждом сдвиге границы)
        self._header_timer = QTimer(self); self._header_timer.setSingleShot(True); self._header_timer.setInterval(500)
        self._header_timer.timeout.connect(self._save_header_now)
        hdr.sectionMoved.connect(self._save_header)
        hdr.sectionResized.connect(self._save_header)
        # горячие клавиши (справочник — hotkeys.py; клавиши F1–F12 не используются); Delete — только в таблице
        from . import hotkeys as HK
        for key, slot, _labels, _d in HK.CASES:
            if key == "Delete":
                HK.bind(self.table, key, self.delete_case, context=Qt.WidgetShortcut)
            else:
                HK.bind(self, key, getattr(self, slot))
        QShortcut(QKeySequence(Qt.Key_Return), self.table, self.edit_case, context=Qt.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key_Enter), self.table, self.edit_case, context=Qt.WidgetShortcut)
        self.filter.returnPressed.connect(self._filter_enter)
        QShortcut(QKeySequence(Qt.Key_Down), self.filter, self._filter_down, context=Qt.WidgetShortcut)
        self.filter.setToolTip(HK.with_key("Поиск по реестру: доверитель, номер, УИД, суд, стороны. "
                                           "Enter — открыть карточку, если найдено одно дело; ↓ — к списку дел", "Ctrl+F"))
        hdr.setSortIndicator(-1, Qt.AscendingOrder)   # исходно — порядок цепочками

        from .service import setting
        from .ui_common import TaskPane
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(0)
        self.money_bar = QLabel(""); self.money_bar.setWordWrap(True)
        # Rich HTML contains an encoded icon, not a long information document.
        # Keep the existing wrapping label instead of forcing a tall scroll box.
        if compact_filters:self.money_bar.setProperty("_courtInfoBounded",True)
        self.money_bar.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.money_bar.linkActivated.connect(lambda l: self.calculators())
        self.svc.greeting_status.connect(lambda m: self._status(m, 15000))
        self.money_bar.setContentsMargins(8, 2, 8, 4)
        self.secondary_toolbar = tb2
        rl.addWidget(tb); rl.addWidget(tb2)
        if compact_filters:rl.addWidget(fl)
        else:rl.addLayout(fl)
        rl.addWidget(self.money_bar); rl.addWidget(self.table, 1 if compact_filters else 0)
        # Default to a compact case registry on both new and existing profiles.
        # This is presentation only: calculation, totals and case data remain unchanged.
        self.money_summary_action = QAction("Суммы к взысканию", self)
        self.money_summary_action.setCheckable(True)
        self.money_summary_action.setToolTip("Показать или скрыть сводку сумм")
        self.money_summary_action.setChecked(self.db.get_setting("registry_money_summary_visible", "0") == "1")
        self.money_bar.setVisible(self.money_summary_action.isChecked())
        self.money_summary_action.toggled.connect(self._set_money_summary_visible)
        tb.addAction(self.money_summary_action)
        outer = QHBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.details = None
        if theme.has_taskpane(setting(db, "theme")):
            pane = TaskPane(compact=compact_filters)
            pane.add_group("Работа с делами", [("Добавить дело", self.add_case, "add"),
                                               ("Добавить несколько дел", self.add_many, "add_many"),
                                               ("Изменить карточку", self.edit_case, "edit"),
                                               ("Движение дела", self.show_events, "events"),
                                               ("Цепочка дела", self.show_chain, "instances"),
                                               ("Сводный отчёт по УИД", self.uid_report, "excel"),
                                               ("Телефоны суда", self.phonebook, "phonebook"),
                                               ("ИИ-помощник", self.ai_helper, "ai"),
                                               ("Документ по делу (ИИ)", self.ai_document, "ai"),
                                               ("Удалить дело", self.delete_case, "delete")], main=True)
            pane.add_group("Сайты судов", [("Проверить все дела", self.check_all, "refresh"),
                                           ("Проверить выбранное", self.check_selected, "check_one"),
                                           ("Найти во всех инстанциях", self.find_appeal, "courts"),
                                           ("Найти карточку на сайте", self.find_card, "find_card"),
                                           ("Поиск дел по фамилии", self.search_cases, "person_search")])
            pane.add_group("Связи", [("Связать с делом…", self.link_case, "link"),
                                     ("Отвязать от цепочки", self.unlink_case, "unlink"),
                                     ("Добавить в группу…", self.group_menu_here, "add_many"),
                                     ("В архив / из архива", self.toggle_archive, "archive")])
            pane.add_group("Суммы", [("Калькуляторы (ст. 236, рабочие дни)", self.calculators, "excel")])
            pane.add_group("Правовая информация", [("Поиск в КонсультантПлюс", self.consultant, "search")])
            pane.add_group("Другие места", [("Папка дела", self.open_folder, "folder"),
                                            ("Подобрать папки дел…", self.match_folders, "folder_link"),
                                            ("Открыть на сайте суда", self.open_url, "web"),
                                            ("Выгрузить в Excel", self.export_excel, "excel"),
                                            ("Заседания и сроки в календарь (.ics)", self.export_ics, "events")])
            self.details = pane.add_details()
            pane.finish()
            outer.addWidget(pane.frame)
            if compact_filters:
                self._pane_layout = outer
                self._pane_overlay = False
            tb2.setVisible(False)    # те же действия — на панели задач
            self.pane = pane
            if theme.is_branded():
                compact_actions = desktop or theme.current() in ("fluent_light", "courtmonitor_light")
                preference = self.db.get_setting("pane_hidden")
                hidden = preference == "1" or (compact_actions and preference != "0")
                pane.frame.setVisible(not hidden)
                if compact_actions:
                    from PySide6.QtWidgets import QMenu, QToolButton
                    more = QToolButton(tb)
                    more.setText("Действия")
                    more.setAccessibleName("Дополнительные действия с делами")
                    more.setToolTip("Все дополнительные действия без боковой панели")
                    more.setPopupMode(QToolButton.InstantPopup)
                    more.setFocusPolicy(Qt.StrongFocus)
                    actions = QMenu(more)
                    # A narrow toolbar may overflow; every original visible
                    # action remains available here, with the same QAction.
                    seen_actions = set()
                    for toolbar in (tb, tb2):
                        if toolbar is tb2:
                            actions.addSeparator()
                        for existing in toolbar.actions():
                            if existing.isVisible() and not existing.isSeparator() and existing.text() not in seen_actions:
                                actions.addAction(existing)
                                seen_actions.add(existing.text())
                    if blocks.block_enabled(db, "ai"):
                        actions.addAction(icons.icon("ai"), "Документ по делу (ИИ)", self.ai_document)
                    more.setMenu(actions)
                    self.more_actions = more
                    tb.insertWidget(tb.actions()[0], more)
                tg = QAction(icons.icon("pane_show" if hidden else "pane_hide"), "", self)
                tg.setToolTip("Показать или скрыть боковую панель действий")
                tg.triggered.connect(lambda: self._toggle_pane(tg))
                if compact_actions:
                    from PySide6.QtGui import QKeySequence, QShortcut
                    close_pane=QShortcut(QKeySequence(Qt.Key_Escape), pane.frame)
                    close_pane.setContext(Qt.WidgetWithChildrenShortcut)
                    close_pane.activated.connect(lambda: self._toggle_pane(tg))
                first = tb.actions()[0]
                tb.insertAction(first, tg); tb.insertSeparator(first)
            self.table.itemSelectionChanged.connect(self.show_details)
            self.table.itemSelectionChanged.connect(self._client_selection_changed)
        outer.addWidget(right)
        if hasattr(self, "_pane_layout"):
            self._layout_task_pane()
        HK.hint_tree(self, HK.label_map())
        self.refresh()

    def _set_money_summary_visible(self, visible):
        self.db.set_setting("registry_money_summary_visible", "1" if visible else "0")
        self.money_bar.setVisible(visible)

    def _show_money(self, t):
        """Строка сумм на главном экране: «Осталось получить» и «Заявлено к взысканию» (подробности — в подсказке)."""
        from . import calc236 as C236
        aw, pl = sum(t["awarded"].values()), sum(t["planned"].values())
        got = t.get("received") or 0
        left = t.get("remaining", max(aw - got, 0)) or 0
        from . import theme
        muted = theme.color("muted", "#667085")
        warn = theme.color("warningText", "#B54708")
        acc = theme.color("accentText", "#175CD3")
        calc = f"<a href='calc' style='text-decoration:none'>{_calc_img()}</a> "
        if not (aw or pl or got):
            self.money_bar.setText(calc + f"<span style='color:{muted}'>Суммы по делам не внесены: карточка дела → "
                                   "вкладка «Суммы» (заявлено к взысканию, взыскано, получено).</span>")
            return
        self.money_bar.setText(
            calc + f"<b style='color:{warn}'>Осталось получить: {C236.money(left)}</b>"
            + f" &nbsp;·&nbsp; <b style='color:{acc}'>Заявлено к взысканию: {C236.money(pl)}</b>")
        self.money_bar.setToolTip(
            "Осталось получить — взысканное по решениям суда за вычетом поступивших денег (по каждому делу).\n"
            "Заявлено к взысканию — по исковым требованиям; средний заработок и проценты по ст. 236 ТК РФ — "
            "по сегодняшний день.\nЗначок калькулятора — калькуляторы ст. 236 ТК РФ и рабочих дней (Ctrl+L)")

    def _roll_deadline_labels(self):
        """Refresh local captions only. The existing service timer also resumes after sleep."""
        today = datetime.now().date()
        if today == self._deadline_label_day:
            return
        from . import deadlines as DL
        columns = {spec[0]: i for i, spec in enumerate(COLUMNS)}
        role = Qt.ItemDataRole.AccessibleDescriptionRole
        for row in range(self.table.rowCount()):
            state = self.table.item(row, columns["state"])
            if state is None or not state.data(role):
                continue
            due = self._desktop._near.get(state.data(Qt.UserRole))
            item = self.table.item(row, columns["deadline"])
            if not due or item is None:
                continue
            days = DL.days_left(due["due_date"], today=today)
            state.setData(role, _deadline_caption(item.text().partition(" ")[0], days))
            item.setToolTip(f"{due['title']}: {DL.left_text(days)}\n{due['basis'] or ''}")
        self._deadline_label_day = today
        self._desktop.queue()  # Refit wrapped captions even if the viewport width did not change.
        self.table.viewport().update()

    def refresh(self):
        from . import resources as R
        with R.timed("Обновление реестра дел", slow=1.0):
            self._refresh()
            if hasattr(self, "_desktop"):
                self._desktop.updated()
        registry = getattr(self.window(), "client_registry", None)
        if registry is not None:
            registry.recheck_all()

    def _refresh(self):
        from . import chains as CH
        from . import icons, theme
        text = self.filter.text().lower().strip()
        cat = self.cat.currentText() if self.cat.currentIndex() > 0 else None
        allc = self.db.cases()
        center = getattr(self.svc, "captcha", None)
        from .captcha_center import registry_case_statuses
        self._captcha_status = registry_case_statuses(center, allc)
        chain_of, basis = CH.build(self.db, allc)
        from . import deadlines as DL
        near = DL.nearest_by_case(self.db)
        from .dossier import last_hearings
        past = last_hearings(self.db)
        rows = []
        sf = self.state_f.currentData()
        groups_of = self.db.groups_by_case()
        from . import plan as PL
        plan_open = PL.open_counts(self.db)
        from . import writs as WR
        for c in allc:
            if cat and c["category"] != cat:
                continue
            st = c["state"] or "В производстве"
            if sf == "active" and st == "Архив":
                continue
            if sf == "control" and st in ("Рассмотрено", "Завершено", "Архив") and not c["next_hearing"]:
                continue
            if sf == "failed" and c["check_status"] not in ("error", "partial"):
                continue
            if sf not in ("active", "control", "failed", "all") and st != sf:
                continue
            if not _registry_matches_text(c, groups_of, text):
                continue
            rows.append(c)
        desk = getattr(self, "_desktop", None)
        if desk is not None:
            rows = desk.filter_clients(rows, len(allc), near)
        writ_of = WR.state_many(self.db, rows)
        # дела одной цепочки — подряд, по инстанциям; цепочки — по ближайшему заседанию
        first = {}
        for c in rows:
            k = chain_of[c["id"]]
            first[k] = min(first.get(k, "9999"), c["next_hearing"] or "9999")
        rows.sort(key=lambda c: (first[chain_of[c["id"]]], chain_of[c["id"]], CH.inst_num(c), c["id"]))
        sizes = {}
        for c in rows:
            sizes[chain_of[c["id"]]] = sizes.get(chain_of[c["id"]], 0) + 1
        from .display import defendant, natural_key, pastel, short_category, short_org, short_parties
        from . import calc236 as C236
        try:
            money_all = C236.totals(self.db)
        except Exception:  # noqa — ошибка в записи о суммах не должна мешать показу реестра
            money_all = {"cases": {}, "awarded": {}, "planned": {}, "received": 0}
        money_of = money_all["cases"]
        self._show_money(money_all)
        # цвет — общий для дел с одинаковым УИД и для всех дел одной цепочки (одно дело в разных инстанциях)
        colors, n = {}, 0
        for c in rows:
            key = chain_of[c["id"]]
            if sizes[key] > 1 and key not in colors:
                colors[key] = QColor(theme.tint(pastel(n))); n += 1
        selected = self._registry_selection()
        was_sorting = self.table.isSortingEnabled()
        with _registry_table_update(self.table):
            try:
                self.table.setSortingEnabled(False)
                self.table.clearSpans()
                now = QDateTime.currentDateTime()
                from . import theme  # noqa: F811
                spec = next((x for x in SORTS if x[0] == self.sort_f.currentData()), SORTS[0])
                empty = "0000" if spec[3] == Qt.DescendingOrder else "9999"   # дела без даты — всегда внизу
                layout = self._group_layout(rows, groups_of, spec, empty)
                self.table.setRowCount(len(layout))
                collapsed = self._collapsed()
                hidden_rows, cur_key = set(), None
                for r, entry in enumerate(layout):
                    if entry[0] == "h":
                        cur_key = entry[1]
                        self._header_row(r, entry, cur_key in collapsed)
                        continue
                    c = entry[1]
                    if cur_key is not None and cur_key in collapsed:
                        hidden_rows.add(r)
                    k = chain_of[c["id"]]
                    dt = QDateTime.fromString(c["next_hearing"], DT_FMT) if c["next_hearing"] else None
                    hearing = HS.display(c["next_hearing"])
                    # предстоящих заседаний нет — показывается последнее прошедшее (серым, с пометкой)
                    last = past.get(c["id"]) if not c["next_hearing"] else None
                    if last is not None:
                        hearing = last.strftime("%d.%m.%Y %H:%M") + " (прошло)"
                    inst = c["instance"] or ""
                    if sizes[k] > 1:
                        inst = ("↳ " if CH.inst_num(c) > 1 else "") + inst + (" (?)" if basis.get(c["id"]) == "heur" else "")
                    sides = short_parties(c["parties"])
                    vals = {
                        "hearing": (hearing, c["next_hearing"] or ("~" + last.strftime("%Y-%m-%d %H:%M") if last else "~~~~")),
                        "client": (c["client"], (c["client"] or "").lower()),
                        "sides": (sides, sides.lower()),
                        "instance": (inst, (CH.inst_num(c), inst)),
                        "court": (c["court_name"], (c["court_name"] or "").lower()),
                        "number": (c["number"], natural_key(c["number"])),
                        "uid": (c["uid"], c["uid"] or "~"),
                        "category": (short_category(c["category"]), short_category(c["category"])),
                        "status": (c["status"], (c["status"] or "").lower()),
                        "state": (c["state"], c["state"] or ""),
                        "judge": (c["judge"], (c["judge"] or "").lower()),
                        "parties": (c["parties"], (c["parties"] or "").lower()),
                        "notes": (c["notes"], (c["notes"] or "").lower()),
                        "checked": (c["last_checked"], c["last_checked"] or ""),
                        "entry": (c["entry_date"], date_key(c["entry_date"], empty)),
                        "decided": (c["decision_date"], date_key(c["decision_date"], empty)),
                        "result": (c["result"], (c["result"] or "").lower()),
                        "opponent": (short_org(c["opponent"] or defendant(c["parties"])), (short_org(c["opponent"] or defendant(c["parties"])) or "").lower()),
                        "check": (CHECK_MARKS.get(c["check_status"] or "", ("", None))[0], c["check_status"] or ""),
                        "groups": (", ".join(g for _i, g in groups_of.get(c["id"], [])),
                                   ", ".join(g for _i, g in groups_of.get(c["id"], [])).lower() or "~"),
                        "deadline": ((f"{DL.fmt(DL.parse_date(near[c['id']]['due_date']))} {near[c['id']]['title'].split()[0].lower()}"
                                      if c["id"] in near else ""),
                                     near[c["id"]]["due_date"] if c["id"] in near else "9999"),
                        "plan": (str(plan_open[c["id"]]) if plan_open.get(c["id"]) else "", plan_open.get(c["id"], 0)),
                        "awarded": (C236.money(money_of[c["id"]]["awarded"]) if money_of.get(c["id"], {}).get("awarded") else "",
                                    money_of.get(c["id"], {}).get("awarded", 0)),
                        "planned": (C236.money(money_of[c["id"]]["planned"]) if money_of.get(c["id"], {}).get("planned") else "",
                                    money_of.get(c["id"], {}).get("planned", 0)),
                        "received": (C236.money(money_of[c["id"]]["received"]) if money_of.get(c["id"], {}).get("received") else "",
                                     money_of.get(c["id"], {}).get("received", 0)),
                        "remaining": (C236.money(money_of[c["id"]]["remaining"]) if money_of.get(c["id"], {}).get("remaining") else "",
                                      money_of.get(c["id"], {}).get("remaining", 0)),
                        "writ": (WR.short(writ_of[c["id"]]) if c["id"] in writ_of else "",
                                 {"delayed": 0, "need_request": 1, "requested": 2, "issued": 3, "sent": 4}.get(
                                     writ_of.get(c["id"], {}).get("state"), 9)),
                    }
                    bg = colors.get(k)
                    for col, (key, *_ignored) in enumerate(COLUMNS):
                        text, skey = vals[key]
                        it = SortItem(text, skey, c["id"])
                        if col == 0:
                            it.setData(REGISTRY_IDENTITY_ROLE, _registry_case_identity(c))
                        if bg is not None:
                            it.setBackground(QBrush(bg))
                        if key == "uid" and bg is not None:
                            it.setToolTip("Одним цветом выделено одно дело в разных инстанциях (одинаковый УИД или связь в цепочке)")
                        self.table.setItem(r, col, it)
                    ci = [x[0] for x in COLUMNS].index("check")
                    mark, color = CHECK_MARKS.get(c["check_status"] or "", ("", None))
                    it = self.table.item(r, ci)
                    if theme.is_branded() and c["check_status"] in CHECK_ICONS:
                        ic_name, ic_color, label, tok = CHECK_ICONS[c["check_status"]]
                        it.setIcon(icons.icon(ic_name, theme.color(ic_color))); it.setText(label)
                        color = theme.token(tok) if tok else None
                    if color:
                        it.setBackground(QBrush(QColor(color)))
                    if c["check_status"] in ("error", "partial"):
                        it.setToolTip(("Сайт суда не ответил или вернул ошибку" if c["check_status"] == "error"
                                       else "Сведения получены не полностью") + f":\n{c['check_error'] or ''}\n"
                                      + (f"Последняя полная проверка: {c['last_ok']}" if c["last_ok"] else "Полных проверок ещё не было")
                                      + "\nСведения по делу в программе могут быть неактуальны.")
                    elif c["check_status"] == "ok":
                        it.setToolTip(f"Последняя проверка прошла полностью: {c['last_ok'] or c['last_checked'] or ''}")
                    captcha = self._captcha_status.get(c["id"], {})
                    if captcha.get("text"):
                        it = self.table.item(r, ci)
                        it.setIcon(QIcon())
                        it.setText(captcha["text"])
                        it.setBackground(QBrush(QColor("#FFF3C4")))
                        it.setToolTip(captcha["text"] + f"\nСайт: {captcha['site']}"
                                      + (f"\nПоследняя успешная проверка: {captcha['last_ok']}" if captcha.get("last_ok")
                                         else "\nПоследняя успешная проверка: сведений нет")
                                      + "\nОткройте очередь «Требуют действия» в строке состояния.")
                    if c["id"] in near:
                        dcol = [x[0] for x in COLUMNS].index("deadline")
                        n = DL.days_left(near[c["id"]]["due_date"])
                        it = self.table.item(r, dcol)
                        if desk is not None:
                            state_col = next(i for i, spec in enumerate(COLUMNS) if spec[0] == "state")
                            due_date = it.text().partition(" ")[0]
                            self.table.item(r, state_col).setData(
                                Qt.ItemDataRole.AccessibleDescriptionRole, _deadline_caption(due_date, n))
                        it.setToolTip(f"{near[c['id']]['title']}: {DL.left_text(n)}\n{near[c['id']]['basis'] or ''}")
                        if n is not None and n <= 7:
                            it.setBackground(QBrush(QColor(theme.tint("#F4B8B8" if n < 0 else "#FFD59A" if n <= 3 else "#FFF3C4"))))
                    if (c["state"] or "") == "Архив":
                        for col in range(len(COLUMNS)):
                            self.table.item(r, col).setForeground(QBrush(QColor(theme.token("archived") or "#888888")))
                    if last is not None:
                        hc = [x[0] for x in COLUMNS].index("hearing")
                        it = self.table.item(r, hc)
                        it.setForeground(QBrush(QColor(theme.token("archived") or "#888888")))
                        it.setToolTip("Предстоящих заседаний нет; показано последнее прошедшее заседание")
                    if dt is not None and dt.isValid() and dt >= now and now.daysTo(dt) <= 7:
                        it = self.table.item(r, 0)
                        it.setBackground(QBrush(QColor(theme.token("soon") or "#FFE38A")))
                        f = it.font(); f.setBold(True); it.setFont(f)
                        it.setToolTip("Заседание в ближайшие 7 дней")
                    if basis.get(c["id"]) == "heur":
                        self.table.item(r, 3).setToolTip("Связь установлена предположительно (стороны, суд, даты). "
                                                         "Подтвердите её кнопкой «Связать с делом…» или разорвите кнопкой «Отвязать».")
                for r in range(self.table.rowCount()):
                    self.table.setRowHidden(r, r in hidden_rows)
                if self._grouping():
                    # в режиме группировки порядок строк задаётся группами (внутри группы — по списку «Порядок»)
                    self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
                else:
                    self.table.setSortingEnabled(True)
                    self._apply_sort(refresh=False)
                self._restore_registry_selection(selected)
            except BaseException:
                # Never leave an old current-row index referring to a partially
                # rebuilt table if rendering failed.
                self.table.selectionModel().clear()
                self.table.setSortingEnabled(was_sorting)
                if self.details is not None:
                    self.details.setText("Выберите дело в списке.")
                raise
        if not rows:
            self.empty.show_text("Дел пока нет\nДобавьте первое дело кнопкой «Добавить дело» (Ctrl+N)."
                                 if not allc else "Ничего не найдено\nНет дел, подходящих под условия отбора. "
                                 "Очистите поле «Найти» или выберите другое значение в списке «Показать».")
        else:
            self.empty.hide()
        if self.details is not None:
            self.show_details()
        if self.on_stats:
            failed = sum(1 for c in allc if c["check_status"] in ("error", "partial") and (c["state"] or "") != "Архив")
            live = [c for c in allc if (c["state"] or "") != "Архив"]
            week = 0
            for c in live:
                if HS.within_days(c["next_hearing"], now.toPython(), 7):
                    week += 1
            self.on_stats(len(live), week, failed)

    # ---------- группировка ----------
    def _grouping(self):
        return self.group_f.currentData() if self.group_f.currentData() in ("client", "group") else None

    def _group_mode_changed(self, *_):
        self.db.set_setting("cases_group_mode", self.group_f.currentData())
        self.refresh()

    def _collapsed(self):
        import json
        try:
            return {tuple(x) for x in json.loads(self.db.get_setting("cases_groups_collapsed") or "[]")}
        except (ValueError, TypeError):
            return set()

    def _set_collapsed(self, keys):
        import json
        self.db.set_setting("cases_groups_collapsed", json.dumps(sorted([list(k) for k in keys], key=str),
                                                                 ensure_ascii=False))

    def _group_layout(self, rows, groups_of, spec, empty):
        """Строки таблицы: [("h", ключ, заголовок, дела)] и [("c", дело)]. Без группировки — только дела."""
        mode = self._grouping()
        if not mode:
            return [("c", c) for c in rows]
        from . import groups as G
        if mode == "client":
            parts = G.by_client(rows)
        else:
            text_filter = bool(self.filter.text().strip())
            allg = [] if text_filter else [(g["id"], g["name"]) for g in self.db.case_groups()]
            parts = G.by_group(rows, groups_of, allg)
        if spec[2] in ("entry", "decided"):      # внутри группы — по выбранному порядку, иначе — по цепочкам
            field = "entry_date" if spec[2] == "entry" else "decision_date"
            for _k, _t, items in parts:
                items.sort(key=lambda c: date_key(c[field], empty), reverse=spec[3] == Qt.DescendingOrder)
        out = []
        for key, title, items in parts:
            out.append(("h", key, title, items))
            out += [("c", c) for c in items]
        return out

    def _header_row(self, r, entry, collapsed):
        from . import theme
        _h, key, title, items = entry
        n = len(items)
        word = "дело" if n % 10 == 1 and n % 100 != 11 else "дела" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "дел"
        now = QDateTime.currentDateTime().toPython()
        near = sorted((c["next_hearing"] for c in items if HS.pending(c["next_hearing"], now)), key=HS.order)
        extra = ""
        if near:
            extra = f" · ближайшее заседание {HS.display(near[0])}"
        text = f"{'▸' if collapsed else '▾'}  {title} — {n} {word}{extra}"
        bg = QColor(theme.token("group_bg") or theme.tint("#E3E9F2"))
        for col in range(self.table.columnCount()):
            it = QTableWidgetItem(text if col == 0 else "")
            it.setFlags(Qt.ItemIsEnabled)
            it.setData(Qt.UserRole, None)
            it.setData(GROUP_ROLE, list(key))
            it.setBackground(QBrush(bg))
            f = it.font(); f.setBold(True); it.setFont(f)
            it.setToolTip("Щелчок — свернуть или развернуть группу; правая кнопка — действия с группой")
            self.table.setItem(r, col, it)
        self.table.setSpan(r, 0, 1, self.table.columnCount())

    def _group_key_at(self, r):
        it = self.table.item(r, 0) if r >= 0 else None
        k = it.data(GROUP_ROLE) if it is not None else None
        return tuple(k) if k else None

    def _cell_clicked(self, r, _c):
        key = self._group_key_at(r)
        if key is None:
            return
        keys = self._collapsed()
        keys.symmetric_difference_update({key})
        self._set_collapsed(keys)
        self.refresh()
        for i in range(self.table.rowCount()):
            if self._group_key_at(i) == key:
                self.table.scrollToItem(self.table.item(i, 0))
                break

    def _set_all_collapsed(self, on):
        keys = self._collapsed()
        here = {self._group_key_at(i) for i in range(self.table.rowCount())} - {None}
        self._set_collapsed((keys | here) if on else (keys - here))
        self.refresh()

    def table_menu(self, pos):
        from PySide6.QtWidgets import QMenu
        r = self.table.rowAt(pos.y())
        key = self._group_key_at(r)
        m = QMenu(self)
        if key is not None:
            if key[0] == "group" and key[1] is not None:
                gid = key[1]
                m.addAction("Переименовать группу…", lambda: self.rename_group(gid))
                m.addAction("Удалить группу (дела останутся в реестре)", lambda: self.delete_group(gid))
                m.addSeparator()
            m.addAction("Свернуть все группы", lambda: self._set_all_collapsed(True))
            m.addAction("Развернуть все группы", lambda: self._set_all_collapsed(False))
        else:
            if r >= 0:
                self.table.selectRow(r)
            cid = self.current_id()
            if cid is None:
                return
            self._fill_group_menu(m, cid)
            m.addSeparator()
            for text, slot in (("Изменить карточку", self.edit_case), ("Движение дела", self.show_events),
                               ("Цепочка дела", self.show_chain), ("Телефоны суда", self.phonebook),
                               ("Папка дела", self.open_folder), ("На сайте суда", self.open_url),
                               ("Анализ дела (Markdown, ИИ)", self.case_brief), ("План к заседанию", self.hearing_plan),
                               ("Стороны спора…", self.case_parties)):
                m.addAction(text, slot)
            from .build_config import COMMERCIAL_BUILD
            if COMMERCIAL_BUILD:
                m.addAction("Клиенты по делу…", self.case_clients)
            from . import casebrief as CB
            from . import inbox as IB
            c = self.db.case(cid)
            if c is not None and IB.own_folder(c) is not None:
                m.addAction("Разобрать «Входящие» папки дела", self.sort_inbox)
                if (IB.own_folder(c) / IB.service_name() / IB.OPIS_MD).exists():
                    m.addAction("Открыть опись дела", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(
                        str(IB.own_folder(self.db.case(cid)) / IB.service_name() / IB.OPIS_MD))))
            if c is not None and CB.brief_path(c).exists():
                m.addAction("Открыть «Анализ дела.md»", lambda: QDesktopServices.openUrl(
                    QUrl.fromLocalFile(str(CB.brief_path(self.db.case(cid))))))
        from . import hotkeys as HK
        HK.menu_keys(m)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _fill_group_menu(self, m, cid):
        from . import chains as CH
        mine = {g for g, _n in self.db.groups_by_case().get(cid, [])}
        groups = self.db.case_groups()
        add = m.addMenu("Добавить в группу")
        for g in groups:
            a = add.addAction(g["name"]); a.setCheckable(True); a.setChecked(g["id"] in mine)
            a.triggered.connect(lambda on, gid=g["id"]: self._toggle_member(gid, cid, on))
        if groups:
            add.addSeparator()
        add.addAction("Новая группа…", lambda: self.new_group([cid]))
        chain, _ = CH.members(self.db, cid)
        if len(chain) > 1:
            addc = m.addMenu(f"Добавить в группу всю цепочку ({len(chain)} дел)")
            ids = [x["id"] for x in chain]
            for g in groups:
                addc.addAction(g["name"], lambda gid=g["id"]: (self.db.add_to_group(gid, ids), self.refresh()))
            if groups:
                addc.addSeparator()
            addc.addAction("Новая группа…", lambda: self.new_group(ids))
        for g in groups:
            if g["id"] in mine:
                m.addAction(f"Убрать из группы «{g['name']}»",
                            lambda gid=g["id"]: (self.db.remove_from_group(gid, [cid]), self.refresh()))

    def group_menu_here(self):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Группы дел", "Выберите дело в списке."); return
        m = QMenu(self)
        self._fill_group_menu(m, cid)
        m.exec(QCursor.pos())

    def _toggle_member(self, gid, cid, on):
        (self.db.add_to_group if on else self.db.remove_from_group)(gid, [cid])
        self.refresh()

    def new_group(self, case_ids=()):
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Новая группа дел", "Название группы (например, «Трудовые споры — "
                                        "ООО Ромашка», «Банкротство», «Срочное»):")
        if not ok or not name.strip():
            return None
        gid = self.db.add_group(name)
        if case_ids:
            self.db.add_to_group(gid, list(case_ids))
        self.refresh()
        return gid

    def rename_group(self, gid):
        from PySide6.QtWidgets import QInputDialog
        old = next((g["name"] for g in self.db.case_groups() if g["id"] == gid), "")
        name, ok = QInputDialog.getText(self, "Переименовать группу", "Новое название:", text=old)
        if ok and name.strip() and name.strip() != old:
            try:
                self.db.rename_group(gid, name)
            except Exception as ex:  # noqa — например, группа с таким названием уже есть
                QMessageBox.warning(self, "Группы дел", f"Не удалось переименовать: {ex}")
            self.refresh()

    def delete_group(self, gid):
        g = next((g for g in self.db.case_groups() if g["id"] == gid), None)
        if g and QMessageBox.question(self, "Удалить группу", f"Удалить группу «{g['name']}»? "
                                      f"Дела ({g['n']}) останутся в реестре.") == QMessageBox.Yes:
            self.db.delete_group(gid)
            self.refresh()

    def _layout_task_pane(self):
        if not hasattr(self, "_pane_layout"):
            return
        frame=self.pane.frame
        # A docked 262px panel plus the registry's minimum width cannot fit
        # on small logical desktops. At those sizes use a temporary overlay
        # below the toolbar and filters, leaving the toggle reachable.
        overlay=self.width() < 850
        if overlay != self._pane_overlay:
            if overlay:
                self._pane_layout.removeWidget(frame)
            else:
                self._pane_layout.insertWidget(0,frame)
            self._pane_overlay=overlay
            self._pane_layout.activate()
        if overlay:
            from PySide6.QtCore import QPoint
            top=self.table.mapTo(self,QPoint(0,0)).y()
            frame.setGeometry(0,top,frame.width(),max(1,self.height()-top))
            frame.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_task_pane()

    def _toggle_pane(self, action):
        from . import icons
        vis = not self.pane.frame.isVisible()
        if vis:
            self._layout_task_pane()
        self.pane.frame.setVisible(vis)
        if vis:
            self._layout_task_pane()
        action.setIcon(icons.icon("pane_hide" if vis else "pane_show"))
        self.db.set_setting("pane_hidden", "0" if vis else "1")

    def _state_changed(self, *_):
        self.db.set_setting("cases_state_filter", self.state_f.currentData())
        self.refresh()

    def _apply_sort(self, *_, refresh=True):
        key = self.sort_f.currentData()
        spec = next((x for x in SORTS if x[0] == key), SORTS[0])
        if spec[2] is None:
            if refresh:
                self.reset_sort()
            return
        if refresh:
            self.refresh()       # ключи дат зависят от направления сортировки
            return
        col = [x[0] for x in COLUMNS].index(spec[2])
        self.table.sortItems(col, spec[3])
        self.table.horizontalHeader().setSortIndicator(col, spec[3])

    def toggle_archive(self):
        """Архив: дело скрывается из основного списка и не проверяется; из архива — возвращается под контроль."""
        cid = self.current_id()
        if cid is None:
            return
        c = self.db.case(cid)
        if (c["state"] or "") == "Архив":
            self.db.update_case_fields(cid, state="Рассмотрено" if c["decision_date"] else "В производстве", monitored=1)
            self.db.add_change(cid, "Дело возвращено из архива и снова отслеживается", "Состояние дела")
        else:
            if QMessageBox.question(self, "В архив", f"Перенести дело {c['number'] or c['uid']} в архив?\n"
                                    "Дело будет скрыто из списка (фильтр «Все, кроме архива») и перестанет проверяться "
                                    "на сайте суда. Сведения и журнал сохраняются; вернуть можно той же кнопкой.") != QMessageBox.Yes:
                return
            self.db.update_case_fields(cid, state="Архив", monitored=0)
            self.db.add_change(cid, f"Дело перенесено в архив (было «{c['state'] or 'не указано'}»)", "Состояние дела")
        self.refresh()

    # ---------- столбцы: выбор, порядок, ширина ----------
    def header_menu(self, pos):
        if getattr(self, "_desk_compact", False):
            self._desktop.standard(True)
        from PySide6.QtWidgets import QMenu
        m = QMenu(self)
        m.addSection("Столбцы")
        for i, col in enumerate(COLUMNS):
            a = m.addAction(col[1]); a.setCheckable(True); a.setChecked(not self.table.isColumnHidden(i))
            a.toggled.connect(lambda on, i=i: (self.table.setColumnHidden(i, not on), self._save_header()))
        m.addSeparator()
        m.addAction("Порядок строк по цепочкам дел (сбросить сортировку)", self.reset_sort)
        m.addAction("Восстановить исходный вид столбцов", self.reset_header)
        m.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def reset_sort(self):
        self.sort_f.blockSignals(True); self.sort_f.setCurrentIndex(0); self.sort_f.blockSignals(False)
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.refresh()

    def reset_header(self):
        hdr = self.table.horizontalHeader()
        for i, col in enumerate(COLUMNS):
            hdr.moveSection(hdr.visualIndex(i), i)
            self.table.setColumnWidth(i, col[3])
            self.table.setColumnHidden(i, not col[2])
        self._save_header()

    def _save_header(self, *_):
        if getattr(self, "_restoring", False) or getattr(self, "_desk_compact", False):
            return
        self._header_timer.start()

    def _save_header_now(self):
        if getattr(self, "_desk_compact", False):
            return
        state = bytes(self.table.horizontalHeader().saveState().toBase64()).decode()
        self.db.set_setting(HEADER_KEY, state)

    def _restore_header(self):
        from PySide6.QtCore import QByteArray
        st = self.db.get_setting(HEADER_KEY)
        if st:
            self._restoring = True
            self.table.horizontalHeader().restoreState(QByteArray.fromBase64(st.encode()))
            self._restoring = False

    def select_case(self, cid):
        """Выделить дело в реестре (при необходимости сбросив фильтры) и прокрутить к нему."""
        if hasattr(self, "_desktop") and self._desktop.by_client:
            self._desktop.mode(0)
        for attempt in range(2):
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it and it.data(Qt.UserRole) == cid:
                    if self.table.isRowHidden(r):      # дело в свёрнутой группе — группа разворачивается
                        head = next((self._group_key_at(i) for i in range(r, -1, -1) if self._group_key_at(i)), None)
                        if head:
                            self._set_collapsed(self._collapsed() - {head})
                            self.refresh()
                            return self.select_case(cid)
                    self.table.selectRow(r)
                    self.table.scrollToItem(it, QAbstractItemView.PositionAtCenter)
                    return True
            self.filter.clear(); self.cat.setCurrentIndex(0)
            self.state_f.blockSignals(True); self.state_f.setCurrentIndex(self.state_f.findData("all")); self.state_f.blockSignals(False)
            self.refresh()
        return False

    def show_details(self):
        if not self.details:
            return
        cid = self.current_id()
        c = self.db.case(cid) if cid is not None else None
        if not c:
            self.details.setText("Выберите дело в списке.")
            return
        from html import escape as h
        rows = [f"<b>{h(c['number'] or c['uid'] or 'без номера')}</b>", h(c["court_name"] or "")]
        for label, key in (("Инстанция", "instance"), ("Доверитель", "client"), ("Статус", "status"),
                           ("Состояние", "state"), ("Судья", "judge")):
            if c[key]:
                rows.append(f"{label}: {h(c[key])}")
        if c["next_hearing"]:
            rows.append(f"Заседание: <b>{h(c['next_hearing'])}</b>")
        if c["entry_date"]:
            rows.append(f"Поступило: {h(c['entry_date'])}")
        if c["decision_date"] or c["result"]:
            rows.append(f"Рассмотрено: {h(c['decision_date'] or '')} {h(c['result'] or '')}")
        rows.append(f"Последняя попытка: {h(c['last_checked'] or 'не проводилась')}")
        rows.append(f"Последняя полная проверка: {h(c['last_ok'] or 'не подтверждена')}")
        if c["check_status"] in ("error", "partial"):
            from . import theme
            rows.append(f"<span style='color:{theme.token('error_text') or '#B00000'}'><b>⚠ Сбой проверки:</b> {h(c['check_error'] or '')}</span>")
        self.details.setText("<br>".join(rows))

    def _registry_selection(self):
        r = self.table.currentRow()
        if self.current_id() is None:
            return None
        it = self.table.item(r, 0)
        identity = it.data(REGISTRY_IDENTITY_ROLE)
        if not it.isSelected() or not identity:
            return None
        group = next((self._group_key_at(i) for i in range(r, -1, -1) if self._group_key_at(i)), None)
        return tuple(identity), group

    def _restore_registry_selection(self, selected):
        # clear() also clears the current index, unlike clearSelection().
        self.table.selectionModel().clear()
        if selected is None:
            return
        identity, group = selected
        first = None
        key = None
        for r in range(self.table.rowCount()):
            header = self._group_key_at(r)
            if header is not None:
                key = header
            if self.table.isRowHidden(r):
                continue
            it = self.table.item(r, 0)
            value = it.data(REGISTRY_IDENTITY_ROLE) if it is not None else None
            if not value or tuple(value) != identity:
                continue
            if first is None:
                first = r
            if key == group:
                self.table.selectRow(r)
                return
        if first is not None:
            self.table.selectRow(first)

    def _client_selection_changed(self):
        registry = getattr(self.window(), "client_registry", None)
        if registry is not None:
            registry.recheck_all()

    def current_id(self):
        r = self.table.currentRow()
        if r < 0 or self.table.isRowHidden(r):
            return None
        it = self.table.item(r, 0)
        return it.data(Qt.UserRole) if it is not None else None

    def add_case(self, *, focus_link=False):
        def save(d):
            cid = self.db.save_case(d.result_data)
            try:                                 # уверенно найденная папка дела привязывается сразу
                from . import folders
                folders.auto_link(self.db, cid)
            except Exception:  # noqa — подбор папки не должен мешать добавлению дела
                pass
            self.refresh()
            if d.result_data["monitored"]:
                self._check([cid])
        from .ui_case_dialog import CaseDialog
        dialog = CaseDialog(self.db, parent=self)
        show_window(dialog, on_accept=save)
        if focus_link:
            dialog.url.setFocus()

    def calculators(self):
        """Окно калькуляторов: компенсация по ст. 236 ТК РФ и рабочие дни по производственному календарю."""
        from .ui_money import open_calculators
        open_calculators(self.db, self)

    def send_greeting(self):
        """Отправить команде в Telegram сообщение с суммами (осталось получить, заявлено к взысканию) прямо сейчас."""
        self._status("Отправляю суммы в Telegram…", 10000)
        self.svc.send_greeting()

    def match_folders(self):
        from .ui_folders import open_window
        open_window(self.db, self)

    def add_many(self):
        from .ui_batch import BatchDialog
        def closed(d):
            self.refresh()
            if d.added_ids:
                self.window().statusBar().showMessage(f"Добавлено дел: {len(d.added_ids)}")
        show_window(BatchDialog(self), on_close=closed, key="batch")

    def _block_off(self, name, title):
        """Блок функций отключён: показать подсказку и не выполнять действие."""
        if blocks.block_enabled(self.db, name):
            return False
        QMessageBox.information(self, title, f"Блок «{title}» отключён. Включить - в «Настройки» → «Блоки функций».")
        return True

    def edit_case(self, *_, form=False):
        if self._block_off("cards", "Карточки дел"):
            return
        cid = self.current_id()
        if cid is None:
            return
        def save(d):
            self.db.save_case(d.result_data, cid)
            self.refresh()
        from .ui_case_dialog import CaseDialog
        dlg = CaseDialog(self.db, self.db.case(cid), parent=self)
        w = show_window(dlg, on_accept=save, key=("case", cid))
        if form:
            target = w if isinstance(w, CaseDialog) else dlg
            if hasattr(target, "go_edit"):
                target.go_edit()

    def edit_case_form(self):
        """Ctrl+E: карточка выбранного дела сразу на вкладке редактирования."""
        self.edit_case(form=True)

    def focus_filter(self):
        self.filter.setFocus(); self.filter.selectAll()

    def _visible_case_rows(self):
        return [r for r in range(self.table.rowCount())
                if not self.table.isRowHidden(r) and self._group_key_at(r) is None and self._row_case_id(r) is not None]

    def _row_case_id(self, r):
        it = self.table.item(r, 0)
        return it.data(Qt.UserRole) if it is not None else None

    def _filter_enter(self):
        rows = self._visible_case_rows()
        if not rows:
            return
        self.table.selectRow(rows[0]); self.table.setFocus()
        if len(rows) == 1 and self.filter.text().strip():
            self.edit_case()

    def _filter_down(self):
        rows = self._visible_case_rows()
        if rows:
            self.table.selectRow(rows[0]); self.table.setFocus()

    def delete_case(self):
        cid = self.current_id()
        if cid is None:
            return
        c = self.db.case(cid)
        if QMessageBox.question(self, "Удаление", f"Удалить дело {c['number'] or c['uid']} ({c['client'] or 'без доверителя'}) из программы?\n"
                                "Файлы в папке дела не удаляются.") == QMessageBox.Yes:
            self.db.delete_case(cid)
            self.refresh()

    def open_url(self):
        cid = self.current_id()
        if cid is None:
            return
        url = self.db.case(cid)["url"]
        if not url:
            QMessageBox.information(self, "Нет ссылки", "Для этого дела не указана ссылка на карточку.")
            return
        from .browser import open_url
        open_url(url, self.db)

    def sort_inbox(self):
        """Разбор «_ВХОДЯЩИХ» привязанной папки выбранного дела по разделам."""
        from . import inbox as IB
        cid = self.current_id()
        c = self.db.case(cid) if cid is not None else None
        own = IB.own_folder(c) if c is not None else None
        if own is None:
            QMessageBox.information(self, "Разбор «Входящих»", "К делу не привязана папка материалов (окно «Папки дел»).")
            return
        r = IB.sort_folder(own, self.db)
        if r.get("busy"):
            QMessageBox.information(self, "Разбор «Входящих»", "Папку сейчас разбирает другой компьютер — повторите позже.")
            return
        msg = (f"Перенесено файлов: {r.get('moved', 0)}\nДубликатов: {r.get('duplicates', 0)}\n"
               f"Осталось во «Входящих»: {r.get('left_in_inbox', 0)}")
        if r.get("left_in_inbox"):
            msg += "\n\nПредложения — в «_ОПИСЬ\\Предложения по входящим.txt»."
        if r.get("rollback"):
            msg += "\nОтменить разбор: «_ОПИСЬ\\" + Path(r["rollback"]).name + "» (правая кнопка → Выполнить с помощью PowerShell)."
        if r.get("errors"):
            msg += "\n\nОшибки:\n" + "\n".join(r["errors"][:10])
        if r.get("moved") or r.get("duplicates"):
            self.db.add_change(cid, f"Разобраны «Входящие» папки дела: перенесено {r.get('moved', 0)}, "
                                    f"дубликатов {r.get('duplicates', 0)}", "Документ")
        QMessageBox.information(self, "Разбор «Входящих»", msg)

    def open_folder(self):
        cid = self.current_id()
        if cid is None:
            return
        from .monitor import case_folder
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(case_folder(self.db.case(cid)))))

    # --- проверка на сайтах судов ---
    def captcha_case_ids(self, site):
        """Затронутые дела из снимка последнего refresh, без чтения скрытых case_ids ядра."""
        return [cid for cid, status in self._captcha_status.items()
                if status.get("site") == site and status.get("text")]

    def check_all(self):
        ids = [c["id"] for c in self.db.cases() if c["monitored"]]
        self._check(ids)

    def check_selected(self):
        cid = self.current_id()
        if cid is not None:
            self._check([cid])

    def _check(self, ids):
        if not ids:
            QMessageBox.information(self, "Проверка", "Нет дел, отмеченных для отслеживания."); return
        if not self.svc.run_check(ids):
            QMessageBox.information(self, "Проверка", self.svc.check_refusal_text()); return   # причина - от службы (W5-A)
        self.window().statusBar().showMessage(f"Выполняется проверка дел: {len(ids)}…")

    def _status(self, text, ms=0):
        w = self.window()
        if hasattr(w, "statusBar"):           # вкладка может быть показана и вне главного окна
            w.statusBar().showMessage(text, ms)

    def check_done(self, res):
        self.refresh()
        partial = res.get("partial", [])
        waiting = res.get("waiting", [])
        coverage = f"Проверено дел: {res['checked']}; неполно: {len(partial)}." + (f" Ожидают проверки браузера: {len(waiting)}." if waiting else "")
        if res.get("source") != "программа":
            self._status(f"Плановая проверка ({res.get('source')}): {coverage} "
                         f"Изменений {len(res['changes'])}; ошибок {len(res.get('errors', []))}.")
            return
        self._status(f"{coverage} Изменений: {len(res['changes'])}.")
        lines = []
        if res["changes"]:
            lines.append("ИЗМЕНЕНИЯ:")
            lines += [f"• {x[0]} [{x[1] or '—'}]: {x[2]}" for x in res["changes"]]
        if res["need_card"]:
            from .monitor import case_label
            lines.append("")
            lines.append("НЕ УДАЛОСЬ ОТКРЫТЬ КАРТОЧКУ ДЕЛА НА САЙТЕ СУДА:")
            for cid in res["need_card"]:
                c = self.db.case(cid)
                if c:
                    lines.append(f"• {case_label(c)}")
            lines.append("Что сделать: откройте карточку дела (двойной щелчок; такие дела отмечены «✗ сбой» в столбце "
                         "«Проверка», их показывает фильтр «Показать: Сбои проверки») и вставьте в поле «Ссылка на карточку» "
                         "адрес страницы дела с сайта суда, затем нажмите «Заполнить с сайта суда». Либо выделите дело и "
                         "нажмите «Найти карточку на сайте» — программа найдёт его по номеру или УИД (понадобится ввести "
                         "проверочный код с картинки).")
        if waiting:
            lines.append(f"ОЖИДАЮТ РУЧНОЙ ПРОВЕРКИ БРАУЗЕРА: {len(waiting)} дел. Проверка не завершена.")
        if partial:
            lines.append("")
            lines.append("НЕПОЛНАЯ ПРОВЕРКА (прежние сведения могут быть неактуальны):")
            lines += [f"• {e}" for e in partial]
        if res["errors"]:
            lines.append("")
            lines.append("ОШИБКИ:")
            lines += [f"• {e}" for e in res["errors"]]
        if not lines:
            lines = ["Изменений не выявлено."]
        box = QMessageBox(self); box.setWindowTitle("Результат проверки")
        box.setText(coverage)
        box.setDetailedText("\n".join(lines)) if len(lines) > 12 else box.setInformativeText("\n".join(lines))
        show_window(box)

    def show_events(self):
        cid = self.current_id()
        if cid is not None:
            from .ui_check import EventsDialog
            show_window(EventsDialog(self.db, cid, self), key=("events", cid))

    def find_card(self):
        cid = self.current_id()
        if cid is None:
            return
        from .ui_check import find_card_interactive
        if find_card_interactive(self, self.db, cid, on_bound=lambda: self._check([cid])):
            self._check([cid])

    def find_appeal(self):
        """Поиск дела во всех инстанциях по УИД (без капчи)."""
        cid = self.current_id()
        if cid is None:
            return
        from PySide6.QtWidgets import QApplication
        from . import monitor, sudrf
        from .ui_instance_results import show_instance_results
        c = self.db.case(cid)
        from . import kad_navigation as KN
        court = self.db.court(c["court_id"]) if c["court_id"] else None
        if KN.is_kad_case(c, court):
            from .ui_check import show_kad_instances
            show_kad_instances(self, self.db, c)
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            try:
                found, errors = monitor.find_all_instances(sudrf.Session(), self.db, c)
            finally:
                QApplication.restoreOverrideCursor()
        except sudrf.SudrfError as ex:
            QMessageBox.warning(self, "Поиск в других инстанциях", str(ex))
            return
        if not show_instance_results(self, found, errors):
            return
        ids = [monitor.add_linked_case(self.db, c, court, url, card) for court, url, card in found]
        self.refresh()
        self._check(ids)

    def ai_helper(self):
        """ИИ-помощник: разговор о делах и о программе; может изменять карточки и готовить документы."""
        if self._block_off("ai", "ИИ-помощник"):
            return
        from .ui_assistant import AssistantWindow
        show_window(AssistantWindow(self.db, self, self), key="assistant")

    def case_parties(self):
        """Сведения об участниках дела (окно «Стороны спора»)."""
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Стороны спора", "Выберите дело в списке."); return
        from .ui_case_parties import PartiesWindow
        show_window(PartiesWindow(self.db, cid, self), key=("parties", cid))

    def case_clients(self):
        from .ui_client_directory_integration import open_case_clients
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Клиенты", "Выберите дело в списке."); return
        open_case_clients(self, self.db, cid, source_current=lambda: self.current_id() == cid)

    def hearing_plan(self):
        """План подготовки к заседанию: действия по делу (из анализа ИИ и добавленные вручную)."""
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "План к заседанию", "Выберите дело в списке."); return
        from .ui_plan import PlanDialog
        show_window(PlanDialog(self.db, cid, self), on_close=lambda _d: self.refresh(), key=("plan", cid))

    def case_brief(self):
        """Сводка по делу в Markdown: ИИ-помощник читает только новые файлы и дополняет «Анализ дела.md»."""
        if self._block_off("ai", "ИИ-помощник"):
            return
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Анализ дела", "Выберите дело в списке."); return
        from . import ai_policy
        if ai_policy.commercial():
            from .ui_ai import AIDialog
            w = show_window(AIDialog(self.db, cid, self), key=("ai", cid))
            w.task_text.setPlainText("Подготовь проект сводки по делу на основании выбранных материалов. "
                                     "Выдели хронологию, позиции сторон, сроки и план к заседанию. "
                                     "Не выдумывай отсутствующие сведения. Сохранение и изменения выполнит пользователь.")
            return
        c = self.db.case(cid)
        from .ui_assistant import AssistantWindow
        w = show_window(AssistantWindow(self.db, self, self), key="assistant")
        num = (c["number"] or c["uid"] or "").split("~")[0].strip()
        w.input.setPlainText(f"Подготовь или дополни сводку «Анализ дела.md» по делу № {num} (case_id {cid}): вызови "
                             "brief_status, прочитай только новые и изменённые файлы и судебные акты, дополни сводку и "
                             "сохрани её через save_brief; план действий к ближайшему заседанию запиши через "
                             "set_hearing_plan; сведения о сторонах из материалов внеси в карточку «Стороны спора» "
                             "через set_party (дополняя имеющиеся записи, без выдумывания недостающего).")
        w.ask()

    def ai_document(self):
        """Подготовка документа по делу на основе материалов папки дела (задачи-шаблоны)."""
        if self._block_off("ai", "ИИ-помощник"):
            return
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Документ по делу (ИИ)", "Выберите дело в списке."); return
        from .ui_ai import AIDialog
        show_window(AIDialog(self.db, cid, self), key=("ai", cid))

    def consultant(self):
        """Поиск в СПС КонсультантПлюс (отдельное окно)."""
        if self._block_off("consultant", "КонсультантПлюс"):
            return
        from .ui_consultant import open_window
        open_window(self.db, self)

    def phonebook(self):
        """Телефонный справочник судов (отдельное окно) — сразу на суде выбранного дела."""
        from .ui_phonebook import open_window
        cid = self.current_id()
        court = None
        if cid is not None:
            r = self.db.conn.execute("SELECT court_id FROM cases WHERE id = ?", (cid,)).fetchone()
            court = r["court_id"] if r else None
        w = open_window(self.db, self.svc, self, court)
        _show_last_phonebook(w, getattr(self.window(), "_last_text", {}).get("phonebook", ""))

    def uid_report(self):
        """Сводный отчёт (Word) по делу во всех инстанциях — с общей хронологией и текстами судебных актов."""
        cid = self.current_id()
        if cid is None:
            QMessageBox.information(self, "Сводный отчёт", "Выберите дело в списке."); return
        from PySide6.QtWidgets import QApplication
        from . import dossier
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            path = dossier.make_report(self.db, cid)
        except Exception as ex:  # noqa
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Сводный отчёт", f"Не удалось сформировать отчёт: {ex}"); return
        QApplication.restoreOverrideCursor()
        self.window().statusBar().showMessage(f"Сводный отчёт сохранён: {path}", 20000)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_chain(self):
        cid = self.current_id()
        if cid is not None:
            show_window(ChainDialog(self.db, cid, self), on_close=lambda _d: self.refresh(), key=("chain", cid))

    def link_case(self):
        from . import chains as CH
        cid = self.current_id()
        if cid is None:
            return
        c = self.db.case(cid)
        others = [x for x in self.db.cases() if x["id"] != cid]
        from PySide6.QtWidgets import QInputDialog
        labels = [f"{x['number'] or x['uid'] or 'без номера'} — {x['court_name'] or ''} — {x['client'] or ''} [{x['id']}]" for x in others]
        choice, ok = QInputDialog.getItem(self, "Связать с делом",
                                          f"Дело {c['number'] or c['uid']} — одно и то же дело в другой инстанции с:", labels, 0, False)
        if not ok:
            return
        other = others[labels.index(choice)]
        ms, _ = CH.members(self.db, other["id"])
        CH.link(self.db, [cid] + [m["id"] for m in ms])
        self.refresh()

    def unlink_case(self):
        from . import chains as CH
        cid = self.current_id()
        if cid is None:
            return
        if QMessageBox.question(self, "Отвязать", "Исключить дело из цепочки? Автоматическое связывание для него "
                                "будет отключено (вернуть можно кнопкой «Связать с делом…»).") == QMessageBox.Yes:
            CH.unlink(self.db, cid)
            self.refresh()

    def doc_search(self):
        """Окно «Поиск по документам»: поиск по содержимому материалов всех дел (включая распознанные сканы).
        Если компонент ещё не установлен - предложить скачать его (с согласия пользователя)."""
        from . import docsearch
        if docsearch.outdated():
            ok = QMessageBox.question(
                self, "Поиск по документам",
                "Доступна новая версия компонента «Поиск по документам» "
                f"(загрузка около {docsearch.BUNDLE_SIZE_MB} МБ, файл проверяется по контрольной сумме).\n\n"
                "Обновить сейчас? Если отказаться, будет открыта установленная версия.")
            if ok == QMessageBox.Yes and not self._install_docsearch():
                return
        if not docsearch.available():
            if not docsearch.installable():
                QMessageBox.information(self, "Поиск по документам", "Компонент недоступен в этой версии программы.")
                return
            ok = QMessageBox.question(
                self, "Поиск по документам",
                "Компонент «Поиск по документам» ещё не установлен.\n\n"
                f"Он ищет по содержимому всех документов в папках дел, распознаёт сканы на русском языке и "
                f"поддерживает смысловой поиск. Размер загрузки - около {docsearch.BUNDLE_SIZE_MB} МБ "
                "(программы, распознавание текста и модель поиска по смыслу), файл проверяется по контрольной "
                "сумме. Индекс хранится на этом компьютере вне OneDrive; в интернет компонент не обращается.\n\n"
                "Скачать и установить?")
            if ok != QMessageBox.Yes:
                return
            if not self._install_docsearch():
                return
        try:
            docsearch.open_window(self.db)
        except Exception as ex:  # noqa
            QMessageBox.warning(self, "Поиск по документам", str(ex))

    def _install_docsearch(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtWidgets import QProgressDialog
        from . import docsearch
        dlg = QProgressDialog("Загрузка компонента «Поиск по документам»…", None, 0, 100, self)
        dlg.setWindowTitle("Поиск по документам"); dlg.setMinimumDuration(0); dlg.setAutoClose(False)
        state = {"done": 0, "total": 0, "error": None, "finished": False}

        def work():
            try:
                docsearch.install(lambda d, t: state.update(done=d, total=t))
            except Exception as ex:  # noqa
                state["error"] = ex
            state["finished"] = True

        from . import ui_jobs
        ui_jobs.start(work)
        loop = QEventLoop()
        timer = QTimer(); timer.setInterval(200)

        def tick():
            if state["total"]:
                dlg.setValue(int(state["done"] * 100 / state["total"]))
                dlg.setLabelText(f"Загрузка компонента «Поиск по документам»: "
                                 f"{state['done'] // 2**20} из {state['total'] // 2**20} МБ")
            if state["finished"]:
                timer.stop(); loop.quit()
        timer.timeout.connect(tick); timer.start()
        dlg.show(); loop.exec(); dlg.close()
        if state["error"] is not None:
            QMessageBox.warning(self, "Поиск по документам", f"Компонент не установлен: {state['error']}")
            return False
        QMessageBox.information(self, "Векторный поиск",
                                "Компонент установлен. Индексация начнётся только при открытии векторного поиска; "
                                "первое распознавание сканов может занять продолжительное время.")
        return True

    def search_cases(self):
        from .ui_check import SearchDialog
        d = SearchDialog(self.db, self)
        d.add_requested.connect(self._add_from_search)
        show_window(d, key="search")

    def _add_from_search(self, pre):
        def save(d):
            cid = self.db.save_case(d.result_data)
            self.refresh()
            self._check([cid])
        from .ui_case_dialog import CaseDialog
        show_window(CaseDialog(self.db, parent=self, prefill=pre), on_accept=save)

    def export_ics(self):
        """Заседания и процессуальные сроки — файлом .ics для Outlook, Календаря Windows или iPhone."""
        from . import calendar_sync as CAL
        path, _ = QFileDialog.getSaveFileName(self, "Заседания и сроки в календарь", str(app_dir() / "Судебные дела.ics"),
                                              "Календарь (*.ics)")
        if not path:
            return
        try:
            with open(path, "wb") as f:
                f.write(CAL.ics_bytes(self.db))
        except OSError as ex:
            QMessageBox.warning(self, "Календарь", f"Не удалось сохранить файл: {ex}"); return
        if QMessageBox.question(self, "Календарь", "Файл сохранён. Открыть его сейчас (события будут предложены к "
                                "добавлению в календарь по умолчанию — Outlook или «Календарь» Windows)?\n\n"
                                "На iPhone: команда /ics в Telegram-боте присылает тот же файл.") == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def export_excel(self):
        default = str(app_dir() / f"Реестр дел {datetime.now():%Y-%m-%d}.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Выгрузка в Excel", default, "Excel (*.xlsx)")
        if not path:
            return
        from .export import export
        try:
            export(self.db, path)
        except PermissionError:
            QMessageBox.warning(self, "Ошибка", "Файл открыт в другой программе. Закройте его и повторите.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class ChainDialog(QDialog):
    """Дело во всех инстанциях: сведения и движение каждой инстанции."""

    def __init__(self, db, case_id, parent=None):
        super().__init__(parent)
        from . import chains as CH
        ms, basis = CH.members(db, case_id)
        self.setWindowTitle(f"Цепочка дела — {ms[0]['client'] or ''}")
        lay = QVBoxLayout(self)
        uid = next((m["uid"] for m in ms if m["uid"]), "")
        lay.addWidget(QLabel(f"<b>{ms[0]['client'] or ''}</b>  УИД: {uid or 'не известен'}<br>{ms[0]['parties'] or ''}"))
        tabs = QTabWidget()
        for m in ms:
            w = QWidget(); v = QVBoxLayout(w)
            info = (f"<b>{m['court_name'] or ''}</b>, № {m['number'] or '—'}; состояние: {m['state'] or '—'}"
                    + (f"; дата рассмотрения {m['decision_date']}" if m["decision_date"] else "")
                    + (f"<br>Дело первой инстанции: {m['fi_number']} ({m['fi_court'] or ''})" if m["fi_number"] else "")
                    + (f"<br><i>Связь: {CH.BASIS[basis[m['id']]]}</i>" if len(ms) > 1 and m["id"] in basis else ""))
            lbl = QLabel(info); lbl.setWordWrap(True); lbl.setTextFormat(Qt.RichText); v.addWidget(lbl)
            t = QTableWidget(0, 4); t.setHorizontalHeaderLabels(["Дата", "Время", "Событие", "Результат, основание"])
            t.verticalHeader().setVisible(False); t.horizontalHeader().setStretchLastSection(True)
            t.setColumnWidth(0, 90); t.setColumnWidth(1, 55); t.setColumnWidth(2, 380); t.setWordWrap(True)
            evs = db.events(m["id"]); t.setRowCount(len(evs))
            for r, ev in enumerate(evs):
                for col, val in enumerate([ev["event_date"], ev["event_time"], ev["name"], ev["result"]]):
                    t.setItem(r, col, ro_item(val))
            t.resizeRowsToContents(); v.addWidget(t)
            tabs.addTab(w, f"{m['instance'] or '?'}: {m['number'] or ''}")
        tabs.setCurrentIndex(len(ms) - 1)
        lay.addWidget(tabs)
        missing = [x for x in ("Первая инстанция", "Апелляция", "Кассация") if x not in {m["instance"] for m in ms}]
        if missing:
            lay.addWidget(QLabel("В реестре нет: " + ", ".join(x.lower() for x in missing)
                                 + ". Кнопка «Найти во всех инстанциях» ищет их по УИД."))
        b = QDialogButtonBox(QDialogButtonBox.Close); b.button(QDialogButtonBox.Close).setText("Закрыть")
        b.rejected.connect(self.reject); lay.addWidget(b)
        from .ui_common import fit_to_screen
        fit_to_screen(self, 1050, 680)


class CourtDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Новый суд")
        self.name = QLineEdit(); self.region = QLineEdit()
        self.platform = QComboBox()
        for k, v in PLATFORMS.items():
            self.platform.addItem(v, k)
        self.url = QLineEdit(); self.url.setPlaceholderText("https://…")
        f = QFormLayout(self)
        f.addRow("Наименование:", self.name); f.addRow("Регион:", self.region)
        f.addRow("Платформа сайта:", self.platform); f.addRow("Адрес сайта:", self.url)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept); b.rejected.connect(self.reject); f.addRow(b)


def _show_last_phonebook(w, text):
    """Окно справочника, созданное после фонового обновления, показывает его последнее состояние (рецензия W4-A, Р1)."""
    try:
        if text and w is not None and not w.state.text():
            w.state.setText(text)
    except (AttributeError, RuntimeError):
        pass


class CourtsTab(QWidget):
    def __init__(self, db, parent=None, service=None, last_phonebook=""):
        super().__init__(parent)
        from .ui_common import CourtTree, FlowLayout
        self.db = db
        self.svc = service
        self._last_phonebook = last_phonebook or ""
        info = QLabel("Галочки определяют, в каких судах по умолчанию ведётся поиск (галочка группы отмечает или снимает "
                      "все суды группы). Наименование и адрес сайта можно исправить двойным щелчком.")
        info.setWordWrap(True)
        self.tree = CourtTree(db, mode="edit")
        button_row = QWidget()
        btns = FlowLayout(button_row)
        for text, slot in [("Отметить все", lambda: self.tree.set_all(True)), ("Снять все", lambda: self.tree.set_all(False)),
                           ("Развернуть группы", self.tree.expandAll), ("Свернуть группы", self.tree.collapseAll),
                           ("Добавить суд", self.add), ("Удалить суд", self.delete),
                           ("Телефонный справочник судов…", self.phonebook)]:
            b = QPushButton(text); b.clicked.connect(slot); btns.addWidget(b)
        # актуализация адресов сайтов судов выбранного субъекта РФ (через окно браузера программы)
        from .courts_seed import REGION_CODES
        sites_row = QWidget()
        sites = FlowLayout(sites_row)
        region_row = QWidget()
        region_layout = QHBoxLayout(region_row)
        region_layout.setContentsMargins(0, 0, 0, 0)
        self.region = QComboBox()
        self.region.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.region.setMinimumContentsLength(25)
        present = [r["region"] for r in db.conn.execute(
            "SELECT region, COUNT(*) n FROM courts WHERE platform = 'sudrf' GROUP BY region ORDER BY n DESC")]
        for r in [x for x in present if x in REGION_CODES.values()] + sorted(v for v in REGION_CODES.values() if v not in present):
            self.region.addItem(r)
            self.region.setItemData(self.region.count() - 1, r, Qt.ToolTipRole)
        self.region.currentTextChanged.connect(self.region.setToolTip)
        self.region.setToolTip(self.region.currentText())
        self.sites_btn = QPushButton("Актуализировать адреса сайтов судов региона")
        self.sites_btn.clicked.connect(self.actualize_sites)
        self.sites_state = QLabel("")
        region_layout.addWidget(QLabel("Субъект РФ:")); region_layout.addWidget(self.region, 1)
        sites.addWidget(region_row); sites.addWidget(self.sites_btn)
        self.sites_state.setWordWrap(True)
        if self.svc is not None:
            self.svc.sites_status.connect(self.sites_state.setText)
            self.svc.sites_done.connect(self._sites_done)
        # телефонный справочник: последнее состояние фонового обновления, в том числе пришедшее до создания вкладки
        # (вкладка создаётся при первом открытии - рецензия W4-A, Р1)
        self.phonebook_state = QLabel(("Телефонный справочник: " + self._last_phonebook) if self._last_phonebook else "")
        self.phonebook_state.setWordWrap(True)
        self.phonebook_state.setVisible(bool(self._last_phonebook))
        if self.svc is not None:
            self.svc.phonebook_status.connect(self._phonebook_status)
        lay = QVBoxLayout(self); lay.addWidget(info); lay.addWidget(button_row); lay.addWidget(sites_row)
        lay.addWidget(self.sites_state)
        lay.addWidget(self.phonebook_state); lay.addWidget(self.tree)

    def _phonebook_status(self, text):
        self._last_phonebook = text or ""
        self.phonebook_state.setText(("Телефонный справочник: " + text) if text else "")
        self.phonebook_state.setVisible(bool(text))

    def refresh(self):
        self.tree.reload()

    def actualize_sites(self):
        if self.svc is None:
            return
        region = self.region.currentText()
        if self.svc.actualize_sites(region):
            self.sites_btn.setEnabled(False)
            self.sites_state.setText(f"Получаю перечень судов ({region}) в окне браузера программы…")
        else:
            self.sites_state.setText("Актуализация уже выполняется…")

    def _sites_done(self, text, err):
        self.sites_btn.setEnabled(True)
        self.refresh()
        if err:
            self.sites_state.setText("Не выполнено.")
            QMessageBox.warning(self, "Адреса сайтов судов", f"Не удалось актуализировать адреса: {err}")
            return
        self.sites_state.setText("Готово.")
        box = QMessageBox(self); box.setWindowTitle("Адреса сайтов судов")
        box.setText(text.split("\n")[0]); box.setDetailedText(text); box.setInformativeText(
            "\n".join(x for x in text.split("\n")[1:6] if x))
        box.show()

    def phonebook(self):
        from .ui_phonebook import open_window
        it = self.tree.currentItem()
        w = open_window(self.db, self.svc, self, it.data(0, Qt.UserRole) if it else None)
        _show_last_phonebook(w, self._last_phonebook)

    def add(self):
        def save(d):
            if not d.name.text().strip():
                return
            try:
                self.db.add_court(d.name.text().strip(), d.region.text().strip(),
                                  d.platform.currentData(), d.url.text().strip())
            except Exception as e:
                QMessageBox.warning(self, "Ошибка", f"Не удалось добавить суд: {e}")
            self.refresh()
        show_window(CourtDialog(self), on_accept=save)

    def delete(self):
        it = self.tree.currentItem()
        cid = it.data(0, Qt.UserRole) if it else None
        if cid is None:
            return
        if QMessageBox.question(self, "Удаление", f"Удалить «{it.text(0)}» из перечня?") == QMessageBox.Yes:
            try:
                self.db.delete_court(cid)
            except ValueError as e:
                QMessageBox.information(self, "Удаление невозможно", str(e))
            self.refresh()


KIND_COLORS = {
    "Судебный акт": "#E3F4E1", "Назначено заседание": "#FFF3C4", "Дата заседания": "#FFE7B8",
    "Изменено событие": "#E8EEFB", "Удалено событие": "#FBE3E3", "Судебный акт снят с публикации": "#FBE3E3",
    "Судья": "#F1E6FA", "Состояние дела": "#E0F2F4", "Участники": "#F6EEDF", "Ошибка": "#F9D9D9",
    "Результат рассмотрения": "#D9F0D3", "Обжалование": "#E6E1F7", "Исполнительный лист": "#DDEFF7",
    "Сбой проверки": "#F4B8B8", "Проверка восстановлена": "#D5EBD0",
    "Процессуальный срок": "#FFD59A", "ГАС «Правосудие»": "#DCE6F7", "Заседание не назначено": "#FFD59A",
}


def change_kind(ch):
    """Вид изменения; для записей прежних версий (без вида) — по тексту."""
    k = ch["kind"] if "kind" in ch.keys() else None
    if k:
        return k
    d = (ch["description"] or "").lower()
    if d.startswith("сведения о деле загружены"):
        return "Первая загрузка"
    if "судебный акт" in d:
        return "Судебный акт"
    if d.startswith("суд уточнён"):
        return "Суд"
    if "не удалось" in d:
        return "Ошибка"
    return "Новое событие"


JOURNAL_KINDS = ["Новое событие", "Назначено заседание", "Дата заседания", "Заседание не назначено", "Изменено событие", "Удалено событие",
                 "Судебный акт", "Судебный акт снят с публикации", "Судья", "Состояние дела", "Участники",
                 "Сведения о деле", "Результат рассмотрения", "Обжалование", "Исполнительный лист", "Номер / УИД", "Суд",
                 "Процессуальный срок", "ГАС «Правосудие»", "Личный кабинет mos-gorsud.ru", "Суммы", "Изменено вручную",
                 "Первая загрузка", "Ошибка", "Сбой проверки", "Проверка восстановлена"]
JOURNAL_HIDDEN_DEFAULT = ("Сбой проверки", "Проверка восстановлена", "Ошибка")
JOURNAL_HEARING_KINDS = ("Назначено заседание", "Дата заседания")


class ChangesTab(QWidget):
    COLS = ["Дата выявления", "Суд", "Номер дела", "Доверитель", "Вид изменения", "Что изменилось"]

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.open_case = None      # задаётся главным окном: переход к карточке дела
        # фильтр по видам изменений: несколько видов сразу, выбор запоминается (по умолчанию скрыты сбои проверки)
        from PySide6.QtWidgets import QMenu, QToolButton
        self.kind_btn = QToolButton(); self.kind_btn.setPopupMode(QToolButton.InstantPopup)
        self.kind_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.kind_btn.setToolTip("Какие виды изменений показывать в журнале. Выбор запоминается; по умолчанию скрыты "
                                 "сбои проверки и восстановление проверки")
        self.kind_menu = QMenu(self.kind_btn)
        self.kind_btn.setMenu(self.kind_menu)
        self.kind_menu.aboutToShow.connect(self._fill_kind_menu)
        self.hidden_note = QLabel(""); self.hidden_note.setStyleSheet("color:#667085")
        self.find = QLineEdit(); self.find.setPlaceholderText("номер дела, доверитель, суд, текст изменения…")
        self.find.textChanged.connect(self.refresh)
        self.find.setToolTip("Enter открывает карточку дела, если найдена одна запись.")
        self.find.returnPressed.connect(self._open_single_match)
        top = QHBoxLayout(); top.addWidget(QLabel("Виды изменений:")); top.addWidget(self.kind_btn)
        top.addWidget(self.hidden_note, 1)
        top.addWidget(QLabel("Найти:")); top.addWidget(self.find, 2)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        for i, w in enumerate([125, 220, 140, 150, 170]):
            self.table.setColumnWidth(i, w)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setToolTip("Двойной щелчок — карточка дела; правая кнопка — другие действия")
        self.table.doubleClicked.connect(lambda *_: self._go("card"))
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table)
        self.refresh()

    def _open_single_match(self):
        q = self.find.text().strip().lower()
        if not q or q != self._refreshed_query:
            return
        if self.table.rowCount() != 1 or self.table.isRowHidden(0):
            return
        item = self.table.item(0, 0)
        cid = item.data(Qt.UserRole) if item is not None else None
        if cid is None:
            return
        self.table.selectRow(0)
        if self.current_case() == cid:
            self._go("card")

    def current_case(self):
        r = self.table.currentRow()
        if r < 0 or not self.table.item(r, 0):
            return None
        return self.table.item(r, 0).data(Qt.UserRole)

    def _go(self, what):
        cid = self.current_case()
        if cid is None:
            return
        if not self.db.case(cid):
            QMessageBox.information(self, "Дело удалено", "Это дело удалено из реестра; запись журнала сохранена для истории.")
            return
        if self.open_case:
            self.open_case(cid, what)

    def _menu(self, pos):
        from PySide6.QtWidgets import QMenu
        if self.current_case() is None:
            return
        m = QMenu(self)
        m.addAction("Открыть карточку дела", lambda: self._go("card"))
        m.addAction("Показать в реестре дел", lambda: self._go("list"))
        m.addAction("Движение дела", lambda: self._go("events"))
        m.addAction("Цепочка дела", lambda: self._go("chain"))
        m.addAction("Открыть на сайте суда", lambda: self._go("site"))
        m.addAction("Папка дела", lambda: self._go("folder"))
        m.exec(self.table.viewport().mapToGlobal(pos))

    # ---- фильтр по видам изменений
    def hidden_kinds(self):
        import json
        raw = self.db.get_setting("journal_hidden_kinds", None)
        if raw is None:
            return set(JOURNAL_HIDDEN_DEFAULT)
        try:
            return set(json.loads(raw or "[]"))
        except ValueError:
            return set(JOURNAL_HIDDEN_DEFAULT)

    def set_hidden_kinds(self, kinds):
        import json
        self.db.set_setting("journal_hidden_kinds", json.dumps(sorted(kinds), ensure_ascii=False))
        self.refresh()

    def _all_kinds(self):
        seen = list(JOURNAL_KINDS)
        for k in getattr(self, "_kinds_present", []):
            if k not in seen:
                seen.append(k)
        return seen

    def _fill_kind_menu(self):
        from PySide6.QtWidgets import QCheckBox, QWidgetAction
        m = self.kind_menu
        m.clear()
        hidden = self.hidden_kinds()
        counts = getattr(self, "_kind_counts", {})
        m.addAction("Показать все виды", lambda: self.set_hidden_kinds(set()))
        m.addAction("По умолчанию (без сбоев проверки)", lambda: self.set_hidden_kinds(set(JOURNAL_HIDDEN_DEFAULT)))
        m.addAction("Только заседания (назначено, дата, беседа)",
                    lambda: self.set_hidden_kinds(set(self._all_kinds()) - set(JOURNAL_HEARING_KINDS)))
        m.addAction("Скрыть все", lambda: self.set_hidden_kinds(set(self._all_kinds())))
        m.addSeparator()
        for k in self._all_kinds():
            cb = QCheckBox(f"{k}" + (f"  ({counts[k]})" if counts.get(k) else ""))
            cb.setChecked(k not in hidden)
            cb.setStyleSheet("QCheckBox { padding: 3px 12px; }")
            cb.toggled.connect(lambda on, k=k: self._toggle_kind(k, on))
            wa = QWidgetAction(m); wa.setDefaultWidget(cb)
            m.addAction(wa)

    def _toggle_kind(self, kind, on):
        hidden = self.hidden_kinds()
        (hidden.discard if on else hidden.add)(kind)
        self.set_hidden_kinds(hidden)

    def refresh(self):
        self._refreshed_query = None
        from . import theme
        hidden = self.hidden_kinds()
        q = self.find.text().strip().lower()
        rows, counts, skipped = [], {}, 0
        for ch in self.db.changes(2000):
            k = change_kind(ch)
            counts[k] = counts.get(k, 0) + 1
            if k in hidden:
                skipped += 1
                continue
            if q and q not in " ".join(str(x or "") for x in (ch["number"], ch["client"], ch["court_name"], ch["description"])).lower():
                continue
            rows.append((ch, k))
        self._kind_counts, self._kinds_present = counts, list(counts)
        shown_kinds = [k for k in self._all_kinds() if k not in hidden]
        total = len(self._all_kinds())
        self.kind_btn.setText("все" if not hidden else f"выбрано {len(shown_kinds)} из {total}")
        self.hidden_note.setText(f"скрыто записей: {skipped}" if skipped else "")
        self.hidden_note.setToolTip("Скрытые виды: " + ", ".join(sorted(hidden)) if hidden else "")
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, (ch, k) in enumerate(rows):
            text = ch["description"] or ""
            if text.startswith(k + ": "):
                text = text[len(k) + 2:]
            for col, v in enumerate([ch["detected_at"], ch["court_name"], ch["number"], ch["client"], k, text]):
                it = ro_item(v, ch["case_id"])
                if col == 4:
                    f = it.font(); f.setBold(True); it.setFont(f)
                bg = theme.kind_color(k, KIND_COLORS.get(k))
                if bg:
                    it.setBackground(QBrush(QColor(bg)))
                if col == 5:
                    it.setToolTip(text)
                self.table.setItem(r, col, it)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.DescendingOrder)
        if hasattr(self, "_desktop"):
            self._desktop.journal_updated()
        self._refreshed_query = q


class LazyTab(QWidget):
    """Вкладка главного окна, содержимое которой создаётся при первом открытии (или при первом обращении из кода
    через build): модуль вкладки и его библиотеки не загружаются при запуске окна (план 7.2 п. 1, Н1, Н15)."""

    def __init__(self, factory, parent=None):
        super().__init__(parent)
        self._factory = factory
        self.inner = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

    def build(self):
        if self.inner is None:
            try:
                inner = self._factory()
            except Exception as e:
                # содержимое не создалось: показываем причину во вкладке, фабрику сохраняем - следующее открытие
                # вкладки повторит попытку (раньше фабрика терялась и вкладка оставалась пустой навсегда)
                if getattr(self, "_err", None) is None:
                    from PySide6.QtWidgets import QLabel
                    self._err = QLabel()
                    self._err.setWordWrap(True)
                    self.layout().addWidget(self._err)
                self._err.setText(f"Не удалось открыть вкладку: {e}\nПодробности - в файле error.log. "
                                  "Откройте вкладку ещё раз; если ошибка повторяется, сообщите разработчику.")
                raise
            self.inner = inner
            self._factory = None
            if getattr(self, "_err", None) is not None:
                self._err.deleteLater()
                self._err = None
            self.layout().addWidget(self.inner)
        return self.inner

    def refresh(self):
        """Переход на вкладку (MainWindow._tab_changed): создать содержимое и обновить, как обычную вкладку."""
        w = self.build()
        if hasattr(w, "refresh"):
            w.refresh()

    def showEvent(self, e):
        self.build()
        super().showEvent(e)


class _WorkspaceBrandLabel(QLabel):
    """Keep the full accessible brand; use a shorter visible title when narrow."""

    def __init__(self, full, compact):
        super().__init__(full)
        self._full, self._compact = full, compact
        self.setToolTip(full)
        self.setAccessibleName(full)

    def _hint_for(self, hint, text):
        metrics = self.fontMetrics()
        hint.setWidth(max(0, hint.width() + metrics.horizontalAdvance(text)
                          - metrics.horizontalAdvance(self.text())))
        return hint

    def sizeHint(self):
        hint = super().sizeHint()
        return self._hint_for(hint, self._full) if hasattr(self, "_full") else hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return self._hint_for(hint, self._compact) if hasattr(self, "_compact") else hint

    def _fit_title(self):
        if not hasattr(self, "_full"):
            return
        available = self.contentsRect().width() - 2 * self.margin()
        text = self._full if self.fontMetrics().horizontalAdvance(self._full) <= available else self._compact
        if text != self.text():
            self.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_title()

    def changeEvent(self, event):
        super().changeEvent(event)
        self._fit_title()


class MainWindow(QMainWindow):
    # вкладки «Настройки», «ГАС», «Мосгорсуд», «Суды» создаются при первом открытии (LazyTab); свойства - для кода,
    # которому нужна сама вкладка (создают её при первом обращении)
    @property
    def settings_tab(self):
        return self._lazy_tab("settings")

    @property
    def gas_tab(self):
        return self._lazy_tab("gas")

    @property
    def mos_tab(self):
        return self._lazy_tab("mos")

    def _lazy_tab(self, key):
        lt = self._lazy_tabs.get(key)
        return lt.build() if lt is not None else None

    def _lazy_built(self, key):
        lt = self._lazy_tabs.get(key)
        return lt.inner if lt is not None else None

    def _remember(self, key, text):
        """Последний текст состояния (бот, ГАС, Мосгорсуд): вкладка, созданная позже, покажет его, как показала бы
        вкладка, созданная при запуске."""
        self._last_text[key] = text

    def _make_gas_tab(self):
        from .ui_gas import GasTab
        t = GasTab(self.db, self.svc)
        t.open_case = self.open_case_from_journal
        if self._last_text.get("gas"):
            t._status(self._last_text["gas"])
        return t

    def _make_mos_tab(self):
        from .ui_mos import MosTab
        t = MosTab(self.db, self.svc)
        t.open_case = self.open_case_from_journal
        if self._last_text.get("mos"):
            t.state.setText(self._last_text["mos"])
        return t

    def _make_calendar_tab(self):
        from .ui_calendar_tab import CalendarTab
        from PySide6.QtWidgets import QApplication
        t = CalendarTab(self.db, self._open_case_from_calendar)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(t.close_calendar)
        return t

    def _calendar_widget_visibility(self, visible):
        action = getattr(self, "calendar_widget_action", None)
        if action is not None:
            old = action.blockSignals(True)
            action.setChecked(bool(visible))
            action.blockSignals(old)
        calendar = self._lazy_built("calendar")
        if getattr(self, "_quit", False) or (calendar is not None and calendar._closed):
            return
        try:
            value = "1" if visible else "0"
            if visible:
                from .calendar_local import unlocked_owner
                owner = unlocked_owner(self.db)
                if self.db.get_setting("calendar_widget_owner", "") != owner:
                    self.db.set_setting("calendar_widget_owner", owner)
            if self.db.get_setting("calendar_widget_visible", "0") != value:
                self.db.set_setting("calendar_widget_visible", value)
        except Exception:
            pass

    def _open_calendar_from_widget(self):
        from . import license as LIC
        if not LIC.ui_allowed(self.db) or getattr(self, "_commercial_switch", None) is not None:
            return
        self.show_normal()
        self.tabs.setCurrentWidget(self._lazy_tabs["calendar"])

    def _toggle_calendar_widget(self, visible):
        """One optional top-level QWidget, sharing the lazy calendar controller."""
        widget = getattr(self, "_calendar_widget", None)
        if not visible:
            if widget is not None:
                widget.hide()
            self._calendar_widget_visibility(False)
            return
        from . import license as LIC
        if not LIC.ui_allowed(self.db) or getattr(self, "_commercial_switch", None) is not None:
            self._calendar_widget_visibility(False)
            return
        try:
            if widget is None:
                from .ui_calendar_widget import DesktopCalendarWidget
                from PySide6.QtWidgets import QApplication
                calendar = self._lazy_tab("calendar")
                widget = DesktopCalendarWidget(calendar, self.db, self._open_calendar_from_widget)
                self._calendar_widget = widget
                widget.visibilityChanged.connect(self._calendar_widget_visibility)
                app = QApplication.instance()
                if app is not None:
                    app.aboutToQuit.connect(widget.shutdown)
            widget.showNormal()
            self._calendar_widget_visibility(True)
        except Exception:
            self._calendar_widget_visibility(False)
            self.statusBar().showMessage("Не удалось открыть виджет календаря.")

    def _calendar_dirty(self, *_):
        t = self._lazy_built("calendar")
        if t is not None:
            t.mark_dirty()

    def _calendar_synced(self, result):
        if result.get("applied"):
            self._calendar_dirty()

    def _open_case_from_calendar(self, cid, identity):
        # Do not reuse the journal helper: it may continue after a failed
        # row selection. A calendar action must never open the previous case.
        from .ui_calendar_tab import exact_case_id
        from . import license as LIC
        if not LIC.ui_allowed(self.db) or exact_case_id(self.db, str(cid), identity) != cid:
            self.statusBar().showMessage("Карточка дела недоступна. Обновите календарь.")
            return
        self.show_normal()
        ct = self.cases_tab
        self.tabs.setCurrentWidget(ct)
        if (not ct.select_case(cid) or ct.current_id() != cid or
                exact_case_id(self.db, str(cid), identity) != cid):
            self.statusBar().showMessage("Не удалось точно выбрать дело. Карточка не открыта.")
            return
        ct.edit_case()

    def open_personal_cabinet(self):
        """Shortcut to the existing native account panel (not the browser)."""
        from . import license as LIC
        if not LIC.COMMERCIAL_BUILD:
            return
        if not LIC.ui_allowed(self.db):
            self.enforce_license_lock()
            return
        self.tabs.setCurrentWidget(self._lazy_tabs["settings"])
        panel = self.settings_tab
        if panel is not None:
            panel.open_personal_cabinet()

    def _make_settings_tab(self):
        from .ui_settings import SettingsTab
        t = SettingsTab(self.db, self.svc)
        if self._last_text.get("status"):
            t.status.setText(self._last_text["status"])
        return t

    def __init__(self, db):
        super().__init__()
        self.db = db
        self.setWindowTitle(self._workspace_title())
        self.svc = Service(db)
        try:                                   # окно ввода одноразового кода Госуслуг при входе на порталы
            from . import ui_otp
            self._otp_asker = ui_otp.install(self)
        except Exception:  # noqa - без него код вводится в окне браузера, как раньше
            self._otp_asker = None
        self._lazy_tabs, self._last_text = {}, {}
        self.svc.status.connect(lambda t: self._remember("status", t))
        self.svc.gas_status.connect(lambda t: self._remember("gas", t))
        self.svc.mos_status.connect(lambda t: self._remember("mos", t))
        self.svc.phonebook_status.connect(lambda t: self._remember("phonebook", t))
        from . import theme
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            from .ui_client_directory_integration import ClientDirectoryRegistry
            self.client_registry = ClientDirectoryRegistry(self, db)
        # The launcher's license preflight and show_normal remain authoritative.
        desktop = LIC.COMMERCIAL_BUILD and LIC.ui_allowed(db)
        compact_nav = desktop or theme.current() in ("fluent_light", "courtmonitor_light")
        if compact_nav:
            from .ui_compact_navigation import CompactTabs
            self.tabs = CompactTabs()
        else:
            self.tabs = QTabWidget()
        self.cases_tab = CasesTab(db, self.svc, desktop=True) if desktop else CasesTab(db, self.svc)
        self.changes_tab = ChangesTab(db)
        self.tabs.addTab(self.cases_tab, "Дела")
        self.tabs.addTab(self.changes_tab, "Журнал изменений")
        from .ui_deadlines import DeadlinesTab
        self.deadlines_tab = DeadlinesTab(db)
        self.deadlines_tab.open_case = self.open_case_from_journal
        self.svc.synced.connect(lambda r: (self.cases_tab.refresh(), self.deadlines_tab.refresh()) if r.get("applied") else None)
        self.svc.deadlines_done.connect(self.deadlines_tab.refresh)
        self.svc.deadlines_done.connect(self.cases_tab.refresh)
        self.tabs.addTab(self.deadlines_tab, "Сроки")
        if blocks.block_enabled(db, "portals"):   # блок «Личные кабинеты» отключён — вкладки скрыты
            self._lazy_tabs["gas"] = LazyTab(self._make_gas_tab)
            self.tabs.addTab(self._lazy_tabs["gas"], "ГАС «Правосудие»")
            self._lazy_tabs["mos"] = LazyTab(self._make_mos_tab)
            self.tabs.addTab(self._lazy_tabs["mos"], "Мосгорсуд")
        if blocks.block_enabled(db, "phonebook"):  # блок «Телефонные справочники» отключён — вкладка «Суды» скрыта
            self._lazy_tabs["courts"] = LazyTab(lambda: CourtsTab(db, service=self.svc,
                                                                  last_phonebook=self._last_text.get("phonebook", "")))
            self.tabs.addTab(self._lazy_tabs["courts"], "Суды")
        self._lazy_tabs["settings"] = LazyTab(self._make_settings_tab)
        self.tabs.addTab(self._lazy_tabs["settings"], "Настройки")
        if LIC.COMMERCIAL_BUILD:
            self.b_personal_cabinet = QPushButton("Личный кабинет")
            self.b_personal_cabinet.setToolTip("Открыть личный кабинет CourtMonitor внутри программы")
            self.b_personal_cabinet.clicked.connect(self.open_personal_cabinet)
            if not compact_nav:
                self.tabs.setCornerWidget(self.b_personal_cabinet, Qt.TopRightCorner)
        # Existing Alt+ indexes remain unchanged. No calendar module/DB until opened.
        self._lazy_tabs["calendar"] = LazyTab(self._make_calendar_tab)
        self.tabs.addTab(self._lazy_tabs["calendar"], "Календарь")
        if LIC.COMMERCIAL_BUILD:
            from .ui_client_directory_integration import ClientDirectoryPage
            self.clients_page = ClientDirectoryPage(self.client_registry)
            self.tabs.addTab(self.clients_page, "Клиенты")
        self.svc.checked.connect(self._calendar_dirty)
        self.svc.deadlines_done.connect(self._calendar_dirty)
        self.svc.mos_done.connect(self._calendar_dirty)
        self.svc.gas_done.connect(self._calendar_dirty)
        self.svc.synced.connect(self._calendar_synced)
        self.tabs.currentChanged.connect(self._tab_changed)
        from . import hotkeys as HK
        for i in range(min(self.tabs.count(), 9)):       # Alt+1 … Alt+9 — вкладки главного окна
            HK.bind(self, f"Alt+{i + 1}", lambda i=i: self.tabs.setCurrentIndex(i))
            self.tabs.setTabToolTip(i, HK.native(f"Alt+{i + 1}"))
        HK.bind(self, "Ctrl+/", lambda: HK.show_help(self))
        self.changes_tab.open_case = self.open_case_from_journal
        from . import icons, theme
        from PySide6.QtCore import QSize
        brand = theme.is_branded()
        for i in range(self.tabs.count()):
            name = {"Дела": "cases", "Журнал изменений": "journal", "Сроки": "calendar", "ГАС «Правосудие»": "web",
                    "Мосгорсуд": "web", "Суды": "courts", "Настройки": "settings", "Календарь": "calendar", "Клиенты": "person_search"}.get(self.tabs.tabText(i))
            if name:
                self.tabs.setTabIcon(i, icons.icon(name))
        self.tabs.setIconSize(QSize(16, 16))
        if brand or desktop:
            self.tabs.setDocumentMode(True)
            central = QWidget(); cl = QVBoxLayout(central); cl.setContentsMargins(0, 0, 0, 0); cl.setSpacing(0)
            if brand:
                cl.addWidget(self._brand_bar())
            if compact_nav:
                from .ui_compact_navigation import CompactNavigation
                self.navigation = CompactNavigation(self.tabs, getattr(self, "b_personal_cabinet", None))
                cl.addWidget(self.navigation, 1)
            else:
                cl.addWidget(self.tabs, 1)
            self.setCentralWidget(central)
            self.cases_tab.on_stats = self._show_stats
            self.cases_tab.refresh()
            self.cases_tab.table.setFocus()
        else:
            self.setCentralWidget(self.tabs)
        self.statusBar().showMessage("Готово")
        self._theme_button()
        self._quit = False
        self._make_tray()
        self.svc.toast.connect(self._toast)
        self._make_captcha_ui()
        from .ui_common import fit_to_screen, wrap_rows
        if desktop:
            # Desktop owns these layouts and changes their direction/order.
            preserve = (self.navigation.button.parentWidget().layout(),
                        *(group.layout() for group in self.cases_tab.responsive_filters.groups))
            wrap_rows(self, preserve=preserve)
            from .ui_desktop_abc import Desktop
            self.cases_tab._deadline_label_day = datetime.now().date()
            self.desktop_abc = Desktop(self)
            self.svc.timer.timeout.connect(self.cases_tab._roll_deadline_labels)
        else:
            wrap_rows(self)
        fit_to_screen(self, 1300, 780, 0.96, 0.92)
        self._restore_window()
        if db.get_setting("claude_desktop") == "1":     # файл программы перенесён — запись в Claude Desktop обновляется
            try:
                from . import claude_desktop as CD
                if CD.status() != "ok":
                    CD.install()
            except Exception:  # noqa
                pass
        if db.get_setting("tg_token") and not self.svc.sync_enabled():
            self.svc.start_bot()        # при совместной работе бота запускает тот компьютер, который его ведёт
        self._announce_update()
        self._start_unpack_watch()
        self._lock_dlg_open = False
        from . import license as LIC
        if LIC.enabled(db):                    # контроль подписки: жёсткая блокировка при неоплате (К1)
            from PySide6.QtCore import QTimer
            self._license_timer = QTimer(self)
            self._license_timer.setInterval(1000 if LIC.COMMERCIAL_BUILD else 300_000)
            self._license_timer.timeout.connect(self.enforce_license_lock)
            self._license_timer.start()
            QTimer.singleShot(0, self.enforce_license_lock)   # и сразу после показа окна при запуске
        # Default is off. Only an explicitly enabled widget is restored.
        if db.get_setting("calendar_widget_visible", "0") == "1":
            try:
                from .calendar_local import unlocked_owner
                if LIC.ui_allowed(db) and db.get_setting("calendar_widget_owner", "") == unlocked_owner(db):
                    self._toggle_calendar_widget(True)
                else:
                    self._calendar_widget_visibility(False)
            except Exception:
                self._calendar_widget_visibility(False)

    def _make_captcha_ui(self):
        from .ui_captcha import CaptchaDialog, CaptchaQueueButton
        self.captcha_button = CaptchaQueueButton(self)
        self.statusBar().insertPermanentWidget(0, self.captcha_button)
        self.captcha_dialog = CaptchaDialog(self)
        self.svc.captcha_changed.connect(self._refresh_captcha)
        self.svc.captcha_status.connect(lambda text: self.statusBar().showMessage(text, 15000))
        self.captcha_button.refresh()

    def _refresh_captcha(self):
        self.cases_tab.refresh()            # обновляет и кэш case_status для видимых строк
        self.captcha_button.refresh()
        self.captcha_dialog.refresh()

    def show_captcha_queue(self):
        self.cases_tab.refresh()            # запрос мог быть создан адаптером после последнего обновления реестра
        self.captcha_dialog.refresh()
        self.captcha_dialog.show()
        self.captcha_dialog.raise_()
        self.captcha_dialog.activateWindow()

    def open_captcha_site(self, site):
        """Одно действие: нужная вкладка на передний план и её существующее открытие страницы."""
        from .ui_captcha import SITE_TABS, open_site_in_browser
        self.show_normal()
        key = SITE_TABS.get(site)
        lazy = self._lazy_tabs.get(key) if key else None
        if lazy is not None:
            self.tabs.setCurrentWidget(lazy)
            inner = lazy.build()
            opener = getattr(inner, "open_site", None)
            if callable(opener):
                opener()
            return True
        return open_site_in_browser(self, site)

    def complete_captcha(self, site):
        """Подтвердить прохождение и продолжить только очередь затронутых дел, без повторного полного обхода."""
        from .captcha_center import CAPTCHA, EXPIRED, SUSPENDED, WAITING
        status = self.svc.captcha.site_status(site)
        if status["state"] not in (WAITING, EXPIRED, SUSPENDED):
            return False                    # повторный щелчок не запускает вторую проверку
        ids = self.cases_tab.captcha_case_ids(site)
        try:
            checkpoint = self.svc.captcha.mark_passed(site)
        except (TypeError, ValueError):
            # Повреждённый JSON не выполняется: продолжение безопасно начнёт с saved ids.
            checkpoint = None
        self._refresh_captcha()
        started = False

        def restore_confirmation():
            # Подтверждение получено, но продолжение не принято. Не теряем
            # очередь источника; следующую попытку подтверждает пользователь.
            self.svc.captcha.request_manual(site, ids, reason=status.get("reason") or CAPTCHA,
                                            checkpoint=checkpoint)
            self._refresh_captcha()

        try:
            if ids:
                if site == "kad" and checkpoint is not None:
                    started = self.svc.run_check(ids, source=f"после проверки браузера: {site}", checkpoint=checkpoint)
                else:
                    # Старые адаптеры и внешние вызовы сохраняют прежнюю сигнатуру.
                    started = self.svc.run_check(ids, source=f"после проверки браузера: {site}")
            elif site == "gas":
                started = self.svc.gas_refresh(manual=True)
            elif site == "mos":
                started = self.svc.mos_refresh(manual=True)
        except Exception:
            # Не скрываем ошибку запуска; ожидание ручного подтверждения
            # остаётся видимым и не создаёт автоматического повторного вызова.
            restore_confirmation()
            raise
        if ids or site in ("gas", "mos"):
            if not started:
                restore_confirmation()
            text = (f"Проверка браузера пройдена: {site}; продолжение запущено" if started else
                    f"Продолжение не запущено: {site} — {self.svc.check_refusal_text()} "
                    "Повторите ручное подтверждение.")
        else:
            text = f"Проверка браузера пройдена: {site}"
        self.statusBar().showMessage(text, 20000)
        return True

    def _hide_owned_license_windows(self):
        """Hide this profile's secondary windows, never other applications.

        A modal dialog alone does not conceal modeless windows on another
        monitor. Do not delete any widget or terminate its running worker.
        Hidden dialogs are deliberately not reopened after unlocking.
        """
        from PySide6.QtWidgets import QApplication
        for window in QApplication.topLevelWidgets():
            if window is self or not window.isVisible():
                continue
            parent = window.parent()
            while parent is not None and parent is not self:
                parent = parent.parent()
            if parent is self:
                window.hide()

    def enforce_license_lock(self):
        """Жёсткая блокировка (lock_mode=hard): вместо реестра - экран активации/оплаты.

        Вызывается при запуске, по таймеру и при попытке открыть окно. При мягком режиме и выключенном
        лицензировании ничего не делает. Данные и папки дел не удаляются; выход без разблокировки - обычное
        завершение программы (мониторинг и бот при блокировке остановлены service.py)."""
        from . import license as LIC
        registry = getattr(self, "client_registry", None)
        if getattr(self, "_commercial_switch", None) is not None:
            if registry is not None:
                registry.invalidate_all()
            calendar = self._lazy_built("calendar")
            if calendar is not None and (calendar.store is not None or calendar._widget_active):
                calendar.invalidate("Личный календарь закрыт на время смены версии.")
            return
        if self._lock_dlg_open:
            return
        locked = LIC.hard_locked(self.db)
        if registry is not None:
            if locked:
                registry.invalidate_all()
            else:
                registry.recheck_all()
        calendar = self._lazy_built("calendar")
        if calendar is not None:
            calendar.recheck_access(locked)
        if not locked:
            return
        from .ui_license import LockDialog
        self._lock_dlg_open = True
        self.hide()                          # реестр и карточки дел не видны за экраном блокировки
        if LIC.COMMERCIAL_BUILD:
            self._hide_owned_license_windows()
            self.svc.begin_license_drain()
        try:
            dialog = LockDialog(self.db, self)
            if LIC.COMMERCIAL_BUILD:
                dialog.showFullScreen()
            dialog.exec()
        finally:
            self._lock_dlg_open = False
        if LIC.hard_locked(self.db):         # пользователь вышел без разблокировки - данные сохранены
            self.quit_app()
        else:
            self.show_normal()
            self.cases_tab.refresh()

    def _brand_bar(self):
        """Полоса с эмблемой, названием и сводкой по делам (щелчок по сводке отбирает дела в реестре)."""
        from PySide6.QtWidgets import QFrame
        from . import icons
        bar = QFrame(); bar.setObjectName("brandbar")
        from . import theme
        if theme.current() in ("fluent_light", "courtmonitor_light"):bar.setMinimumHeight(50)
        else:bar.setFixedHeight(50)
        h = QHBoxLayout(bar); h.setContentsMargins(14, 8, 14, 4); h.setSpacing(10)
        logo = QLabel(); pm = icons.logo_pixmap(56); pm.setDevicePixelRatio(2.0); logo.setPixmap(pm)
        h.addWidget(logo)
        full, compact = self._workspace_title(), self._workspace_title(compact=True)
        title = _WorkspaceBrandLabel(full, compact) if full != compact else QLabel(full)
        title.setObjectName("brandTitle")
        title.setProperty("nowrap", True); title.setWordWrap(False)
        h.addWidget(title)
        h.addStretch()
        self._chips = {}
        for key, cls, tip, filt in (("active", "stat", "Показать все дела, кроме архива", "active"),
                                    ("week", "statWarn", "Заседания в ближайшие 7 дней. Показать дела, требующие контроля", "control"),
                                    ("failed", "statDanger", "Показать дела со сбоем последней проверки", "failed")):
            b = QPushButton(); b.setProperty("class", cls); b.setCursor(Qt.PointingHandCursor); b.setToolTip(tip)
            b.setFocusPolicy(Qt.TabFocus)
            b.clicked.connect(lambda _=False, f=filt: self._filter_from_chip(f))
            h.addWidget(b); self._chips[key] = b
        return bar

    @staticmethod
    def _workspace_title(compact=False):
        """Visible brand only; technical installation identity is unchanged."""
        from . import build_config
        from urllib.parse import urlsplit
        host = urlsplit(getattr(build_config, "DEFAULT_SERVER", "")).hostname or ""
        synthetic = host.lower().endswith(".invalid")
        pilot = getattr(build_config, "LOCAL_PILOT_BUILD", False)
        title = "CourtMonitor"
        if build_config.COMMERCIAL_BUILD:
            title = "Календарь юриста" if compact else "Судебный мониторинг — календарь юриста"
        return title + " - локальный тест" if synthetic or pilot else title

    def _open_support_report(self):
        from . import license as LIC
        if not LIC.COMMERCIAL_BUILD:
            return
        if not LIC.ui_allowed(self.db):
            self.enforce_license_lock()
            return
        from .ui_personal_diagnostics import SupportReportDialog
        SupportReportDialog(self.db, self).exec()

    def _support_button(self):
        from PySide6.QtWidgets import QMenu, QToolButton
        button = QToolButton(self)
        button.setText("Помощь")
        button.setAccessibleName("Помощь и техническая поддержка")
        button.setFocusPolicy(Qt.StrongFocus)
        button.setAutoRaise(True)
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        menu.addAction("Отчёт в техническую поддержку…", self._open_support_report)
        menu.addAction("О программе", self.show_about)
        button.setMenu(menu)
        return button

    def show_about(self):
        """Open the single About block in the existing Settings/Support page."""
        from . import license as LIC
        if not LIC.ui_allowed(self.db):
            self.enforce_license_lock()
            return
        self.tabs.setCurrentWidget(self._lazy_tabs["settings"])
        panel = self._lazy_tabs["settings"].build()
        if panel is not None:
            panel.open_support()

    def _show_stats(self, active, week, failed):
        if not getattr(self, "_chips", None):
            return
        def form(n, one, few, many):
            n10, n100 = n % 10, n % 100
            return one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
        self._chips["active"].setText(f"{active} {form(active, 'дело', 'дела', 'дел')} на контроле")
        self._chips["week"].setText(f"{week} {form(week, 'заседание', 'заседания', 'заседаний')} за 7 дней")
        self._chips["week"].setVisible(week > 0)
        self._chips["failed"].setText(f"{failed} {form(failed, 'сбой', 'сбоя', 'сбоев')} проверки")
        self._chips["failed"].setVisible(failed > 0)

    def _filter_from_chip(self, key):
        ct = self.cases_tab
        self.tabs.setCurrentWidget(ct)
        i = ct.state_f.findData(key)
        if i >= 0:
            ct.state_f.setCurrentIndex(i)

    def _start_unpack_watch(self):
        """Временная папка распаковки программы исчезла (очистка диска Windows и т. п.) — без неё не работают
        соединения и часть библиотек: программа сама перезапускается (новая копия распакуется заново)."""
        from PySide6.QtCore import QTimer
        from . import selfproc
        if selfproc.unpack_dir() is None:
            return
        self._unpack_timer = QTimer(self)
        self._unpack_timer.setInterval(60_000)

        def check():
            if selfproc.unpack_ok():
                return
            self._unpack_timer.stop()
            from . import actionlog
            actionlog.record("Временные файлы программы удалены (очистка Windows) — автоматический перезапуск")
            self.restart_app()
        self._unpack_timer.timeout.connect(check)
        self._unpack_timer.start()

    def _announce_update(self):
        """После установки новой версии (в том числе автоматической) — сообщение о том, что изменилось."""
        from PySide6.QtCore import QTimer
        prev = self.db.get_setting("last_run_version", "")
        self.db.set_setting("last_run_version", __version__)
        if prev and prev != __version__:
            msg = f"Программа обновлена: версия {prev} → {__version__}. Что нового — в файле README на GitHub."
            self.statusBar().showMessage(msg, 60_000)
            QTimer.singleShot(3000, lambda: self._toast("Мониторинг судебных дел обновлён", msg))

    def _theme_button(self):
        """Кнопка выбора оформления в правом углу строки состояния."""
        from PySide6.QtGui import QActionGroup
        from PySide6.QtWidgets import QMenu, QToolButton
        from . import icons, theme
        b = QToolButton(); b.setIcon(icons.icon("theme")); b.setPopupMode(QToolButton.InstantPopup)
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon); b.setAutoRaise(True)
        b.setToolTip("Выбрать оформление программы")
        cur = theme.current()
        b.setText("Оформление: " + dict(theme.choices()).get(cur, ""))
        m = QMenu(b); grp = QActionGroup(m); grp.setExclusive(True)
        for key, title in theme.choices():
            a = m.addAction(title); a.setCheckable(True); a.setChecked(key == cur); grp.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_theme(k))
        b.setMenu(m)
        self.statusBar().addPermanentWidget(b)
        self._theme_btn = b
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            self.statusBar().addPermanentWidget(self._support_button())
            return
        link = theme.color("muted", "")
        st = f" style='color:{link};text-decoration:none'" if link else ""
        ab = QLabel(f"<a href='about'{st}>Поддержка</a>"); ab.setToolTip("Поддержка и сведения о программе")
        ab.setProperty("nowrap", True); ab.setWordWrap(False)     # перенос строк ломает раскладку строки состояния
        ab.setContentsMargins(4, 0, 8, 0); ab.linkActivated.connect(lambda _=None: self.show_about())
        self.statusBar().addPermanentWidget(ab)

    def set_theme(self, key):
        """Сменить оформление: цвета меняются сразу, значки и панели — после перезапуска (предлагается)."""
        from PySide6.QtWidgets import QApplication
        from . import theme
        if key == theme.current():
            return
        from . import actionlog
        actionlog.record(f"Смена оформления: «{theme.current()}» → «{key}»")
        actionlog.set_theme(key)
        self.db.set_setting("theme", key)
        theme.apply(QApplication.instance(), key)
        title = dict(theme.choices()).get(key, key)
        if hasattr(self, "desktop_abc"):
            self.desktop_abc.apply_theme()
        self._theme_btn.setText("Оформление: " + title)
        if QMessageBox.question(self, "Оформление", f"Оформление «{title}» применено. Значки, эмблема и боковая панель "
                                "обновятся после перезапуска программы. Перезапустить сейчас?") == QMessageBox.Yes:
            self.restart_app()

    def _make_tray(self):
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon
        from . import icons
        self.tray = QSystemTrayIcon(icons.app_icon(), self)
        from . import author
        self.tray.setToolTip(f"{display_name()} - {author.CREDIT}")
        m = QMenu()
        m.addAction(icons.icon("open"), "Открыть", self.show_normal)
        self.calendar_widget_action = m.addAction(icons.icon("calendar"), "Виджет календаря")
        self.calendar_widget_action.setCheckable(True)
        self.calendar_widget_action.setChecked(False)
        self.calendar_widget_action.toggled.connect(self._toggle_calendar_widget)
        m.addAction(icons.icon("refresh"), "Проверить все дела", self.cases_tab.check_all)
        m.addAction(icons.icon("update"), "Проверить обновления", self.check_updates)
        m.addSeparator()
        m.addAction("Калькуляторы (ст. 236, рабочие дни)", self.cases_tab.calculators)
        m.addAction("Суммы в Telegram", self.cases_tab.send_greeting)
        self.tray_notify_action = m.addAction("Всплывающие уведомления")
        self.tray_notify_action.setCheckable(True)
        self.tray_notify_action.setChecked(self.tray_notify_on())
        self.tray_notify_action.toggled.connect(self._toggle_tray_notify)
        m.addSeparator()
        m.addAction(icons.icon("exit"), "Выход", self.quit_app)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda r: self.show_normal() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self._pending_update = None
        self.tray.messageClicked.connect(self._tray_clicked)
        self.svc.update_available.connect(self._update_found)
        self.setWindowIcon(self.tray.icon())

    def tray_notify_on(self):
        return self.db.get_setting("tray_notify", "0") == "1"

    def _toast(self, title, text, timeout=10000):
        """Всплывающее уведомление в трее — только если оно включено (Настройки → Windows или меню значка в трее)."""
        if not self.tray_notify_on():
            return
        from PySide6.QtWidgets import QSystemTrayIcon
        self.tray.showMessage(title, text, QSystemTrayIcon.Information, timeout)

    def _toggle_tray_notify(self, on):
        self.db.set_setting("tray_notify", "1" if on else "0")
        self.statusBar().showMessage("Уведомления в трее " + ("включены" if on else "выключены"), 5000)
        st = self._lazy_built("settings")     # ещё не открытая вкладка прочитает настройку при создании
        if st is not None and hasattr(st, "win_notify"):
            st.win_notify.setChecked(on)

    def check_updates(self):
        from .ui_update import check_now
        self.show_normal()
        check_now(self, self.db)

    def _update_found(self, info):
        from .service import setting
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            if (getattr(self, "_quit", False) or getattr(self, "_handover", False)
                    or getattr(self, "_commercial_switch", None) is not None
                    or getattr(self, "_auto_updating", False)):
                return     # stale background result must not notify/write during a switch
            try:
                if setting(self.db, "auto_update") != "1":
                    return
                preference = setting(self.db, "auto_install")
                if preference not in ("0", "1"):
                    return
            except Exception:
                return
        else:
            preference = setting(self.db, "auto_install")
        if preference == "1" and not getattr(self, "_auto_updating", False):
            return self._auto_update(info)
        self._notify_update(info)

    # ---------- команды сервера инструментов Claude (courtmon/appctl.py) ----------
    def _upd(self, text, show=True):
        """Состояние обновления: строка состояния и ответ на команду status."""
        self._upd_state = f"{datetime.now():%H:%M:%S} {text}"
        if show:
            self.statusBar().showMessage(text)

    def remote_command(self, cmd):
        """Команда по локальному каналу: status — состояние; update — проверить и установить обновление;
        restart — перезапуск. Действия выполняются после ответа (через цикл событий), ответ — словарь."""
        from PySide6.QtCore import QTimer
        from . import __version__, updater
        if cmd == "status":
            pend = getattr(self, "_pending_update", None)
            return {"version": __version__, "build": updater.current_build(), "pid": os.getpid(),
                    "file": sys.executable, "visible": self.isVisible(),
                    "updating": bool(getattr(self, "_auto_updating", False)),
                    "update_state": getattr(self, "_upd_state", ""),
                    "pending_update": pend.get("version") if isinstance(pend, dict) else None,
                    "restarting": bool(getattr(self, "_handover", False)),
                    "checking_cases": bool(self.svc.busy())}
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD and cmd in ("update", "restart"):
            return {"error": "Переключение версии доступно только из локального интерфейса."}
        if cmd == "update":
            if getattr(self, "_auto_updating", False):
                return {"message": "Обновление уже выполняется: " + getattr(self, "_upd_state", "")}
            QTimer.singleShot(0, self.remote_update)
            return {"message": "Проверка обновлений начата; ход — в ответе status (update_state)."}
        if cmd == "restart":
            QTimer.singleShot(0, self.restart_app)
            return {"message": "Программа перезапускается."}
        return {"error": f"Неизвестная команда: {cmd}"}

    def remote_update(self):
        """Проверка выпусков в фоне и установка новой версии без вопросов (по команде пользователя через Claude)."""
        import threading
        from PySide6.QtCore import QObject, Signal
        from . import updater

        class _Sig(QObject):
            done = Signal(object, str)
        self._remote_sig = _Sig()

        def found(info, err):
            if err:
                self._upd(f"Проверка обновлений не удалась: {err}")
            elif info is None or info["build"] <= updater.current_build():
                self._upd(f"Установлена последняя версия ({__version__}).", show=False)
            elif not updater.is_frozen():
                self._upd("Запуск из исходного кода — обновление не устанавливается.")
            else:
                self._auto_update(info)
        self._remote_sig.done.connect(found)
        token = self.db.get_setting("gh_token", "")
        self._upd("Проверка обновлений…")

        def work():
            try:
                self._remote_sig.done.emit(updater.latest(token), "")
            except Exception as ex:  # noqa
                self._remote_sig.done.emit(None, str(ex))
        from . import ui_jobs
        ui_jobs.start(work, name="Проверка обновлений")

    # ---------- автоматическое обновление ----------
    def _auto_update(self, info):
        """Тихая загрузка новой версии; установка и перезапуск — как только программа не занята."""
        import threading
        from PySide6.QtCore import QObject, Signal
        from . import updater
        from .build_config import COMMERCIAL_BUILD
        if getattr(self, "_commercial_switch", None) is not None:
            return
        ticket = None
        if COMMERCIAL_BUILD:
            if (getattr(self, "_quit", False) or getattr(self, "_handover", False)
                    or getattr(self, "_auto_updating", False)):
                return
            ticket = object()
            self._commercial_update_ticket = self._commercial_download_pending = ticket
            self._commercial_retry_pending = self._commercial_install_pending = None
            self._ready_update = None
        self._auto_updating = True
        self._upd(f"Загружается обновление до версии {info['version']}…")

        class _Sig(QObject):
            done = Signal(object, str)
        signal = self._upd_sig = _Sig()
        signal.done.connect(lambda path, err: self._auto_downloaded(info, path, err, ticket))
        token = "" if COMMERCIAL_BUILD else self.db.get_setting("gh_token", "")

        def work():
            try:
                signal.done.emit(updater.download(info, token), "")
            except Exception as ex:  # noqa
                signal.done.emit(None, str(ex))
        from . import ui_jobs
        try:
            ui_jobs.start(work, name="Загрузка обновления")
        except Exception:
            if not COMMERCIAL_BUILD:
                raise
            from .ui_maintenance import cancel_automatic_attempt
            cancel_automatic_attempt(self)
            self._upd("Не удалось начать загрузку обновления.")
            self._notify_update(info)

    def _auto_downloaded(self, info, path, err, ticket=None):
        from . import updater
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from .ui_maintenance import cancel_automatic_attempt
            if (ticket is None or getattr(self, "_commercial_update_ticket", None) is not ticket
                    or getattr(self, "_commercial_download_pending", None) is not ticket):
                return
            self._commercial_download_pending = None
            if getattr(self, "_quit", False) or getattr(self, "_handover", False):
                cancel_automatic_attempt(self)
                return
        if path is None or not updater.is_frozen():
            if COMMERCIAL_BUILD:
                cancel_automatic_attempt(self)
            else:
                self._auto_updating = False
            if err:
                self._upd(f"Обновление не загружено: {err}")
            self._notify_update(info)
            return
        self._ready_update = (info, path)
        self._try_install()

    def _try_install(self):
        """Установка, когда нет открытых окон ввода (карточка дела, поиск, помощник) и не идёт проверка дел;
        иначе повтор через минуту — несохранённый ввод не теряется."""
        from .build_config import COMMERCIAL_BUILD
        ready = getattr(self, "_ready_update", None)
        if ready is None:
            return
        info, path = ready
        if COMMERCIAL_BUILD:
            from . import updater
            from .ui_maintenance import (automatic_install_state, begin, cancel_automatic_attempt,
                                         defer_automatic_install)
            if (getattr(self, "_quit", False) or getattr(self, "_handover", False)
                    or getattr(self, "_commercial_switch", None) is not None):
                cancel_automatic_attempt(self)
                return
            preference = automatic_install_state(self)
            if preference is False:
                cancel_automatic_attempt(self)
                self._upd("Автоматическая установка отключена. Обновление можно установить вручную.")
                self._notify_update(info)
                return
            if preference is not True:
                defer_automatic_install(self, ready, "Не удалось подтвердить настройки автообновления; ожидание.")
                return
            self._commercial_install_pending = ready
            try:
                started = begin(self, lambda token: updater.install_and_restart(path, launch=False, maintenance_token=token),
                                lambda error: self._auto_installed(info, error, ready), automatic=True) is True
            except Exception:
                started = False
            if started:
                # The acquired maintenance worker now exclusively owns this
                # candidate. No queued timer may install it a second time.
                self._ready_update = None
                self._commercial_retry_pending = None
                self._upd(f"Подготавливается безопасное обновление {info['version']}…")
            else:
                self._commercial_install_pending = None
                defer_automatic_install(self, ready, f"Обновление {info['version']} загружено. "
                                         "Ожидаю завершения операций и сохранения изменений.")
            return
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from .ui_windows import open_windows
        editing = [w for w in open_windows() if type(w).__name__ in ("CaseDialog", "MoneyItemDialog", "ReceiptDialog",
                                                                     "WritDialog", "DeadlineDialog", "LetterDialog",
                                                                     "PartiesWindow", "AIDialog", "AssistantWindow")]
        waited = getattr(self, "_install_waits", 0)
        if (QApplication.activeModalWidget() is not None or self.svc.busy() or editing) and (COMMERCIAL_BUILD or waited < 30):
            self._install_waits = waited + 1
            self._upd(f"Обновление {info['version']} загружено и будет установлено, "
                      "как только закроются окна редактирования и завершится проверка дел " +
                      ("(без принудительного закрытия)." if COMMERCIAL_BUILD else "(не позднее чем через полчаса)."))
            QTimer.singleShot(60_000, self._try_install)
            return
        # установка - в фоновом потоке (распаковка и проверка пакета новой схемы), окно продолжает работать
        self._upd(f"Устанавливается обновление {info['version']}…", show=False)
        from .ui_update import install_async
        install_async(path, lambda err: self._auto_installed(info, err), launch=False)

    def _auto_installed(self, info, err, marker=None):
        from . import updater
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from .ui_maintenance import cancel_automatic_attempt
            if marker is None or getattr(self, "_commercial_install_pending", None) is not marker:
                return
            cancel_automatic_attempt(self)
            if getattr(self, "_quit", False) or getattr(self, "_handover", False):
                return
            # Commercial Switch handles its own verified launch/exit on success;
            # its callback is failure-only. Never invoke legacy handover here.
            self._upd(f"Обновление не установлено: {err}" if err else "Переключение версии не подтверждено.")
            self._notify_update(info)
            return
        if err:
            self._auto_updating = False
            self._upd(f"Обновление не установлено: {err}")
            self._notify_update(info)
            return
        self._upd(f"Обновление {info['version']} установлено — программа перезапускается…", show=False)
        self.handover(updater.launch_new, f"Обновление {info['version']} установлено — программа перезапускается…")

    def _notify_update(self, info):
        from PySide6.QtWidgets import QSystemTrayIcon
        self._pending_update = info
        self.db.set_setting("update_notified", str(info["build"]))
        self._toast("Доступна новая версия программы",
                    f"Версия {info['version']} (сборка {info['build']}). Нажмите здесь, чтобы обновить.", 15000)
        self.statusBar().showMessage(f"Доступна новая версия {info['version']} — меню значка в трее → «Проверить обновления»")

    def _tray_clicked(self):
        if self._pending_update:
            from .ui_update import UpdateDialog
            self.show_normal()
            from .ui_windows import show_window
            show_window(UpdateDialog(self._pending_update, self.db.get_setting("gh_token", ""), self), key=("update",))

    def show_normal(self):
        """Показать окно (из трея, при повторном запуске): развёрнутое окно остаётся развёрнутым."""
        from . import license as LIC
        if getattr(self, "_commercial_switch", None) is not None:
            return
        if LIC.hard_locked(self.db):         # неоплата: вместо окна - экран активации/оплаты
            self.enforce_license_lock()
            return
        st = self.windowState() & ~Qt.WindowMinimized
        self.setWindowState(st)
        if st & (Qt.WindowMaximized | Qt.WindowFullScreen):
            self.show()
        else:
            self.showNormal()
        self.raise_(); self.activateWindow()
        calendar = self._lazy_built("calendar")
        if calendar is not None and self.tabs.currentWidget() is self._lazy_tabs.get("calendar"):
            calendar.refresh()

    # ---------- размер и положение главного окна ----------
    def _restore_window(self):
        """Положение и размер окна — как при прошлом закрытии; при первом запуске окно развёрнуто на весь экран."""
        from PySide6.QtCore import QByteArray
        geo = self.db.get_setting("main_geometry")
        restored = False
        if geo:
            try:
                restored = self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
            except Exception:  # noqa
                restored = False
        if not restored or self.db.get_setting("main_maximized", "1") == "1":
            self.setWindowState(self.windowState() | Qt.WindowMaximized)

    def _save_window(self):
        try:
            self.db.set_setting("main_geometry", bytes(self.saveGeometry().toBase64()).decode())
            self.db.set_setting("main_maximized", "1" if self.isMaximized() or self.isFullScreen() else "0")
        except Exception:  # noqa — сохранение положения окна не должно мешать закрытию
            pass

    def restart_app(self):
        """Перезапуск программы (новый экземпляр дожидается завершения текущего)."""
        from . import selfproc
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from . import updater, commercial_install, layout
            from .paths import launcher_path
            from .ui_maintenance import begin
            def launch():
                commercial_install.verify_active_history(layout.version_root())
                selfproc.spawn([str(launcher_path()), "--restart"])
            if not begin(self, lambda token: None, lambda error: self.statusBar().showMessage(error), launch=launch):
                self.statusBar().showMessage("Сохраните изменения и дождитесь окончания операций перед перезапуском.")
            return
        self.handover(lambda: selfproc.spawn(selfproc.self_args(["--restart"])), "Перезапуск программы…")

    def handover(self, launch, text="Запускается новая версия программы…"):
        """Передача работы новой копии программы (после обновления или при перезапуске): новая копия запускается,
        эта завершается, как только новая откликнется. Если новая копия не откликнулась — повторный запуск, а при
        повторной неудаче эта копия продолжает работать: программа никогда не остаётся незапущенной."""
        from PySide6.QtCore import QTimer
        from . import actionlog
        self._handover = True
        self._handover_launch = launch
        self.statusBar().showMessage(text)
        actionlog.record(text)
        launch()

        def retry():
            if getattr(self, "_handover", False):
                actionlog.record("Новая копия программы не откликнулась — повторный запуск")
                try:
                    launch()
                except Exception:  # noqa
                    pass

        def give_up():
            if getattr(self, "_handover", False):
                self._handover = False
                msg = ("Новая копия программы не запустилась автоматически — эта продолжает работать. "
                       "Закройте программу и запустите её снова.")
                actionlog.record(msg)
                self.statusBar().showMessage(msg)
                self._toast("Перезапуск не выполнен", msg)
        QTimer.singleShot(45_000, retry)
        QTimer.singleShot(100_000, give_up)

    def successor_ready(self):
        """Новая копия программы откликнулась — эта завершается (без ожидания фоновых операций)."""
        if getattr(self, "_handover", False):
            self._handover = False
            self._hard_exit = True
            self.quit_app()

    def _quit_ready(self):
        try:
            if not self.svc.quit_preflight_drained():
                return False
            # Some modal workers (for example technical support) use QThread
            # rather than ui_jobs. Never quit during their active operation.
            from PySide6.QtCore import QThread
            from PySide6.QtWidgets import QApplication
            return not any(thread.isRunning() for window in QApplication.topLevelWidgets()
                           for thread in window.findChildren(QThread))
        except Exception:
            return False

    def _finish_quit(self):
        registry = getattr(self, "client_registry", None)
        if registry is not None:
            registry.invalidate_all()
        self._quit = True
        from .build_config import COMMERCIAL_BUILD
        if COMMERCIAL_BUILD:
            from .ui_maintenance import cancel_automatic_attempt
            cancel_automatic_attempt(self)
        # The legacy handover keeps its existing Cloudflare address.
        self.svc.web_keep_tunnel = bool(getattr(self, "_hard_exit", False))
        self.svc.stop_bot()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def _poll_quit_preflight(self):
        dlg = getattr(self, "_quit_wait_dialog", None)
        if dlg is None or not self._quit_ready():
            return
        self._quit_wait_timer.stop()
        self._quit_wait_timer = None
        self._quit_wait_dialog = None
        dlg.accept()
        dlg.deleteLater()
        self._finish_quit()

    def _cancel_quit_preflight(self):
        dlg = getattr(self, "_quit_wait_dialog", None)
        if dlg is None or self._quit:
            return
        self._quit_wait_timer.stop()
        self._quit_wait_timer = None
        self._quit_wait_dialog = None
        self.svc.cancel_quit_preflight()
        dlg.deleteLater()
        self.statusBar().showMessage("Выход отменён. Мониторинг продолжает работу.")

    def quit_app(self):
        if getattr(self, "_commercial_switch", None) is not None and not getattr(self, "_commercial_switch_exiting", False):
            return
        if self._quit:
            return
        # Commercial maintenance has already verified the full drain;
        # the legacy successor handshake retains its original exit semantics.
        if getattr(self, "_commercial_switch_exiting", False) or getattr(self, "_hard_exit", False):
            self._finish_quit()
            return
        registry = getattr(self, "client_registry", None)
        if registry is not None and registry.has_editing():
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, "Клиенты", "Сохраните или отмените редактирование карточки клиента."); return
        dlg = getattr(self, "_quit_wait_dialog", None)
        if dlg is not None:
            dlg.raise_(); dlg.activateWindow()
            return
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QDialogButtonBox, QMessageBox
        try:
            if not self.svc.begin_quit_preflight(keep_tunnel=False):
                self.statusBar().showMessage("Завершите обслуживание программы и повторите выход.")
                return
            if self._quit_ready():
                self._finish_quit()
                return
            dlg = QDialog(self)
            dlg.setWindowTitle("Подготовка к выходу")
            dlg.setModal(True)
            layout = QVBoxLayout(dlg)
            notice = QLabel("Завершаются уже начатые операции. Новые задачи не запускаются. "
                            "Чтобы не прерывать запись или отправку документов, программа выйдет, "
                            "когда операции завершатся. Можно отменить выход и продолжить работу.")
            notice.setWordWrap(True)
            layout.addWidget(notice)
            buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
            cancel = buttons.button(QDialogButtonBox.Cancel); cancel.setText("Отменить выход")
            retry = buttons.addButton("Проверить снова", QDialogButtonBox.ActionRole)
            layout.addWidget(buttons)
            self._quit_wait_dialog = dlg
            timer = self._quit_wait_timer = QTimer(dlg)
            timer.setInterval(250)
            timer.timeout.connect(self._poll_quit_preflight)
            retry.clicked.connect(self._poll_quit_preflight)
            buttons.rejected.connect(dlg.reject)
            dlg.rejected.connect(self._cancel_quit_preflight)
            from .ui_common import fit_to_screen
            fit_to_screen(dlg, 520, 200)
            dlg.show(); dlg.raise_(); dlg.activateWindow()
            timer.start()
        except Exception:
            timer = getattr(self, "_quit_wait_timer", None)
            if timer is not None:
                timer.stop()
            self._quit_wait_timer = None
            self._quit_wait_dialog = None
            if dlg is not None:
                dlg.deleteLater()
            self.svc.cancel_quit_preflight()
            QMessageBox.information(self, "Выход", "Не удалось безопасно проверить завершение операций. Повторите позже.")

    def closeEvent(self, ev):
        if getattr(self, "_commercial_switch", None) is not None and not getattr(self, "_commercial_switch_exiting", False):
            ev.ignore()
            return
        self._save_window()
        if self._quit:
            ev.accept()
            return
        if setting(self.db, "close_to_tray") == "1":
            ev.ignore(); self.hide()
            self._toast("Программа продолжает работать",
                        "Мониторинг и Telegram-бот работают в фоне. Выход — через значок в трее.")
            return
        # The actual close is accepted only after the voluntary quit preflight.
        ev.ignore()
        self.quit_app()

    def open_case_from_journal(self, cid, what="card"):
        """Переход из журнала изменений к делу: карточка, строка реестра, движение, цепочка, сайт, папка."""
        from . import license as LIC
        if not LIC.ui_allowed(self.db):
            self.enforce_license_lock()
            return
        if not self.db.case(cid):
            self.statusBar().showMessage("Карточка дела недоступна. Обновите журнал.")
            return
        ct = self.cases_tab
        self.tabs.setCurrentWidget(ct)
        if (not ct.select_case(cid) or ct.current_id() != cid or
                not self.db.case(cid)):
            self.statusBar().showMessage("Не удалось точно выбрать дело. Карточка не открыта.")
            return
        if not LIC.ui_allowed(self.db):
            self.enforce_license_lock()
            return
        if what == "card":
            ct.edit_case()
        elif what == "events":
            ct.show_events()
        elif what == "chain":
            ct.show_chain()
        elif what == "site":
            ct.open_url()
        elif what == "folder":
            ct.open_folder()
        if what != "list":
            self.changes_tab.refresh()

    def _tab_changed(self, i):
        w = self.tabs.widget(i)
        if hasattr(w, "refresh"):
            w.refresh()
