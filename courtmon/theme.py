"""Оформление программы.

«brand» — фирменное оформление (по умолчанию): светлая холодная серая гамма, один акцент (приглушённый
изумрудный), значки Fluent, полоса с эмблемой и сводкой по делам, сворачиваемая боковая панель действий.
«xp» — оформление в стиле проводника Windows XP (тема «Luna», синяя): бежевый фон окон, шрифт Tahoma,
кнопки со скруглёнными краями и оранжевой подсветкой при наведении, заголовки списков с оранжевой
полосой, синее выделение, «панель задач» проводника слева с синим градиентом."""

FONT = "Tahoma"

XP_QSS = """
* { font-family: "Tahoma", "Segoe UI", sans-serif; font-size: 8pt; }
QMainWindow, QDialog, QWidget#page { background: #ECE9D8; }
QWidget { color: #000000; }

/* ---------- вкладки ---------- */
QTabWidget::pane { border: 1px solid #919B9C; background: #FCFCFE; top: -1px; }
QTabBar::tab {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #ECEBE6);
    border: 1px solid #919B9C; border-bottom-color: #919B9C;
    border-top-left-radius: 3px; border-top-right-radius: 3px;
    padding: 3px 10px; margin-right: 1px; margin-top: 2px;
}
QTabBar::tab:hover { border-top: 2px solid #FFC83C; }
QTabBar::tab:selected { background: #FCFCFE; border-bottom-color: #FCFCFE; border-top: 2px solid #E68B2C; margin-top: 0px; }

/* ---------- кнопки ---------- */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:0.85 #ECEBE6, stop:1 #D6D0C5);
    border: 1px solid #003C74; border-radius: 3px; padding: 3px 12px; min-height: 16px;
}
QPushButton:hover { border: 2px solid #F8B330; padding: 2px 11px; }
QPushButton:pressed { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #E3E3DB, stop:1 #F0F0EA); }
QPushButton:default { border: 2px solid #316AC5; padding: 2px 11px; }
QPushButton:disabled { color: #ACA899; border-color: #C9C7BA; background: #F5F4EA; }

/* ---------- панели инструментов, строка состояния ---------- */
QToolBar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FAF9F4, stop:1 #E3DFCB);
    border: none; border-bottom: 1px solid #C2BFA5; spacing: 2px; padding: 1px 3px;
}
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 2px 5px; }
QToolButton:hover { background: #FFFFFF; border: 1px solid #CECAB8; }
QToolButton:pressed { background: #E3E1D6; border: 1px solid #9D9D92; }
QStatusBar { background: #ECE9D8; border-top: 1px solid #C2BFA5; }
QStatusBar QLabel { color: #000000; }

/* ---------- поля ввода ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QSpinBox {
    background: #FFFFFF; border: 1px solid #7F9DB9; padding: 2px; selection-background-color: #316AC5;
}
QLineEdit:disabled, QDateTimeEdit:disabled { background: #EBEBE4; color: #ACA899; }
QComboBox { background: #FFFFFF; border: 1px solid #7F9DB9; padding: 1px 4px; min-height: 17px; }
QComboBox::drop-down {
    width: 16px; border-left: 1px solid #B6CAF6;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #C6D3F7, stop:1 #99B3F0);
}
QComboBox::down-arrow { image: url(@ARROW@); width: 9px; height: 9px; }
QComboBox QAbstractItemView { background: #FFFFFF; selection-background-color: #316AC5; selection-color: #FFFFFF; border: 1px solid #000000; }

/* ---------- списки, таблицы, деревья ---------- */
QTableView, QTreeView, QListView {
    background: #FFFFFF; alternate-background-color: #F7F7F2; border: 1px solid #7F9DB9;
    gridline-color: #EFEFEA; selection-background-color: #316AC5; selection-color: #FFFFFF;
}
QHeaderView::section {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #EBEAD8);
    border: none; border-right: 1px solid #C7C5B2; border-bottom: 3px solid #D6D2C2;
    padding: 3px 6px;
}
QHeaderView::section:hover { border-bottom: 3px solid #F9B119; }

/* ---------- полосы прокрутки ---------- */
QScrollBar:vertical { background: #F3F1EC; width: 17px; margin: 17px 0 17px 0; }
QScrollBar:horizontal { background: #F3F1EC; height: 17px; margin: 0 17px 0 17px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #C8D6FB, stop:0.5 #BCCDF9, stop:1 #AEC2F5);
    border: 1px solid #FFFFFF; border-radius: 3px; min-height: 20px; min-width: 20px;
}
QScrollBar::handle:hover { background: #D5E1FD; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #C6D3F7, stop:1 #A9BEF3);
    border: 1px solid #FFFFFF; border-radius: 3px; width: 15px; height: 15px;
}
QScrollBar::add-line:vertical { subcontrol-position: bottom; subcontrol-origin: margin; }
QScrollBar::sub-line:vertical { subcontrol-position: top; subcontrol-origin: margin; }
QScrollBar::add-line:horizontal { subcontrol-position: right; subcontrol-origin: margin; }
QScrollBar::sub-line:horizontal { subcontrol-position: left; subcontrol-origin: margin; }

/* ---------- группы, флажки, шкала выполнения ---------- */
QGroupBox { border: 1px solid #D0D0BF; border-radius: 4px; margin-top: 12px; padding-top: 6px; background: #F7F6EF; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 3px; color: #0046D5; }
QCheckBox::indicator { width: 12px; height: 12px; border: 1px solid #1C5180; background: #FFFFFF; }
QCheckBox::indicator:checked { image: url(@CHECK@); }
QTreeView::indicator { width: 12px; height: 12px; border: 1px solid #1C5180; background: #FFFFFF; }
QTreeView::indicator:checked { image: url(@CHECK@); }
QTreeView::indicator:indeterminate { image: url(@PART@); }
QScrollArea, QScrollArea > QWidget > QWidget { background: #ECE9D8; }
QProgressBar { border: 1px solid #686868; border-radius: 3px; background: #FFFFFF; text-align: center; height: 14px; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ACEDAD, stop:0.5 #37D539, stop:1 #ACEDAD); width: 8px; margin: 1px; }
QSplitter::handle { background: #ECE9D8; }
QToolTip { background: #FFFFE1; color: #000000; border: 1px solid #000000; padding: 2px; }
QMenu { background: #FFFFFF; border: 1px solid #ACA899; }
QMenu::item:selected { background: #316AC5; color: #FFFFFF; }

/* ---------- «панель задач» проводника ---------- */
QFrame#taskpane { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #7BA2E7, stop:1 #6375D6); border: none; }
QFrame#taskpane QScrollArea, QFrame#taskpane QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLabel.tpHeader {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #FFFFFF, stop:1 #C6D3F7);
    color: #215DC6; font-weight: bold; padding: 5px 8px;
    border-top-left-radius: 5px; border-top-right-radius: 5px;
}
QLabel.tpHeaderMain {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0054E3, stop:1 #2E73F0);
    color: #FFFFFF; font-weight: bold; padding: 5px 8px;
    border-top-left-radius: 5px; border-top-right-radius: 5px;
}
QFrame.tpBody { background: #D6DFF7; border: 1px solid #FFFFFF; border-top: none; }
QFrame.tpBodyMain { background: #EFF3FF; border: 1px solid #FFFFFF; border-top: none; }
QPushButton.tpLink {
    background: transparent; border: none; color: #215DC6; text-align: left; padding: 2px 4px; min-height: 14px;
}
QPushButton.tpLink:hover { color: #428EFF; text-decoration: underline; border: none; padding: 2px 4px; }
QLabel.tpText { color: #000000; padding: 2px 4px; }
"""


