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
* { font-family: @font@; font-size: @fs@; }
QMainWindow, QDialog, QWidget#page { background: @canvas@; }
QWidget { color: @text@; }
QLabel:disabled { color: @subtle@; }

/* ---------- полоса с названием и сводкой ---------- */
QFrame#brandbar { background: @surface@; border: none; }
QLabel#brandTitle { font-family: @titleFont@; font-size: @fsTitle@; font-weight: 600; color: @text@; }
QPushButton.stat {
    background: @raised@; color: @text2@; border: 1px solid @line@; border-radius: @r1@;
    padding: 4px 10px; min-height: 16px; font-weight: 600;
}
QPushButton.stat:hover { background: @pane@; border-color: @subtle@; }
QPushButton.statWarn { background: @warningTint@; color: @warning@; border: 1px solid @warnBorder@; border-radius: @r1@;
    padding: 4px 10px; min-height: 16px; font-weight: 600; }
QPushButton.statWarn:hover { border-color: @warning@; }
QPushButton.statDanger { background: @dangerTint@; color: @danger@; border: 1px solid @dangerBorder@; border-radius: @r1@;
    padding: 4px 10px; min-height: 16px; font-weight: 600; }
QPushButton.statDanger:hover { border-color: @danger@; }

/* ---------- вкладки ---------- */
QTabWidget::pane { border: none; border-top: 1px solid @line@; background: @bg@; top: -1px; }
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
    background: @surface@; color: @text@; border: 1px solid @line@; border-radius: @r1@;
    padding: 5px 14px; min-height: 18px;
}
QPushButton:hover { background: @raised@; border-color: @subtle@; }
QPushButton:pressed { background: @pane@; padding-top: 6px; padding-bottom: 4px; }
QPushButton:focus { border: 1px solid @accent@; }
QPushButton:default { background: @accent@; color: @onAccent@; border: 1px solid @accentPress@; font-weight: 600; }
QPushButton:default:hover { background: @accentHover@; }
QPushButton:default:pressed { background: @accentPress@; }
QPushButton:disabled { color: @subtle@; background: @raised@; border-color: @line2@; }
QPushButton:checked { background: @accentTint@; color: @accentText@; border-color: @accent@; }
QDialogButtonBox QPushButton { min-width: 84px; }

/* ---------- панели инструментов, строка состояния ---------- */
QToolBar { background: @surface@; border: none; border-bottom: 1px solid @line@; spacing: 2px; padding: 5px 8px; }
QToolBar::separator { background: @line@; width: 1px; margin: 5px 6px; }
QToolButton { background: transparent; color: @text@; border: 1px solid transparent; border-radius: @r1@; padding: 4px 8px; }
QToolButton:hover { background: @pane@; }
QToolButton:pressed { background: @paneHover@; }
QToolButton:focus { border: 1px solid @accent@; }
QToolButton:checked { background: @accentTint@; color: @accentText@; }
QToolButton#primaryAction { background: @accent@; color: @onAccent@; font-weight: 600; padding: 4px 12px; }
QToolButton#primaryAction:hover { background: @accentHover@; }
QToolButton#primaryAction:pressed { background: @accentPress@; }
QToolBarExtension { border-radius: @r1@; }
QStatusBar { background: @surface@; color: @muted@; border-top: 1px solid @line@; }
QStatusBar QLabel { color: @muted@; }
QStatusBar::item { border: none; }

/* ---------- поля ввода ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox {
    background: @surface@; border: 1px solid @line@; border-bottom: 1px solid @subtle@; border-radius: @r1@;
    padding: 4px 6px; selection-background-color: @sel@; selection-color: @selText@;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QDateTimeEdit:hover, QSpinBox:hover { background: @raised@; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus {
    background: @surface@; border: 1px solid @line@; border-bottom: 2px solid @accent@;
}
QLineEdit:disabled, QDateTimeEdit:disabled { background: @raised@; color: @subtle@; border-bottom-color: @line@; }
QTextBrowser { background: @surface@; border: 1px solid @line@; border-radius: @r1@; }
QComboBox {
    background: @surface@; border: 1px solid @line@; border-radius: @r1@; padding: 3px 8px; min-height: 20px;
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
    background: @surface@; border: 1px solid @line@; border-radius: @r2@;
    gridline-color: @line2@; selection-background-color: @sel@; selection-color: @selText@; outline: none;
}
/* у таблиц правила ::item не задаются: иначе Qt перестаёт показывать цвета строк (цепочки дел, скорые заседания) */
QTreeView::item:hover, QListView::item:hover { background: @raised@; }
QTreeView::item:selected, QListView::item:selected { background: @sel@; color: @selText@; }
QTableView QTableCornerButton::section { background: @raised@; border: none; }
QHeaderView { background: @raised@; border: none; border-top-left-radius: @r2@; border-top-right-radius: @r2@;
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
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @scroll@; border-radius: 3px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: @subtle@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

/* ---------- группы, флажки, шкала выполнения ---------- */
QGroupBox {
    background: @surface@; border: 1px solid @line@; border-radius: @r2@;
    margin-top: 22px; padding: 12px 10px 10px 10px; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 2px; padding: 0 0 4px 0; color: @text@; }
QGroupBox QWidget { font-weight: 400; }
QCheckBox, QRadioButton { spacing: 7px; }
QCheckBox::indicator, QTreeView::indicator, QListView::indicator {
    width: 14px; height: 14px; border: 1px solid @muted@; border-radius: @r1@; background: @surface@;
}
QCheckBox::indicator:hover, QTreeView::indicator:hover { border-color: @accent@; }
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked {
    background: @accent@; border-color: @accent@; image: url(@CHECK@);
}
QTreeView::indicator:indeterminate { background: @accent@; border-color: @accent@; image: url(@PART@); }
QCheckBox::indicator:disabled { background: @raised@; border-color: @line@; }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @muted@; border-radius: @r2@; background: @surface@; }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 @accent@, stop:0.45 @accent@, stop:0.55 @surface@, stop:1 @surface@); border-color: @accent@; }
QScrollArea, QScrollArea > QWidget > QWidget { background: @bg@; }
QProgressBar { border: none; border-radius: 3px; background: @line2@; text-align: center; height: 6px; color: @text@; }
QProgressBar::chunk { background: @accent@; border-radius: 3px; }
QSplitter::handle { background: @line@; }
QToolTip { background: @text@; color: @canvas@; border: none; padding: 5px 8px; border-radius: @r1@; }
QMenu { background: @surface@; border: 1px solid @line@; padding: 4px; border-radius: @r2@; }
QMenu::item { padding: 5px 22px 5px 26px; border-radius: @r1@; }
QMenu::item:selected { background: @pane@; color: @text@; }
QMenu::separator { height: 1px; background: @line2@; margin: 4px 8px; }
QMenu::section { color: @muted@; font-weight: 600; padding: 4px 10px; }

/* ---------- пустое состояние списков ---------- */
QLabel#emptyState { color: @muted@; background: transparent; font-size: @fsTitle@; }

/* ---------- боковая панель действий ---------- */
QFrame#taskpane { background: @pane@; border: none; border-right: 1px solid @line@; }
QFrame#taskpane QScrollArea, QFrame#taskpane QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLabel.tpHeader, QLabel.tpHeaderMain {
    background: transparent; color: @muted@; font-weight: 600; padding: 0 8px 4px 8px;
}
QFrame.tpBody, QFrame.tpBodyMain { background: transparent; border: none; }
QPushButton.tpLink {
    background: transparent; border: none; border-radius: @r1@;
    color: @text@; text-align: left; padding: 5px 8px; min-height: 16px;
}
QPushButton.tpLink:hover { background: @paneHover@; }
QPushButton.tpLink:pressed { background: @line@; }
QPushButton.tpLink:focus { border: 1px solid @accent@; }
QLabel.tpText {
    background: @surface@; color: @text@; border: 1px solid @line@; border-radius: @r2@; padding: 10px;
}
"""

# ================================================================ варианты оформления на общей основе
# Все варианты, кроме «Windows XP» и «Стандартного», построены на одном шаблоне BRAND_QSS: у каждого своя палитра,
# шрифты, скругления и, при необходимости, дополнительные правила (градиенты, объёмные рамки, фон со звёздами).

def _mix(a, b, t):
    """Смешение двух цветов #RRGGBB: t=0 — a, t=1 — b."""
    a, b = a.lstrip("#"), b.lstrip("#")
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(ca, cb))