# ================================================================ фирменное оформление
# Принципы (по правилам taste-skill для переработки интерфейса):
# одна холодная серая гамма без тёплых оттенков; один акцент («лампа», приглушённый изумрудный);
# красный и янтарный только как смысловые состояния (сбой, скорое заседание), не как украшение;
# одна тема на всё окно (светлая, без тёмных вставок); одна система скруглений: 4 px у элементов
# управления, 8 px у контейнеров; шрифт Segoe UI (системный для Windows), без засечек; заголовки разделов
# обычным регистром, без разрядки.
PALETTE = {
    "accent": "#177A5C", "accentHover": "#136A50", "accentPress": "#0F5A44", "accentTint": "#E4F2EC",
    "accentText": "#0E4F3B",
    "canvas": "#F4F5F7", "surface": "#FFFFFF", "raised": "#F9FAFB", "pane": "#EDEFF2", "paneHover": "#E1E4E9",
    "line": "#D9DDE3", "line2": "#E8EBEF", "text": "#16181D", "text2": "#3D434F", "muted": "#5B616E", "subtle": "#8A909C",
    "danger": "#B42318", "dangerTint": "#FDECEA", "warning": "#8A5300", "warningTint": "#FFF1CC",
    "infoTint": "#EAF0F7",
}

BRAND_QSS = """
* { font-family: "Segoe UI", "Segoe UI Variable Text", "Arial", sans-serif; font-size: 9pt; }
QMainWindow, QDialog, QWidget#page { background: @canvas@; }
QWidget { color: @text@; }
QLabel:disabled { color: @subtle@; }

/* ---------- полоса с названием и сводкой ---------- */
QFrame#brandbar { background: @surface@; border: none; }
QLabel#brandTitle { font-size: 12pt; font-weight: 600; color: @text@; }
QPushButton.stat {
    background: @raised@; color: @text2@; border: 1px solid @line@; border-radius: 4px;
    padding: 4px 10px; min-height: 16px; font-weight: 600;
}
QPushButton.stat:hover { background: @pane@; border-color: @subtle@; }
QPushButton.statWarn { background: @warningTint@; color: @warning@; border: 1px solid #F2D58A; border-radius: 4px;
    padding: 4px 10px; min-height: 16px; font-weight: 600; }
QPushButton.statWarn:hover { border-color: @warning@; }
QPushButton.statDanger { background: @dangerTint@; color: @danger@; border: 1px solid #F4C0BA; border-radius: 4px;
    padding: 4px 10px; min-height: 16px; font-weight: 600; }
QPushButton.statDanger:hover { border-color: @danger@; }

/* ---------- вкладки ---------- */
QTabWidget::pane { border: none; border-top: 1px solid @line@; background: @canvas@; top: -1px; }
QTabWidget::tab-bar { left: 8px; }
QTabBar { background: @surface@; }
QTabBar::tab {
    background: transparent; color: @muted@; border: none; border-bottom: 2px solid transparent;
    padding: 7px 14px 7px 10px; margin-right: 2px;
}
QTabBar::tab:hover { color: @text@; }
QTabBar::tab:selected { color: @text@; font-weight: 600; border-bottom: 2px solid @accent@; }

/* ---------- кнопки ---------- */
QPushButton {
    background: @surface@; color: @text@; border: 1px solid @line@; border-radius: 4px;
    padding: 5px 14px; min-height: 18px;
}
QPushButton:hover { background: @raised@; border-color: @subtle@; }
QPushButton:pressed { background: @pane@; padding-top: 6px; padding-bottom: 4px; }
QPushButton:focus { border: 1px solid @accent@; }
QPushButton:default { background: @accent@; color: #FFFFFF; border: 1px solid @accentPress@; font-weight: 600; }
QPushButton:default:hover { background: @accentHover@; }
QPushButton:default:pressed { background: @accentPress@; }
QPushButton:disabled { color: @subtle@; background: @raised@; border-color: @line2@; }
QPushButton:checked { background: @accentTint@; color: @accentText@; border-color: @accent@; }
QDialogButtonBox QPushButton { min-width: 84px; }

/* ---------- панели инструментов, строка состояния ---------- */
QToolBar { background: @surface@; border: none; border-bottom: 1px solid @line@; spacing: 2px; padding: 5px 8px; }
QToolBar::separator { background: @line@; width: 1px; margin: 5px 6px; }
QToolButton { background: transparent; color: @text@; border: 1px solid transparent; border-radius: 4px; padding: 4px 8px; }
QToolButton:hover { background: @pane@; }
QToolButton:pressed { background: @paneHover@; }
QToolButton:focus { border: 1px solid @accent@; }
QToolButton:checked { background: @accentTint@; color: @accentText@; }
QToolButton#primaryAction { background: @accent@; color: #FFFFFF; font-weight: 600; padding: 4px 12px; }
QToolButton#primaryAction:hover { background: @accentHover@; }
QToolButton#primaryAction:pressed { background: @accentPress@; }
QToolBarExtension { border-radius: 4px; }
QStatusBar { background: @surface@; color: @muted@; border-top: 1px solid @line@; }
QStatusBar QLabel { color: @muted@; }
QStatusBar::item { border: none; }

/* ---------- поля ввода ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox {
    background: @surface@; border: 1px solid @line@; border-bottom: 1px solid @subtle@; border-radius: 4px;
    padding: 4px 6px; selection-background-color: @accent@; selection-color: #FFFFFF;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QDateTimeEdit:hover, QSpinBox:hover { background: @raised@; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus {
    background: @surface@; border: 1px solid @line@; border-bottom: 2px solid @accent@;
}
QLineEdit:disabled, QDateTimeEdit:disabled { background: @raised@; color: @subtle@; border-bottom-color: @line@; }
QTextBrowser { background: @surface@; border: 1px solid @line@; border-radius: 4px; }
QComboBox {
    background: @surface@; border: 1px solid @line@; border-radius: 4px; padding: 3px 8px; min-height: 20px;
}
QComboBox:hover { background: @raised@; border-color: @subtle@; }
QComboBox:focus { border-color: @accent@; }
QComboBox::drop-down { width: 22px; border: none; }
QComboBox::down-arrow { image: url(@ARROW@); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: @surface@; border: 1px solid @line@; outline: none;
    selection-background-color: @accentTint@; selection-color: @text@; padding: 3px;
}

/* ---------- списки, таблицы, деревья ---------- */
QTableView, QTreeView, QListView {
    background: @surface@; border: 1px solid @line@; border-radius: 8px;
    gridline-color: @line2@; selection-background-color: @accent@; selection-color: #FFFFFF; outline: none;
}
/* у таблиц правила ::item не задаются: иначе Qt перестаёт показывать цвета строк (цепочки дел, скорые заседания) */
QTreeView::item:hover, QListView::item:hover { background: @raised@; }
QTreeView::item:selected, QListView::item:selected { background: @accent@; color: #FFFFFF; }
QTableView QTableCornerButton::section { background: @raised@; border: none; }
QHeaderView { background: @raised@; border: none; border-top-left-radius: 8px; border-top-right-radius: 8px;
    qproperty-defaultAlignment: "AlignLeft|AlignVCenter"; }
QHeaderView::section {
    background: @raised@; color: @muted@; font-weight: 600;
    border: none; border-bottom: 1px solid @line@; border-right: 1px solid @line2@;
    padding: 6px 6px;
}
QHeaderView::section:hover { background: @pane@; color: @text@; }

/* ---------- полосы прокрутки ---------- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: #C3C8D0; border-radius: 3px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: @subtle@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

/* ---------- группы, флажки, шкала выполнения ---------- */
QGroupBox {
    background: @surface@; border: 1px solid @line@; border-radius: 8px;
    margin-top: 22px; padding: 12px 10px 10px 10px; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 2px; padding: 0 0 4px 0; color: @text@; }
QGroupBox QWidget { font-weight: 400; }
QCheckBox, QRadioButton { spacing: 7px; }
QCheckBox::indicator, QTreeView::indicator, QListView::indicator {
    width: 14px; height: 14px; border: 1px solid @muted@; border-radius: 4px; background: @surface@;
}
QCheckBox::indicator:hover, QTreeView::indicator:hover { border-color: @accent@; }
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked {
    background: @accent@; border-color: @accent@; image: url(@CHECK@);
}
QTreeView::indicator:indeterminate { background: @accent@; border-color: @accent@; image: url(@PART@); }
QCheckBox::indicator:disabled { background: @raised@; border-color: @line@; }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @muted@; border-radius: 8px; background: @surface@; }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 @accent@, stop:0.45 @accent@, stop:0.55 @surface@, stop:1 @surface@); border-color: @accent@; }
QScrollArea, QScrollArea > QWidget > QWidget { background: @canvas@; }
QProgressBar { border: none; border-radius: 3px; background: @line2@; text-align: center; height: 6px; color: @text@; }
QProgressBar::chunk { background: @accent@; border-radius: 3px; }
QSplitter::handle { background: @line@; }
QToolTip { background: @text@; color: #FFFFFF; border: none; padding: 5px 8px; border-radius: 4px; }
QMenu { background: @surface@; border: 1px solid @line@; padding: 4px; border-radius: 8px; }
QMenu::item { padding: 5px 22px 5px 26px; border-radius: 4px; }
QMenu::item:selected { background: @pane@; color: @text@; }
QMenu::separator { height: 1px; background: @line2@; margin: 4px 8px; }
QMenu::section { color: @muted@; font-weight: 600; padding: 4px 10px; }

/* ---------- пустое состояние списков ---------- */
QLabel#emptyState { color: @muted@; background: transparent; font-size: 10pt; }

/* ---------- боковая панель действий ---------- */
QFrame#taskpane { background: @pane@; border: none; border-right: 1px solid @line@; }
QFrame#taskpane QScrollArea, QFrame#taskpane QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLabel.tpHeader, QLabel.tpHeaderMain {
    background: transparent; color: @muted@; font-weight: 600; padding: 0 8px 4px 8px;
}
QFrame.tpBody, QFrame.tpBodyMain { background: transparent; border: none; }
QPushButton.tpLink {
    background: transparent; border: none; border-radius: 4px;
    color: @text@; text-align: left; padding: 5px 8px; min-height: 16px;
}
QPushButton.tpLink:hover { background: @paneHover@; }
QPushButton.tpLink:pressed { background: @line@; }
QPushButton.tpLink:focus { border: 1px solid @accent@; }
QLabel.tpText {
    background: @surface@; color: @text@; border: 1px solid @line@; border-radius: 8px; padding: 10px;
}
"""