def _palette(base, dark=False):
    """Полная палитра из основных цветов: недостающие оттенки вычисляются."""
    p = dict(base)
    acc, surf, text = p["accent"], p["surface"], p["text"]
    p.setdefault("onAccent", "#FFFFFF")
    p.setdefault("accentHover", _mix(acc, "#FFFFFF" if dark else "#000000", 0.12))
    p.setdefault("accentPress", _mix(acc, "#000000", 0.25))
    p.setdefault("accentTint", _mix(surf, acc, 0.22 if dark else 0.12))
    p.setdefault("accentText", _mix(acc, "#FFFFFF", 0.35) if dark else _mix(acc, "#000000", 0.35))
    p.setdefault("raised", _mix(surf, text, 0.04))
    p.setdefault("pane", _mix(p["canvas"], text, 0.05))
    p.setdefault("paneHover", _mix(p["pane"], text, 0.08))
    p.setdefault("line", _mix(surf, text, 0.18))
    p.setdefault("line2", _mix(surf, text, 0.09))
    p.setdefault("text2", _mix(text, surf, 0.18))
    p.setdefault("muted", _mix(text, surf, 0.38))
    p.setdefault("subtle", _mix(text, surf, 0.55))
    p.setdefault("scroll", _mix(surf, text, 0.3))
    p.setdefault("bg", p["canvas"])
    p.setdefault("sel", acc)
    p.setdefault("selText", p["onAccent"])
    if dark:
        p.setdefault("danger", "#FF7B72"); p.setdefault("dangerTint", _mix(surf, "#F85149", 0.2))
        p.setdefault("warning", "#E3B341"); p.setdefault("warningTint", _mix(surf, "#D29922", 0.22))
        p.setdefault("infoTint", _mix(surf, "#58A6FF", 0.16)); p.setdefault("okTint", _mix(surf, "#3FB950", 0.18))
    else:
        p.setdefault("danger", "#B42318"); p.setdefault("dangerTint", "#FDECEA")
        p.setdefault("warning", "#8A5300"); p.setdefault("warningTint", "#FFF1CC")
        p.setdefault("infoTint", "#EAF0F7"); p.setdefault("okTint", p["accentTint"])
    p.setdefault("dangerBorder", _mix(p["dangerTint"], p["danger"], 0.35))
    p.setdefault("warnBorder", _mix(p["warningTint"], p["warning"], 0.35))
    p.setdefault("icon", p["text2"])
    return p


SEGOE = '"Segoe UI", "Segoe UI Variable Text", "Arial", sans-serif'

THEMES = {
    "brand": dict(title="Фирменное", dark=False, pal=PALETTE, font=SEGOE, extra=""),

    "space": dict(title="Космос", dark=True, font=SEGOE, stars=True, pal={
        "accent": "#7C6CFF", "canvas": "#0A0D1F", "bg": "transparent", "surface": "#11163A", "raised": "#171D48",
        "pane": "#0E1233", "text": "#E7E9FF", "muted": "#9CA3DC", "line": "#2A3170", "line2": "#1D2358",
        "sel": "#5B4BE8", "accentText": "#C9C2FF"},
        extra="""
QMainWindow, QDialog { background-color: @canvas@; background-image: url(@STARS@); }
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1A1250, stop:0.55 #0F1A4F, stop:1 #06324A);
    border-bottom: 1px solid #3B3FA8; }
QLabel#brandTitle { color: #FFFFFF; }
QTabBar { background: transparent; }
QTabBar::tab:selected { border-bottom: 2px solid #3DD6F5; color: #FFFFFF; }
QToolBar { background: rgba(17, 22, 58, 0.85); }
QFrame#taskpane { background: rgba(14, 18, 51, 0.82); border-right: 1px solid #2A3170; }
QPushButton:default, QToolButton#primaryAction {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7C6CFF, stop:1 #2FB8E6); border: none; }
QPushButton:default:hover, QToolButton#primaryAction:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #9186FF, stop:1 #4CCBF2); }
QStatusBar { background: rgba(10, 13, 31, 0.9); }
"""),

    "future": dict(title="Футуризм", dark=True, font='"Bahnschrift", "Segoe UI", sans-serif', r1="0px", r2="2px", pal={
        "accent": "#00E5FF", "onAccent": "#041018", "canvas": "#070B10", "surface": "#0C1219", "raised": "#101923",
        "pane": "#0A1017", "text": "#D7F9FF", "muted": "#6FA7B5", "line": "#12505E", "line2": "#0E2A33",
        "sel": "#00B8D4", "selText": "#02121A", "accentText": "#7CF3FF"},
        extra="""
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0C1219, stop:1 #150A1F);
    border-bottom: 1px solid #FF2BD6; }
QLabel#brandTitle { color: #00E5FF; }
QTabBar::tab:selected { color: #FFFFFF; border-bottom: 2px solid #FF2BD6; }
QTabBar::tab:hover { color: #00E5FF; }
QPushButton { border: 1px solid #12505E; }
QPushButton:hover { border-color: #00E5FF; color: #00E5FF; }
QPushButton:default, QToolButton#primaryAction { background: transparent; color: #00E5FF; border: 1px solid #00E5FF; }
QPushButton:default:hover, QToolButton#primaryAction:hover { background: #00E5FF; color: #041018; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid #FF2BD6; }
QHeaderView::section { color: #00E5FF; border-bottom: 1px solid #FF2BD6; }
QPushButton.tpLink:hover { color: #00E5FF; border-left: 2px solid #FF2BD6; }
QGroupBox::title { color: #FF2BD6; }
"""),

    "matrix": dict(title="Матрица", dark=True, font='"Consolas", "Lucida Console", "Courier New", monospace', r1="0px", r2="0px",
                   pal={"accent": "#00D84A", "onAccent": "#001A08", "canvas": "#010A03", "surface": "#021006", "raised": "#03160A",
                        "pane": "#020D05", "text": "#39FF7A", "text2": "#2BD463", "muted": "#1C9C47", "subtle": "#157A37",
                        "line": "#0B5A24", "line2": "#073A18", "sel": "#00B83E", "selText": "#001A08", "icon": "#2BD463",
                        "danger": "#FF4D4D", "warning": "#E6FF4D", "accentText": "#8CFFB0"},
                   extra="""
QFrame#brandbar { background: #000000; border-bottom: 1px solid #00D84A; }
QLabel#brandTitle { color: #8CFFB0; }
QTableView { gridline-color: #062E13; }
QHeaderView::section { color: #8CFFB0; }
QPushButton:default, QToolButton#primaryAction { background: #002A0E; color: #8CFFB0; border: 1px solid #00D84A; }
QPushButton:default:hover, QToolButton#primaryAction:hover { background: #00D84A; color: #001A08; }
QToolTip { background: #001A08; color: #39FF7A; border: 1px solid #00D84A; }
"""),

    "gold": dict(title="Золото", dark=True, font=SEGOE, titleFont='"Georgia", "Cambria", serif', pal={
        "accent": "#D4AF37", "onAccent": "#1A1406", "canvas": "#0D0B08", "surface": "#16130D", "raised": "#1D1911",
        "pane": "#110F0A", "text": "#F4EAD0", "muted": "#BCA878", "line": "#4A3D1E", "line2": "#2C2515",
        "sel": "#B8922A", "selText": "#140F04", "accentText": "#F1D77A", "icon": "#D9C58F"},
        extra="""
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #16130D, stop:0.5 #211A0C, stop:1 #16130D);
    border-bottom: 2px solid #D4AF37; }
QLabel#brandTitle { color: #F1D77A; }
QPushButton:default, QToolButton#primaryAction {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F7DF8E, stop:0.5 #D4AF37, stop:1 #A8841F);
    color: #1A1406; border: 1px solid #7A5C12; }
QPushButton:default:hover, QToolButton#primaryAction:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFF0B0, stop:0.5 #E6C24E, stop:1 #B8922A); }
QTabBar::tab:selected { color: #F1D77A; border-bottom: 2px solid #D4AF37; }
QHeaderView::section { color: #D9C58F; }
QGroupBox::title { color: #F1D77A; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #A8841F, stop:1 #F7DF8E); }
"""),

    "macos": dict(title="macOS", dark=False, font='"SF Pro Text", "Segoe UI", "Helvetica Neue", sans-serif', r1="6px", r2="10px",
                  pal={"accent": "#007AFF", "canvas": "#ECECEC", "surface": "#FFFFFF", "raised": "#F7F7F7",
                       "pane": "#E3E3E6", "paneHover": "#D6D6DB", "text": "#1D1D1F", "muted": "#6E6E73", "line": "#D2D2D7",
                       "line2": "#E8E8ED", "sel": "#0063E1"},
                  extra="""
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F6F6F6, stop:1 #E8E8E8); border-bottom: 1px solid #D2D2D7; }
QTabWidget::tab-bar { alignment: center; }
QTabBar { background: transparent; }
QTabBar::tab { background: #E3E3E6; color: #1D1D1F; border: 1px solid #D2D2D7; border-radius: 0px; margin: 6px 0 6px 0;
    padding: 4px 14px; }
QTabBar::tab:first { border-top-left-radius: 6px; border-bottom-left-radius: 6px; }
QTabBar::tab:last { border-top-right-radius: 6px; border-bottom-right-radius: 6px; }
QTabBar::tab:selected { background: #FFFFFF; font-weight: 600; border: 1px solid #C7C7CC; }
QTabBar::tab:hover { background: #EDEDF0; }
QPushButton { border: 1px solid #C7C7CC; }
QPushButton:default, QToolButton#primaryAction {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3D9BFF, stop:1 #007AFF); border: 1px solid #0063E1; }
QFrame#taskpane { background: #E8E8ED; }
QPushButton.tpLink:hover { background: #D6D6DB; }
QHeaderView::section { background: #FFFFFF; }
"""),

    "win98": dict(title="Windows 98", dark=False, font='"Tahoma", "MS Sans Serif", sans-serif', fs="8pt", r1="0px", r2="0px",
                  pal={"accent": "#000080", "canvas": "#C0C0C0", "surface": "#FFFFFF", "raised": "#C0C0C0", "pane": "#C0C0C0",
                       "paneHover": "#000080", "text": "#000000", "muted": "#404040", "line": "#808080", "line2": "#C0C0C0",
                       "accentTint": "#C0C0C0", "icon": "#000000"},
                  extra="""
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #000080, stop:1 #1084D0); border: none; }
QLabel#brandTitle { color: #FFFFFF; font-weight: bold; }
QPushButton, QPushButton.stat, QPushButton.statWarn, QPushButton.statDanger, QPushButton:default, QToolButton#primaryAction {
    background: #C0C0C0; color: #000000; border-style: outset; border-width: 2px;
    border-color: #FFFFFF #404040 #404040 #FFFFFF; border-radius: 0px; font-weight: normal; }
QPushButton:pressed, QToolButton#primaryAction:pressed { border-style: inset; border-color: #404040 #FFFFFF #FFFFFF #404040; }
QPushButton:default { border-color: #000000; }
QPushButton:hover, QPushButton:default:hover, QToolButton#primaryAction:hover { background: #C0C0C0; }
QToolBar { background: #C0C0C0; border-bottom: 1px solid #808080; }
QToolButton:hover { background: #C0C0C0; border-style: outset; border-width: 1px; border-color: #FFFFFF #808080 #808080 #FFFFFF; }
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QSpinBox, QComboBox, QTableView, QTreeView, QListView, QTextBrowser {
    border-style: inset; border-width: 2px; border-color: #808080 #FFFFFF #FFFFFF #808080; border-radius: 0px; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus {
    border-style: inset; border-width: 2px; border-color: #808080 #FFFFFF #FFFFFF #808080; }
QHeaderView::section { background: #C0C0C0; color: #000000; border-style: outset; border-width: 1px;
    border-color: #FFFFFF #808080 #808080 #FFFFFF; }
QTabBar { background: #C0C0C0; }
QTabBar::tab { background: #C0C0C0; color: #000000; border-style: outset; border-width: 2px; border-bottom: none;
    border-color: #FFFFFF #404040 #404040 #FFFFFF; padding: 3px 10px; margin-top: 3px; }
QTabBar::tab:selected { margin-top: 0px; font-weight: normal; border-bottom: none; }
QFrame#taskpane { background: #C0C0C0; border-right: 2px groove #808080; }
QPushButton.tpLink { color: #000080; text-decoration: underline; border: none; }
QPushButton.tpLink:hover { background: #000080; color: #FFFFFF; }
QLabel.tpText { background: #FFFFE1; border: 1px solid #000000; }
QGroupBox { background: #C0C0C0; border: 2px groove #808080; }
QStatusBar { background: #C0C0C0; color: #000000; border-top: 1px solid #808080; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: #C0C0C0; border-style: outset; border-width: 2px;
    border-color: #FFFFFF #404040 #404040 #FFFFFF; border-radius: 0px; }
QScrollBar:vertical, QScrollBar:horizontal { background: #DFDFDF; }
QProgressBar::chunk { background: #000080; border-radius: 0px; }
QToolTip { background: #FFFFE1; color: #000000; border: 1px solid #000000; }
QMenu::item:selected { background: #000080; color: #FFFFFF; }
"""),

    "aero": dict(title="Windows 7 (Aero)", dark=False, r1="3px", r2="4px", font=SEGOE, pal={
        "accent": "#3C7FB1", "canvas": "#DCE7F3", "surface": "#FFFFFF", "raised": "#F5F9FD", "pane": "#E3EEF9",
        "paneHover": "#CCE4F7", "text": "#1E395B", "muted": "#4F6C8E", "line": "#A7BCD5", "line2": "#D5E1EE",
        "sel": "#CCE8FF", "selText": "#000000", "icon": "#1E395B"},
        extra="""
QMainWindow { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EAF2FB, stop:1 #CFDFF0); }
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FBFDFF, stop:0.45 #E3EEFA, stop:0.5 #D2E4F7, stop:1 #C4DBF3);
    border-bottom: 1px solid #8DB2E3; }
QPushButton { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F2F2F2, stop:0.49 #EBEBEB, stop:0.5 #DDDDDD, stop:1 #CFCFCF);
    border: 1px solid #707070; color: #000000; }
QPushButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EAF6FD, stop:0.49 #D9F0FC, stop:0.5 #BEE6FD, stop:1 #A7D9F5);
    border: 1px solid #3C7FB1; }
QPushButton:default, QToolButton#primaryAction {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EAF6FD, stop:0.49 #D9F0FC, stop:0.5 #BEE6FD, stop:1 #A7D9F5);
    color: #000000; border: 1px solid #3C7FB1; font-weight: normal; }
QToolBar { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FAFCFE, stop:1 #E1EBF7); }
QToolButton:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FAFDFF, stop:1 #D6EBFA); border: 1px solid #A6CFEF; }
QTabBar::tab:selected { border-bottom: 2px solid #3C7FB1; }
QHeaderView::section { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #F1F5FB); color: #1E395B; }
QTableView::item:selected, QTreeView::item:selected { border: 1px solid #84ACDD; }
QFrame#taskpane { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #EEF5FC, stop:1 #DDE9F6); }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #CFF3C9, stop:0.5 #37D539, stop:1 #06B025); }
"""),

    "norton": dict(title="Norton Commander", dark=True, font='"Consolas", "Lucida Console", "Courier New", monospace',
                   r1="0px", r2="0px", pal={
        "accent": "#00AAAA", "onAccent": "#000000", "canvas": "#0000AA", "surface": "#0000AA", "raised": "#0000AA",
        "pane": "#000088", "paneHover": "#00AAAA", "text": "#55FFFF", "text2": "#55FFFF", "muted": "#AAAAAA",
        "subtle": "#5555FF", "line": "#55FFFF", "line2": "#0000D0", "sel": "#00AAAA", "selText": "#000000",
        "accentText": "#FFFF55", "icon": "#55FFFF", "warning": "#FFFF55", "danger": "#FF5555",
        "warningTint": "#555500", "dangerTint": "#660000", "okTint": "#005555", "infoTint": "#000077",
        "accentTint": "#000077"},
        extra="""
QFrame#brandbar { background: #00AAAA; border: none; }
QLabel#brandTitle { color: #000000; }
QTabBar { background: #00AAAA; }
QTabBar::tab { color: #000000; }
QTabBar::tab:selected { background: #000000; color: #FFFF55; border-bottom: none; }
QTabBar::tab:hover { color: #FFFFFF; }
QHeaderView::section { background: #0000AA; color: #FFFF55; border-bottom: 1px solid #55FFFF; }
QPushButton, QPushButton.stat { background: #00AAAA; color: #000000; border: none; }
QPushButton:hover { background: #55FFFF; color: #000000; }
QPushButton:default, QToolButton#primaryAction { background: #FFFF55; color: #000000; border: none; }
QToolBar { background: #0000AA; border-bottom: 1px solid #55FFFF; }
QToolButton { color: #55FFFF; }
QToolButton:hover { background: #00AAAA; color: #000000; }
QStatusBar { background: #00AAAA; color: #000000; }
QStatusBar QLabel { color: #000000; }
QTableView { border: 2px double #55FFFF; }
QGroupBox { border: 2px double #55FFFF; }
QGroupBox::title { color: #FFFF55; }
QFrame#taskpane { background: #000088; border-right: 1px solid #55FFFF; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #FFFF55; }
QPushButton.tpLink { background: transparent; color: #55FFFF; }
QPushButton.tpLink:hover { background: #00AAAA; color: #000000; }
QLabel.tpText { background: #0000AA; color: #55FFFF; border: 1px solid #55FFFF; }
QToolTip { background: #00AAAA; color: #000000; border: none; }
"""),

    "graphite": dict(title="Графит (тёмное)", dark=True, font=SEGOE, pal={
        "accent": "#3574F0", "canvas": "#1E1F22", "surface": "#2B2D30", "raised": "#313337", "pane": "#232428",
        "text": "#DFE1E5", "muted": "#9DA0A8", "line": "#43454A", "line2": "#393B40", "accentText": "#8FB3FF"},
        extra=""),

    "contrast": dict(title="Высокий контраст", dark=True, font=SEGOE, fs="10pt", pal={
        "accent": "#FFD600", "onAccent": "#000000", "canvas": "#000000", "surface": "#000000", "raised": "#0A0A0A",
        "pane": "#000000", "paneHover": "#333300", "text": "#FFFFFF", "text2": "#FFFFFF", "muted": "#E0E0E0",
        "subtle": "#BDBDBD", "line": "#FFFFFF", "line2": "#8A8A8A", "sel": "#FFD600", "selText": "#000000",
        "accentText": "#FFD600", "icon": "#FFFFFF", "danger": "#FF6B6B", "warning": "#FFD600",
        "dangerTint": "#4A0000", "warningTint": "#3D3300", "okTint": "#003D1A", "infoTint": "#001F4D", "accentTint": "#333300"},
        extra="""
QPushButton, QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QDateTimeEdit, QSpinBox { border: 2px solid #FFFFFF; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QToolButton:focus { border: 2px solid #FFD600; }
QTabBar::tab:selected { border-bottom: 3px solid #FFD600; color: #FFD600; }
QPushButton.tpLink:hover { background: #FFD600; color: #000000; }
QHeaderView::section { color: #FFFFFF; border-bottom: 2px solid #FFFFFF; }
"""),
}