# цвета, которые окна программы используют в своих таблицах (у каждого оформления свои)
TOKENS = {
    "xp": {"soon": "#FFE38A", "archived": "#888888", "error_text": "#B00000",
           "check_partial": "#FFE0B2", "check_error": "#F8C8C8"},
    "brand": {"soon": PALETTE["warningTint"], "archived": PALETTE["subtle"], "error_text": PALETTE["danger"],
              "check_partial": PALETTE["warningTint"], "check_error": PALETTE["dangerTint"]},
    "standard": {"soon": "#FFE38A", "archived": "#888888", "error_text": "#B00000",
                 "check_partial": "#FFE0B2", "check_error": "#F8C8C8"},
}
LEGACY = {"seal": "brand"}      # оформление версии 0.14.0 заменено фирменным
_current = "brand"

# журнал изменений в фирменном оформлении: четыре смысловые группы вместо полутора десятков оттенков
_KIND_GROUPS = {
    "ok": ("Судебный акт", "Результат рассмотрения", "Проверка восстановлена", "Исполнительный лист"),
    "warn": ("Назначено заседание", "Дата заседания", "Обжалование"),
    "danger": ("Удалено событие", "Судебный акт снят с публикации", "Ошибка", "Сбой проверки"),
    "info": ("Изменено событие", "Судья", "Состояние дела", "Участники"),
}
_KIND_TINT = {"ok": PALETTE["accentTint"], "warn": PALETTE["warningTint"], "danger": PALETTE["dangerTint"],
              "info": PALETTE["infoTint"]}