# «Windows XP» и «Стандартное» — отдельные оформления со своими правилами
OTHER_THEMES = {"xp": "Windows XP (проводник)", "standard": "Стандартное (системное)"}
LEGACY = {"seal": "brand"}      # оформление версии 0.14.0 заменено фирменным
ORDER = ["brand", "space", "future", "matrix", "gold", "macos", "xp", "win98", "aero", "norton", "graphite", "contrast", "standard"]
_current = "brand"
_P = _palette(PALETTE)


def choices():
    """[(ключ, название)] в порядке показа в настройках."""
    return [(k, THEMES[k]["title"] if k in THEMES else OTHER_THEMES[k]) for k in ORDER]


def normalize(name):
    name = LEGACY.get(name, name)
    return name if name in THEMES or name in OTHER_THEMES else "brand"


def current():
    return _current


def is_branded(name=None):
    """Оформление на общей основе (полоса со сводкой, значки, боковая панель нового вида)."""
    return normalize(name or _current) in THEMES


def is_dark():
    return _current in THEMES and THEMES[_current].get("dark", False)


def color(key, default=""):
    """Цвет из палитры текущего оформления (для окон программы)."""
    return _P.get(key, default) if _current in THEMES else default


def token(key):
    if _current in THEMES:
        return {"soon": _P["warningTint"], "archived": _P["subtle"], "error_text": _P["danger"],
                "check_partial": _P["warningTint"], "check_error": _P["dangerTint"]}.get(key, "")
    return {"soon": "#FFE38A", "archived": "#888888", "error_text": "#B00000",
            "check_partial": "#FFE0B2", "check_error": "#F8C8C8"}.get(key, "")


def has_taskpane(name=None):
    return normalize(name or _current) != "standard"


# журнал изменений: четыре смысловые группы вместо полутора десятков оттенков
_KIND_GROUPS = {
    "ok": ("Судебный акт", "Результат рассмотрения", "Проверка восстановлена", "Исполнительный лист"),
    "warn": ("Назначено заседание", "Дата заседания", "Обжалование", "Процессуальный срок"),
    "danger": ("Удалено событие", "Судебный акт снят с публикации", "Ошибка", "Сбой проверки"),
    "info": ("Изменено событие", "Судья", "Состояние дела", "Участники", "ГАС «Правосудие»"),
}
_TINT_KEY = {"ok": "okTint", "warn": "warningTint", "danger": "dangerTint", "info": "infoTint"}


def kind_color(kind, fallback=None):
    """Фон строки журнала для вида изменения."""
    if _current not in THEMES:
        return fallback
    for group, kinds in _KIND_GROUPS.items():
        if kind in kinds:
            return _P[_TINT_KEY[group]]
    return None


_LEGACY_TINTS = {
    "danger": ("#F4B8B8", "#F8C8C8", "#FBE3E3", "#F9D9D9"),
    "warnStrong": ("#FFD59A",),
    "warn": ("#FFF3C4", "#FFE7B8", "#FFE38A", "#FFE0B2"),
    "ok": ("#DCEFD8", "#E3F4E1", "#D9F0D3", "#D5EBD0"),
    "info": ("#D5E8F7", "#E8EEFB", "#DDEFF7", "#E0F2F4", "#F1E6FA", "#E6E1F7", "#F6EEDF", "#DCE6F7"),
    "muted": ("#555", "#555555", "#888888", "#333", "#333333"),
    "error": ("#B00000",),
}