def normalize(name):
    name = LEGACY.get(name, name)
    return name if name in TOKENS else "brand"


def current():
    return _current


def token(key):
    return TOKENS.get(_current, TOKENS["xp"]).get(key, "")


def has_taskpane(name=None):
    return normalize(name or _current) in ("xp", "brand")


def kind_color(kind, fallback=None):
    """Фон строки журнала для вида изменения: в фирменном оформлении по смысловой группе."""
    if _current != "brand":
        return fallback
    for group, kinds in _KIND_GROUPS.items():
        if kind in kinds:
            return _KIND_TINT[group]
    return None


_LEGACY_TINTS = {
    "danger": ("#F4B8B8", "#F8C8C8", "#FBE3E3", "#F9D9D9"),
    "warnStrong": ("#FFD59A",),
    "warn": ("#FFF3C4", "#FFE7B8", "#FFE38A", "#FFE0B2"),
    "ok": ("#DCEFD8", "#E3F4E1", "#D9F0D3", "#D5EBD0"),
    "info": ("#D5E8F7", "#E8EEFB", "#DDEFF7", "#E0F2F4", "#F1E6FA", "#E6E1F7", "#F6EEDF"),
    "muted": ("#555", "#555555", "#888888"),
}
_BRAND_TINTS = {"danger": PALETTE["dangerTint"], "warnStrong": "#FFE2A3", "warn": PALETTE["warningTint"],
                "ok": PALETTE["accentTint"], "info": PALETTE["infoTint"], "muted": PALETTE["muted"]}