def tint(color_):
    """Цвет из окон программы, приведённый к текущему оформлению (для XP и стандартного — как есть).
    Пастельные цвета групп (цепочки дел) в тёмных оформлениях затемняются с сохранением оттенка."""
    if _current not in THEMES or not color_:
        return color_
    c = color_.upper()
    for group, olds in _LEGACY_TINTS.items():
        if c in olds:
            return {"danger": _P["dangerTint"], "warn": _P["warningTint"], "ok": _P["okTint"], "info": _P["infoTint"],
                    "muted": _P["muted"], "error": _P["danger"],
                    "warnStrong": _mix(_P["warningTint"], _P["warning"], 0.25)}[group]
    if is_dark() and len(c) == 7:
        return _mix(_P["surface"], c, 0.28)
    return color_


def build_qss(name):
    """Готовая таблица стилей для варианта на общей основе (без картинок — они подставляются в apply)."""
    t = THEMES[name]
    p = _palette(t["pal"], t.get("dark", False))
    vals = dict(p, font=t.get("font", SEGOE), titleFont=t.get("titleFont", t.get("font", SEGOE)),
                fs=t.get("fs", "9pt"), fsTitle=t.get("fsTitle", "12pt"), r1=t.get("r1", "4px"), r2=t.get("r2", "8px"))
    s = BRAND_QSS + t.get("extra", "")
    for k in sorted(vals, key=len, reverse=True):
        s = s.replace(f"@{k}@", vals[k])
    return s


def _brand_images(name, p):
    from .icons import save_png
    from .paths import app_dir
    d = app_dir() / "theme"
    d.mkdir(exist_ok=True)
    svgs = {
        "arrow": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" '
                 f'stroke="{p["text2"]}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "check": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.6 6.2l2.3 2.3 4.5-5" fill="none" '
                 f'stroke="{p["onAccent"]}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "part": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M3 6h6" stroke="{p["onAccent"]}" '
                f'stroke-width="1.6" stroke-linecap="round"/></svg>',
    }
    out = {}
    for key, svg in svgs.items():
        path = d / f"{name}_{key}.png"
        save_png(svg, path, 24)
        out[key] = path.as_posix()
    if THEMES[name].get("stars"):
        out["stars"] = _starfield(d / "space_stars.png")
    return out


def _starfield(path, size=420, n=170, seed=7):
    """Фон «Космоса»: звёзды разной яркости и пара туманностей на тёмно-синем поле (плитка без швов)."""
    import random
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient
    rnd = random.Random(seed)
    img = QImage(size, size, QImage.Format_ARGB32); img.fill(QColor("#0A0D1F"))
    p = QPainter(img); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
    for cx, cy, r, col in ((0.25, 0.3, 0.45, "#2A1B6E"), (0.8, 0.75, 0.35, "#0E3A5C")):
        g = QRadialGradient(QPointF(cx * size, cy * size), r * size)
        c1 = QColor(col); c1.setAlpha(110); c2 = QColor(col); c2.setAlpha(0)
        g.setColorAt(0, c1); g.setColorAt(1, c2)
        p.setBrush(g); p.drawRect(0, 0, size, size)
    for _ in range(n):
        x, y = rnd.uniform(0, size), rnd.uniform(0, size)
        r = rnd.choice((0.5, 0.6, 0.7, 0.9, 1.2, 1.6))
        c = QColor(rnd.choice(("#FFFFFF", "#CFD8FF", "#FFE9C4", "#BFEFFF"))); c.setAlpha(rnd.randint(90, 255))
        p.setBrush(c); p.drawEllipse(QPointF(x, y), r, r)
    p.end()
    img.save(str(path))
    return path.as_posix()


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
    """Применить оформление: ключ из ORDER (см. choices())."""
    global _current, _P
    from PySide6.QtGui import QFont
    _current = normalize(name)
    name = _current
    if name in THEMES:
        t = THEMES[name]
        _P = _palette(t["pal"], t.get("dark", False))
        app.setStyle("Fusion")
        fam = t.get("font", SEGOE).split(",")[0].strip().strip('"')
        app.setFont(QFont(fam, int(float(t.get("fs", "9pt").rstrip("pt")))))
        s = build_qss(name)
        try:
            im = _brand_images(name, _P)
            s = s.replace("@ARROW@", im["arrow"]).replace("@CHECK@", im["check"]).replace("@PART@", im["part"])
            s = s.replace("@STARS@", im.get("stars", ""))
        except Exception:  # noqa: без картинок оформление всё равно применяется
            s = s.replace("image: url(@ARROW@);", "").replace("image: url(@CHECK@);", "").replace("image: url(@PART@);", "")
            s = s.replace("background-image: url(@STARS@);", "")
        app.setStyleSheet(s)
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