def tint(color):
    """Цвет из окон программы, приведённый к фирменной гамме (в других оформлениях возвращается как есть)."""
    if _current != "brand" or not color:
        return color
    c = color.upper()
    for group, olds in _LEGACY_TINTS.items():
        if c in olds:
            return _BRAND_TINTS[group]
    return color


def _brand_qss():
    s = BRAND_QSS
    for k in sorted(PALETTE, key=len, reverse=True):
        s = s.replace(f"@{k}@", PALETTE[k])
    return s


def _brand_images():
    from .icons import save_png
    from .paths import app_dir
    d = app_dir() / "theme"
    d.mkdir(exist_ok=True)
    svgs = {
        "brand_arrow": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" '
                       f'stroke="{PALETTE["text2"]}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "brand_check": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.6 6.2l2.3 2.3 4.5-5" fill="none" '
                       'stroke="#FFFFFF" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "brand_part": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M3 6h6" stroke="#FFFFFF" '
                      'stroke-width="1.6" stroke-linecap="round"/></svg>',
    }
    out = {}
    for name, svg in svgs.items():
        path = d / f"{name}.png"
        save_png(svg, path, 24)
        out[name] = path.as_posix()
    return out


def _images():
    """Небольшие значки темы (стрелка списка, галочка) рисуются при запуске: у программы нет внешних файлов."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
    from .paths import app_dir
    d = app_dir() / "theme"
    d.mkdir(exist_ok=True)
    out = {}

    def make(name, draw, size=12):
        img = QImage(size, size, QImage.Format_ARGB32); img.fill(Qt.transparent)
        p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); draw(p); p.end()
        path = d / f"{name}.png"; img.save(str(path)); out[name] = path.as_posix()

    def arrow(p):
        p.setPen(Qt.NoPen); p.setBrush(QColor("#4D6185"))
        p.drawPolygon(QPolygonF([QPointF(1.5, 3.5), QPointF(10.5, 3.5), QPointF(6, 8.5)]))

    def check(p):
        pen = QPen(QColor("#21A121")); pen.setWidthF(2.2); p.setPen(pen)
        p.drawPolyline(QPolygonF([QPointF(2.5, 6), QPointF(5, 8.8), QPointF(9.7, 3)]))

    def part(p):
        p.setPen(Qt.NoPen); p.setBrush(QColor("#73C473")); p.drawRect(3, 3, 6, 6)
    make("arrow", arrow); make("check", check); make("part", part)
    return out


def apply(app, name="brand"):
    """name: 'brand' — фирменное; 'xp' — Windows XP; 'standard' — стандартное оформление системы."""
    global _current
    from PySide6.QtGui import QFont
    _current = normalize(name)
    name = _current
    if name == "brand":
        app.setStyle("Fusion")
        app.setFont(QFont("Segoe UI", 9))
        qss = _brand_qss()
        try:
            im = _brand_images()
            qss = qss.replace("@ARROW@", im["brand_arrow"]).replace("@CHECK@", im["brand_check"]).replace("@PART@", im["brand_part"])
        except Exception:  # noqa: без значков оформление всё равно применяется
            qss = qss.replace("image: url(@ARROW@);", "").replace("image: url(@CHECK@);", "").replace("image: url(@PART@);", "")
        app.setStyleSheet(qss)
    elif name == "xp":
        app.setStyle("Fusion")
        app.setFont(QFont(FONT, 8))
        try:
            im = _images()
            qss = XP_QSS.replace("@ARROW@", im["arrow"]).replace("@CHECK@", im["check"]).replace("@PART@", im["part"])
        except Exception:  # noqa — без значков тема всё равно применяется
            qss = XP_QSS.replace("image: url(@ARROW@);", "").replace("image: url(@CHECK@);", "background: #21A121;") \
                        .replace("image: url(@PART@);", "background: #73C473;")
        app.setStyleSheet(qss)
    else:
        app.setStyleSheet("")
        app.setFont(QFont("Segoe UI", 10))
