"""Оформление программы.

«brand» — фирменное оформление (по умолчанию) по дизайн-системе Blueprint (Palantir): светлая гамма Blueprint,
основной цвет Blue3, значки Blueprint, полоса с эмблемой и сводкой по делам, сворачиваемая боковая панель действий.
Остальные варианты (кроме «Windows XP» и «Стандартного») построены на том же шаблоне со своими палитрами.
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


# ================================================================ фирменное оформление (дизайн-система Blueprint)
# Оформление построено на дизайн-системе Blueprint (Palantir, github.com/palantir/blueprint, Apache-2.0),
# созданной для насыщенных данными рабочих программ. Из неё взяты:
# палитра (серые Light Gray / Gray / Dark Gray и цвета назначения Blue3, Green3, Orange3, Red3);
# смысл цвета: primary (синий) — выбор, фокус, главное действие; success (зелёный) — проверка прошла;
# warning (оранжевый) — скорое заседание; danger (красный) — сбой; иного применения цвета нет;
# сетка 4 px, высота кнопок и полей 30 px, скругление 4 px, шрифт 14 px и 12 px в таблицах (как в Blueprint Table);
# «минимальные» кнопки панелей, метки-теги (Tag minimal) для сводки, вкладки с синей чертой 3 px,
# рамка фокуса Blue3, «пустое состояние» (NonIdealState), значки Blueprint 16/20 px.
# Qt не умеет тени, поэтому возвышение (elevation) передано тонкой рамкой с прозрачностью 15 % ($pt-divider-black).
BP = {
    "black": "#111418", "dg1": "#1C2127", "dg2": "#252A31", "dg3": "#2F343C", "dg4": "#383E47", "dg5": "#404854",
    "g1": "#5F6B7C", "g2": "#738091", "g3": "#8F99A8", "g4": "#ABB3BF", "g5": "#C5CBD3",
    "lg1": "#D3D8DE", "lg2": "#DCE0E5", "lg3": "#E5E8EB", "lg4": "#EDEFF2", "lg5": "#F6F7F9", "white": "#FFFFFF",
    "blue1": "#184A90", "blue2": "#215DB0", "blue3": "#2D72D2", "blue4": "#4C90F0", "blue5": "#8ABBFF",
    "green1": "#165A36", "green2": "#1C6E42", "green3": "#238551", "green4": "#32A467", "green5": "#72CA9B",
    "orange1": "#77450D", "orange2": "#935610", "orange3": "#C87619", "orange4": "#EC9A3C", "orange5": "#FBB360",
    "red1": "#8E292C", "red2": "#AC2F33", "red3": "#CD4246", "red4": "#E76A6E", "red5": "#FA999C",
}

PALETTE = {
    "accent": BP["blue3"], "accentHover": BP["blue2"], "accentPress": BP["blue1"], "accentText": BP["blue2"],
    "canvas": BP["lg5"], "surface": BP["white"], "raised": BP["lg5"], "pane": BP["lg4"], "paneHover": BP["lg3"],
    "line": "#D1D4D7", "line2": "#E7E8E9",            # rgba(#111418, 0.15) и 0.08 на белом
    "text": BP["dg1"], "text2": BP["dg3"], "muted": BP["g1"], "subtle": BP["g3"], "scroll": BP["g5"],
    "icon": BP["g1"], "sel": "#D5E3F6", "selText": BP["dg1"],      # выделение строки: Blue3 20 % (Blueprint Table)
    "ok": BP["green3"], "danger": BP["red3"], "warning": BP["orange3"],
    "okText": BP["green2"], "dangerText": BP["red2"], "warningText": BP["orange2"],
}

BRAND_QSS = """
* { font-family: @font@; font-size: @fs@; }
QMainWindow, QDialog, QWidget#page { background: @canvas@; }
QWidget { color: @text@; }
QLabel:disabled { color: @subtle@; }

/* ---------- навигационная полоса (Navbar, 50 px) и сводка метками (Tag minimal) ---------- */
QFrame#brandbar { background: @surface@; border: none; border-bottom: 1px solid @line@; }
QLabel#brandTitle { font-family: @titleFont@; font-size: @fsTitle@; font-weight: 600; color: @text@; }
QPushButton#brandAuthor { background: transparent; border: none; color: @muted@; font-size: @fsSmall@;
    padding: 2px 4px; min-height: 0px; }
QPushButton#brandAuthor:hover { color: @accentText@; text-decoration: underline; background: transparent; }
QPushButton.stat, QPushButton.statWarn, QPushButton.statDanger {
    border: none; border-radius: @r1@; padding: 3px 8px; min-height: 16px; font-size: @fsSmall@; font-weight: 600; }
QPushButton.stat { background: @neutralTag@; color: @text@; }
QPushButton.stat:hover { background: @neutralTagHover@; }
QPushButton.statWarn { background: @warningTint@; color: @warningText@; }
QPushButton.statWarn:hover { background: @warningTagHover@; }
QPushButton.statDanger { background: @dangerTint@; color: @dangerText@; }
QPushButton.statDanger:hover { background: @dangerTagHover@; }

/* ---------- вкладки (Tabs): текст, при выборе — цвет и черта 3 px ---------- */
QTabWidget::pane { border: none; border-top: 1px solid @line@; background: @bg@; top: -1px; }
QTabWidget::tab-bar { left: 12px; }
QTabBar { background: @surface@; }
QTabBar::tab {
    background: transparent; color: @text@; border: none; border-bottom: 3px solid transparent;
    padding: 6px 2px 5px 2px; margin-right: 20px; min-height: 18px;
}
QTabBar::tab:hover { color: @accent@; }
QTabBar::tab:selected { color: @accent@; border-bottom: 3px solid @accent@; }

/* ---------- кнопки (Button): высота 30 px ---------- */
QPushButton {
    background: @raised@; color: @text@; border: 1px solid @line@; border-radius: @r1@;
    padding: 4px 10px; min-height: 20px;
}
QPushButton:hover { background: @pane@; }
QPushButton:pressed { background: @paneHover@; }
QPushButton:focus { border: 1px solid @focus@; }
QPushButton:default { background: @accent@; color: @onAccent@; border: 1px solid @accentPress@; }
QPushButton:default:hover { background: @accentHover@; }
QPushButton:default:pressed { background: @accentPress@; }
QPushButton:disabled { color: @subtle@; background: @raised@; border-color: @line2@; }
QPushButton:checked { background: @accentTint@; color: @accentText@; border-color: @accent@; }
QDialogButtonBox QPushButton { min-width: 80px; }
/* опасное действие (удаление) и акцентное (анализ дела): QPushButton с классом danger / gold */
QPushButton.danger { background: @danger@; color: #FFFFFF; border: 1px solid @dangerBorder@; }
QPushButton.danger:hover { background: @dangerHover@; }
QPushButton.danger:pressed { background: @dangerPress@; }
QPushButton.danger:focus { border: 1px solid @focus@; }
QPushButton.gold { background: @gold@; color: @onGold@; border: 1px solid @goldPress@; font-weight: 600; }
QPushButton.gold:hover { background: @goldHover@; }
QPushButton.gold:pressed { background: @goldPress@; }
QPushButton.danger:disabled, QPushButton.gold:disabled { color: @subtle@; background: @raised@; border-color: @line2@; }

/* ---------- панели инструментов: «минимальные» кнопки; строка состояния ---------- */
QToolBar { background: @surface@; border: none; border-bottom: 1px solid @line@; spacing: 2px; padding: 5px 10px; }
QToolBar::separator { background: @line@; width: 1px; margin: 4px 6px; }
QToolButton { background: transparent; color: @text@; border: 1px solid transparent; border-radius: @r1@;
    padding: 4px 8px; min-height: 20px; }
QToolButton:hover { background: @neutralTag@; }
QToolButton:pressed { background: @neutralTagHover@; }
QToolButton:focus { border: 1px solid @focus@; }
QToolButton:checked { background: @accentTint@; color: @accentText@; }
QToolButton#primaryAction { background: @accent@; color: @onAccent@; padding: 4px 12px; }
QToolButton#primaryAction:hover { background: @accentHover@; }
QToolButton#primaryAction:pressed { background: @accentPress@; }
QToolBarExtension { border-radius: @r1@; }
QStatusBar { background: @surface@; color: @muted@; border-top: 1px solid @line@; }
QStatusBar QLabel { color: @muted@; }
QStatusBar::item { border: none; }

/* ---------- поля ввода (InputGroup, HTMLSelect): высота 30 px, фокус — рамка Blue3 ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox {
    background: @surface@; border: 1px solid @inputBorder@; border-radius: @r1@;
    padding: 4px 8px; min-height: 20px; selection-background-color: @textSel@; selection-color: @text@;
}
QPlainTextEdit, QTextEdit { min-height: 0px; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus { border: 1px solid @focus@; }
QLineEdit:disabled, QDateTimeEdit:disabled { background: @raised@; color: @subtle@; border-color: @line2@; }
QTextBrowser { background: @surface@; border: 1px solid @line@; border-radius: @r1@; }
QComboBox {
    background: @raised@; border: 1px solid @line@; border-radius: @r1@; padding: 4px 8px; min-height: 20px;
}
QComboBox:hover { background: @pane@; }
QComboBox:focus { border-color: @focus@; }
QComboBox::drop-down { width: 24px; border: none; }
QComboBox::down-arrow { image: url(@ARROW@); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: @surface@; border: 1px solid @line@; outline: none;
    selection-background-color: @neutralTag@; selection-color: @text@; padding: 5px;
}

/* ---------- таблицы (Blueprint Table: 12 px, заголовок полужирный, выделение Blue3 20 %) ---------- */
QTableView, QTreeView, QListView {
    background: @surface@; border: 1px solid @line@; border-radius: @r2@;
    gridline-color: @line2@; selection-background-color: @sel@; selection-color: @selText@; outline: none;
}
QTableView { font-size: @fsSmall@; }
/* у таблиц правила ::item не задаются: иначе Qt перестаёт показывать цвета строк (цепочки дел, скорые заседания) */
QTreeView::item:hover, QListView::item:hover { background: @neutralTag@; }
QTreeView::item:selected, QListView::item:selected { background: @sel@; color: @selText@; }
QTableView QTableCornerButton::section { background: @raised@; border: none; }
QHeaderView { background: @raised@; border: none; border-top-left-radius: @r2@; border-top-right-radius: @r2@;
    qproperty-defaultAlignment: "AlignLeft|AlignVCenter"; }
QHeaderView::section {
    background: @raised@; color: @text@; font-weight: 600; font-size: @fsSmall@;
    border: none; border-bottom: 1px solid @line@; border-right: 1px solid @line2@;
    padding: 5px 8px;
}
QHeaderView::section:hover { background: @pane@; }

/* ---------- полосы прокрутки ---------- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @scroll@; border-radius: 3px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: @subtle@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

/* ---------- группы (Card), флажки (Checkbox 16 px), шкала выполнения ---------- */
QGroupBox {
    background: @surface@; border: 1px solid @line@; border-radius: @r2@;
    margin-top: 24px; padding: 14px 12px 12px 12px; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 2px; padding: 0 0 6px 0; color: @text@; }
QGroupBox QWidget { font-weight: 400; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QTreeView::indicator, QListView::indicator {
    width: 14px; height: 14px; border: 1px solid @inputBorder@; border-radius: 2px; background: @raised@;
}
QCheckBox::indicator:hover, QTreeView::indicator:hover { background: @pane@; }
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked {
    background: @accent@; border-color: @accentPress@; image: url(@CHECK@);
}
QTreeView::indicator:indeterminate { background: @accent@; border-color: @accentPress@; image: url(@PART@); }
QCheckBox::indicator:disabled { background: @pane@; border-color: @line2@; }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @inputBorder@; border-radius: 8px; background: @raised@; }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 @onAccent@, stop:0.3 @onAccent@, stop:0.4 @accent@, stop:1 @accent@); border-color: @accentPress@; }
QScrollArea, QScrollArea > QWidget > QWidget { background: @bg@; }
QProgressBar { border: none; border-radius: 4px; background: @neutralTag@; text-align: center; height: 8px; color: @text@; }
QProgressBar::chunk { background: @accent@; border-radius: 4px; }
QSplitter::handle { background: @line@; }
QToolTip { background: @tooltipBg@; color: @tooltipText@; border: none; padding: 8px 10px; border-radius: @r1@; }
QMenu { background: @surface@; border: 1px solid @line@; padding: 5px; border-radius: @r1@; }
QMenu::item { padding: 5px 16px 5px 28px; border-radius: 2px; }
QMenu::item:selected { background: @neutralTag@; color: @text@; }
QMenu::separator { height: 1px; background: @line2@; margin: 5px 6px; }
QMenu::section { color: @muted@; font-weight: 600; padding: 5px 7px; }

/* ---------- пустое состояние (NonIdealState) ---------- */
QLabel#emptyState { color: @muted@; background: transparent; }

/* ---------- боковая панель действий: пункты как Menu, подписи групп как MenuDivider ---------- */
QFrame#taskpane { background: @pane@; border: none; border-right: 1px solid @line@; }
QFrame#taskpane QScrollArea, QFrame#taskpane QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLabel.tpHeader, QLabel.tpHeaderMain {
    background: transparent; color: @text@; font-weight: 600; padding: 0 7px 4px 7px;
}
QFrame.tpBody, QFrame.tpBodyMain { background: transparent; border: none; }
QPushButton.tpLink {
    background: transparent; border: none; border-radius: 2px;
    color: @text@; text-align: left; padding: 5px 7px; min-height: 18px;
}
QPushButton.tpLink:hover { background: @neutralTag@; }
QPushButton.tpLink:pressed { background: @neutralTagHover@; }
QPushButton.tpLink:focus { border: 1px solid @focus@; }
QLabel.tpText {
    background: @surface@; color: @text@; border: 1px solid @line@; border-radius: @r2@; padding: 12px;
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
    """Полная палитра из основных цветов по правилам Blueprint: недостающие оттенки вычисляются.
    Цвета назначения (success / warning / danger) — Blueprint: в светлых темах Green3 / Orange3 / Red3,
    в тёмных — Green4 / Orange4 / Red4; подложки меток — тот же цвет с прозрачностью 15 % (в тёмных 25 %)."""
    p = dict(base)
    acc, surf, text = p["accent"], p["surface"], p["text"]
    a = 0.25 if dark else 0.15
    p.setdefault("onAccent", "#FFFFFF")
    p.setdefault("accentHover", _mix(acc, "#FFFFFF" if dark else "#000000", 0.12))
    p.setdefault("accentPress", _mix(acc, "#000000", 0.25))
    p.setdefault("accentTint", _mix(surf, acc, a))
    p.setdefault("accentText", _mix(acc, "#FFFFFF", 0.35) if dark else _mix(acc, "#000000", 0.2))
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
        for k, v in (("ok", BP["green4"]), ("warning", BP["orange4"]), ("danger", BP["red4"]),
                     ("okText", BP["green5"]), ("warningText", BP["orange5"]), ("dangerText", BP["red5"])):
            p.setdefault(k, v)
    else:
        for k, v in (("ok", BP["green3"]), ("warning", BP["orange3"]), ("danger", BP["red3"]),
                     ("okText", BP["green2"]), ("warningText", BP["orange2"]), ("dangerText", BP["red2"])):
            p.setdefault(k, v)
    p.setdefault("okTint", _mix(surf, p["ok"], a))
    p.setdefault("warningTint", _mix(surf, p["warning"], a))
    p.setdefault("dangerTint", _mix(surf, p["danger"], a))
    p.setdefault("infoTint", _mix(surf, BP["blue4"] if dark else BP["blue3"], a * 0.7))
    p.setdefault("warningTagHover", _mix(surf, p["warning"], a + 0.1))
    p.setdefault("dangerTagHover", _mix(surf, p["danger"], a + 0.1))
    p.setdefault("neutralTag", _mix(surf, BP["g3"], a))
    p.setdefault("neutralTagHover", _mix(surf, BP["g3"], a + 0.12))
    p.setdefault("dangerBorder", _mix(p["dangerTint"], p["danger"], 0.35))
    p.setdefault("warnBorder", _mix(p["warningTint"], p["warning"], 0.35))
    p.setdefault("focus", acc)
    p.setdefault("dangerHover", _mix(p["danger"], "#FFFFFF", 0.12))
    p.setdefault("dangerPress", _mix(p["danger"], "#000000", 0.18))
    p.setdefault("gold", "#C9A45C")
    p.setdefault("onGold", "#14263D")
    p.setdefault("goldHover", _mix(p["gold"], "#FFFFFF", 0.15))
    p.setdefault("goldPress", _mix(p["gold"], "#000000", 0.18))
    p.setdefault("inputBorder", _mix(surf, text, 0.22))
    p.setdefault("textSel", _mix(surf, "#7DBCFF", 0.45 if dark else 0.6))
    p.setdefault("tooltipBg", _mix(text, surf, 0.12))
    p.setdefault("tooltipText", surf)
    p.setdefault("icon", p["muted"])
    return p


SEGOE = '"Segoe UI", "Segoe UI Variable Text", "Arial", sans-serif'

THEMES = {
    "brand": dict(title="Фирменное", dark=False, pal=PALETTE, font=SEGOE, extra=""),

    # «CourtMonitor» — основное оформление (по листу «CourtMonitor - кнопки и значки» от 04.11.2026):
    # глубокий тёмно-синий #14263D и латунное золото #C9A45C; кнопки — тёмно-синие с белым текстом, главное
    # действие — светлее и насыщеннее, «Анализ дела» — золотая, удаление — тёмно-красная #B23A3A, успех — #2E7D5B;
    # фокус — золотая рамка;
    # подсказки — тёмная плашка с золотой рамкой; флажки — зелёные переключатели; значки — собственное семейство.
    # Из вариантов листа отклонены: разноцветные значки (Excel зелёный, папка жёлтая) — значок одного цвета;
    # золотая заливка главной кнопки при наведении — золото остаётся знаком «Анализа дела» и фокуса.
    "navy": dict(title="CourtMonitor (синий с золотом)", dark=True, font=SEGOE, r1="6px", r2="8px", pal={
        "accent": "#C9A45C", "accentHover": "#D8B672", "accentPress": "#A8853F", "accentText": "#E3C78A",
        "onAccent": "#14263D", "canvas": "#0F1D30", "surface": "#14263D", "raised": "#1B314E", "pane": "#112137",
        "paneHover": "#1D3757", "text": "#E9EEF5", "text2": "#C9D3E0", "muted": "#9AA8BA", "subtle": "#6B7280",
        "line": "#2B4466", "line2": "#1F3552", "scroll": "#34507A", "inputBorder": "#35507A",
        "sel": "#24476F", "selText": "#FFFFFF", "focus": "#C9A45C", "icon": "#C9D3E0", "textSel": "#3A5F8E",
        "ok": "#2E7D5B", "okText": "#7BCFA4", "danger": "#B23A3A", "dangerText": "#F29A9A",
        "tooltipBg": "#0B1626", "tooltipText": "#E9EEF5"},
        extra="""
QFrame#brandbar { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #14263D, stop:0.6 #172C47, stop:1 #14263D);
    border-bottom: 2px solid #C9A45C; }
QLabel#brandTitle { color: #E3C78A; }
QPushButton#brandAuthor { color: #A99A7A; background: transparent; border: none; }
QPushButton#brandAuthor:hover { color: #E3C78A; background: transparent; border: none; }
QTabBar { background: transparent; }
QTabBar::tab:selected { color: #E3C78A; border-bottom: 3px solid #C9A45C; }

/* кнопки: тёмно-синие с белым текстом, фокус — золотая рамка */
QPushButton { background: #1E3A5F; color: #E9EEF5; border: 1px solid #2E4E78; }
QPushButton:hover { background: #24476F; border-color: #3A5F8E; }
QPushButton:pressed { background: #183150; border-color: #2E4E78; }
QPushButton:focus { border: 1px solid #C9A45C; }
QPushButton:disabled { background: #1A2A40; color: #6B7280; border-color: #22344D; }
QPushButton:default, QToolButton#primaryAction { background: #2D5A8C; color: #FFFFFF; border: 1px solid #3A6CA3; }
QPushButton:default:hover, QToolButton#primaryAction:hover { background: #3567A0; }
QPushButton:default:pressed, QToolButton#primaryAction:pressed { background: #234A75; }
QPushButton:checked { background: #3A3220; color: #E3C78A; border-color: #C9A45C; }

/* панели инструментов: значки без рамки, при наведении — плитка */
QToolBar { background: #14263D; border-bottom: 1px solid #2B4466; }
QToolButton { color: #E9EEF5; }
QToolButton:hover { background: #1D3757; border: 1px solid #2E4E78; }
QToolButton:pressed { background: #183150; }
QToolButton:focus { border: 1px solid #C9A45C; }
QToolButton#dangerAction:hover { background: #3A1E26; border-color: #B23A3A; color: #F29A9A; }

QHeaderView, QHeaderView::section, QTableView QTableCornerButton::section { background: #1B314E; color: #C9D3E0; }
QGroupBox::title { color: #E3C78A; }
QToolTip { background: #0B1626; color: #E9EEF5; border: 1px solid #8C7442; padding: 6px 9px; }
QStatusBar { background: #0F1D30; }

/* флажки — переключатели (как на листах: вкл. — зелёный #2E7D5B с белой ручкой, выкл. — серый) */
QCheckBox::indicator { width: 34px; height: 18px; border: none; background: transparent; border-radius: 0px;
    image: url(@SWOFF@); }
QCheckBox::indicator:hover { background: transparent; image: url(@SWOFFH@); }
QCheckBox::indicator:checked { background: transparent; border: none; image: url(@SWON@); }
QCheckBox::indicator:checked:hover { image: url(@SWONH@); }
QCheckBox::indicator:disabled { background: transparent; image: url(@SWDIS@); }
QCheckBox::indicator:checked:disabled { image: url(@SWONDIS@); }
"""),

    # «Синий с оранжевым» — светлое оформление по палитре пользователя от 05.11.2026 (пять цветов):
    # #004E98 — фирменная полоса и нажатие, #3A6EA5 — главное действие, выделение и фокус, #FF6700 — единственный
    # яркий акцент («Анализ дела», выбранная вкладка, скорые заседания), #EBEBEB — фон окна, #C0C0C0 — рамки.
    # Кнопки — «таблетки» с полным скруглением, как на образце; поверхности таблиц и карточек — белые.
    "orange": dict(title="Синий с оранжевым", dark=False, font=SEGOE, r1="6px", r2="10px", pal={
        "accent": "#3A6EA5", "accentHover": "#2F5E92", "accentPress": "#004E98", "accentText": "#004E98",
        "onAccent": "#FFFFFF", "canvas": "#EBEBEB", "surface": "#FFFFFF", "raised": "#F5F5F5", "pane": "#E2E2E2",
        "paneHover": "#D6D6D6", "text": "#1E2430", "text2": "#3A4250", "muted": "#5C6470", "subtle": "#8C8C8C",
        "line": "#C0C0C0", "line2": "#DADADA", "scroll": "#C0C0C0", "inputBorder": "#C0C0C0",
        "sel": "#D8E3F0", "selText": "#1E2430", "focus": "#3A6EA5", "icon": "#3A6EA5",
        "warning": "#FF6700", "warningText": "#B84A00", "gold": "#FF6700", "onGold": "#FFFFFF",
        "tooltipBg": "#004E98", "tooltipText": "#FFFFFF"},
        extra="""
QFrame#brandbar { background: #004E98; border: none; border-bottom: 3px solid #FF6700; }
QLabel#brandTitle { color: #FFFFFF; }
QPushButton#brandAuthor { color: #C9D8EA; background: transparent; border: none; }
QPushButton#brandAuthor:hover { color: #FFFFFF; background: transparent; border: none; }
QFrame#brandbar QPushButton.stat { background: #3A6EA5; color: #FFFFFF; }
QFrame#brandbar QPushButton.stat:hover { background: #4A7DB3; }
QFrame#brandbar QPushButton.statWarn { background: #FF6700; color: #FFFFFF; }
QFrame#brandbar QPushButton.statWarn:hover { background: #FF7D26; }

QTabBar { background: #FFFFFF; }
QTabBar::tab:hover { color: #004E98; }
QTabBar::tab:selected { color: #004E98; border-bottom: 3px solid #FF6700; }

/* кнопки-«таблетки», как на образце палитры */
QPushButton { background: #EBEBEB; color: #1E2430; border: 1px solid #C0C0C0; border-radius: 15px; padding: 4px 16px; }
QPushButton:hover { background: #E0E0E0; }
QPushButton:pressed { background: #C0C0C0; }
QPushButton:focus { border: 1px solid #3A6EA5; }
QPushButton:disabled { background: #F2F2F2; color: #A6A6A6; border-color: #DADADA; }
QPushButton:default, QToolButton#primaryAction { background: #3A6EA5; color: #FFFFFF; border: 1px solid #3A6EA5; }
QPushButton:default:hover, QToolButton#primaryAction:hover { background: #2F5E92; }
QPushButton:default:pressed, QToolButton#primaryAction:pressed { background: #004E98; }
QPushButton.gold { border-radius: 15px; }
QPushButton.danger { border-radius: 15px; }
QDialogButtonBox QPushButton { min-width: 90px; }

QToolBar { background: #FFFFFF; border-bottom: 1px solid #C0C0C0; }
QToolButton { border-radius: 15px; padding: 4px 12px; }
QToolButton:hover { background: #EBEBEB; }
QToolButton:pressed { background: #C0C0C0; }
QToolButton#primaryAction { padding: 4px 16px; }
QToolButton#dangerAction:hover { background: #FBE3E3; color: #AC2F33; }

QHeaderView, QHeaderView::section, QTableView QTableCornerButton::section { background: #F5F5F5; color: #004E98; }
QGroupBox::title { color: #004E98; }
QFrame#taskpane { background: #F5F5F5; border-right: 1px solid #C0C0C0; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #004E98; }
QPushButton.tpLink { border-radius: 6px; }
QPushButton.tpLink:hover { background: #E2E9F2; color: #004E98; }
QProgressBar::chunk { background: #FF6700; }
QToolTip { background: #004E98; color: #FFFFFF; border: none; }
QStatusBar { background: #EBEBEB; border-top: 1px solid #C0C0C0; }
"""),

    # «Графит с красным» — палитра «Сила» (05.11.2026): графит #1F2933, красный #E63946, белый #F8F9FA.
    # Графит — полоса, главное действие, текст; красный — единственный акцент (черта под полосой и вкладкой,
    # скорые заседания, «Анализ дела» — сплошная заливка). Удаление — белая кнопка с красным контуром, чтобы
    # не совпасть по виду с «Анализом дела».
    "graphite_red": dict(title="Графит с красным", dark=False, font=SEGOE, r1="5px", r2="8px", pal={
        "accent": "#1F2933", "accentHover": "#323F4B", "accentPress": "#11181F", "accentText": "#1F2933",
        "onAccent": "#FFFFFF", "canvas": "#F8F9FA", "surface": "#FFFFFF", "raised": "#F1F3F5", "pane": "#EEF0F2",
        "paneHover": "#E2E5E9", "text": "#1F2933", "text2": "#323F4B", "muted": "#616E7C", "subtle": "#9AA5B1",
        "line": "#D3D8DE", "line2": "#E8EBEE", "inputBorder": "#C5CCD3", "sel": "#E4E7EB", "selText": "#1F2933",
        "focus": "#E63946", "icon": "#1F2933", "warning": "#E63946", "warningText": "#B8232F",
        "gold": "#E63946", "onGold": "#FFFFFF", "danger": "#B8232F", "dangerText": "#B8232F",
        "tooltipBg": "#1F2933", "tooltipText": "#F8F9FA"},
        extra="""
QFrame#brandbar { background: #1F2933; border: none; border-bottom: 3px solid #E63946; }
QLabel#brandTitle { color: #F8F9FA; }
QPushButton#brandAuthor { color: #9AA5B1; background: transparent; border: none; }
QPushButton#brandAuthor:hover { color: #F8F9FA; background: transparent; border: none; }
QFrame#brandbar QPushButton.stat { background: #323F4B; color: #F8F9FA; }
QFrame#brandbar QPushButton.statWarn { background: #E63946; color: #FFFFFF; }
QTabBar { background: #FFFFFF; }
QTabBar::tab:hover { color: #E63946; }
QTabBar::tab:selected { color: #1F2933; border-bottom: 3px solid #E63946; font-weight: 600; }
QPushButton.danger { background: #FFFFFF; color: #B8232F; border: 1px solid #E63946; }
QPushButton.danger:hover { background: #FDECEE; }
QPushButton.danger:pressed { background: #F9D5D9; }
QToolButton#dangerAction:hover { background: #FDECEE; color: #B8232F; }
QHeaderView, QHeaderView::section, QTableView QTableCornerButton::section { background: #F1F3F5; color: #1F2933; }
QGroupBox::title { color: #1F2933; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #1F2933; }
QPushButton.tpLink:hover { background: #E4E7EB; }
QProgressBar::chunk { background: #E63946; }
"""),

    # «Синий с голубым» — палитра «Технологичность» (05.11.2026): синий #123B73, белый #FFFFFF, голубой #3BA7FF.
    # Синий — полоса, главное действие, заголовки; голубой — акцент (черта под полосой и вкладкой, фокус,
    # «Анализ дела» с тёмным текстом: белый на голубом нечитаем); фон окна — белый с лёгкой синевой.
    "tech_blue": dict(title="Синий с голубым", dark=False, font=SEGOE, r1="6px", r2="10px", pal={
        "accent": "#123B73", "accentHover": "#1B4C8F", "accentPress": "#0B2850", "accentText": "#123B73",
        "onAccent": "#FFFFFF", "canvas": "#F3F7FC", "surface": "#FFFFFF", "raised": "#F3F7FC", "pane": "#E8F0FA",
        "paneHover": "#D7E6F7", "text": "#0E2748", "text2": "#1D3A63", "muted": "#566B88", "subtle": "#8FA0B7",
        "line": "#CBD8E8", "line2": "#E3EBF5", "inputBorder": "#BCCDE2", "sel": "#DCEEFF", "selText": "#0E2748",
        "focus": "#3BA7FF", "icon": "#123B73", "gold": "#3BA7FF", "onGold": "#0B2447",
        "tooltipBg": "#123B73", "tooltipText": "#FFFFFF"},
        extra="""
QFrame#brandbar { background: #123B73; border: none; border-bottom: 3px solid #3BA7FF; }
QLabel#brandTitle { color: #FFFFFF; }
QPushButton#brandAuthor { color: #A9C8EC; background: transparent; border: none; }
QPushButton#brandAuthor:hover { color: #FFFFFF; background: transparent; border: none; }
QFrame#brandbar QPushButton.stat { background: #1E4F92; color: #FFFFFF; }
QFrame#brandbar QPushButton.statWarn { background: #3BA7FF; color: #0B2447; }
QTabBar { background: #FFFFFF; }
QTabBar::tab:hover { color: #3BA7FF; }
QTabBar::tab:selected { color: #123B73; border-bottom: 3px solid #3BA7FF; font-weight: 600; }
QHeaderView, QHeaderView::section, QTableView QTableCornerButton::section { background: #F3F7FC; color: #123B73; }
QGroupBox::title { color: #123B73; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #123B73; }
QPushButton.tpLink:hover { background: #DCEEFF; color: #123B73; }
QProgressBar::chunk { background: #3BA7FF; }
"""),

    # «Бордо с графитом» — палитра от 05.11.2026: Alice Blue #ECF4F7, Charcoal #39404B, Burgundy #910029.
    # Графит — полоса, главное действие, текст; бордо — единственный акцент (черта под полосой и вкладкой,
    # скорые заседания, «Анализ дела»); фон — холодный светлый Alice Blue, таблицы и карточки — белые.
    # Удаление — белая кнопка с бордовым контуром, чтобы не совпасть с бордовой «Анализ дела».
    "burgundy": dict(title="Бордо с графитом", dark=False, font=SEGOE, r1="8px", r2="12px", pal={
        "accent": "#39404B", "accentHover": "#4A525F", "accentPress": "#262B33", "accentText": "#39404B",
        "onAccent": "#FFFFFF", "canvas": "#ECF4F7", "surface": "#FFFFFF", "raised": "#F5F9FB", "pane": "#E1EBEF",
        "paneHover": "#D3E0E6", "text": "#2A3039", "text2": "#39404B", "muted": "#5E6774", "subtle": "#97A0AB",
        "line": "#CBD6DC", "line2": "#E3EBEF", "inputBorder": "#BFCBD2", "sel": "#D6E2E8", "selText": "#2A3039",
        "focus": "#910029", "icon": "#39404B", "warning": "#910029", "warningText": "#910029",
        "gold": "#910029", "onGold": "#FFFFFF", "danger": "#910029", "dangerText": "#910029",
        "tooltipBg": "#39404B", "tooltipText": "#ECF4F7"},
        extra="""
QFrame#brandbar { background: #39404B; border: none; border-bottom: 3px solid #910029; }
QLabel#brandTitle { color: #ECF4F7; }
QPushButton#brandAuthor { color: #AEB6C0; background: transparent; border: none; }
QPushButton#brandAuthor:hover { color: #ECF4F7; background: transparent; border: none; }
QFrame#brandbar QPushButton.stat { background: #4A525F; color: #ECF4F7; }
QFrame#brandbar QPushButton.statWarn { background: #910029; color: #FFFFFF; }
QTabBar { background: #FFFFFF; }
QTabBar::tab:hover { color: #910029; }
QTabBar::tab:selected { color: #2A3039; border-bottom: 3px solid #910029; font-weight: 600; }
QPushButton.danger { background: #FFFFFF; color: #910029; border: 1px solid #910029; }
QPushButton.danger:hover { background: #F8E8EC; }
QPushButton.danger:pressed { background: #F0D2DA; }
QToolButton#dangerAction:hover { background: #F8E8EC; color: #910029; }
QHeaderView, QHeaderView::section, QTableView QTableCornerButton::section { background: #F5F9FB; color: #39404B; }
QGroupBox::title { color: #910029; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #910029; }
QFrame#taskpane { background: #E1EBEF; }
QPushButton.tpLink:hover { background: #D3E0E6; }
QProgressBar::chunk { background: #910029; }
"""),

    # «Современное». Фиксация референса (методика design-reference-lock):
    # основное направление — Attio (карточка стиля Refero «Precision Digital Toolkit»): белый фон, монохром «чернил»,
    # разделение тонкими рамками, цвет только для взаимодействия и статусов, шрифт Inter;
    # сохранено: главное действие и выбранная вкладка — «чернила» #1C1D1F; рамки Slate/Stone; синий #407FF2 — только
    # фокус и выделение строки; скругления по ролям: кнопки 10, поля 7, таблицы и группы 8, метки 4, вкладки 0;
    # заимствовано: у Things — боковая панель-список без рамок с мягкой подложкой при наведении;
    # отклонено: засечный шрифт заголовков Attio (в рабочем окне нет заголовков крупнее 28 px), градиенты, тени,
    # тёмные полосы; статусы — тёмный текст на бледной подложке (зелёный, янтарный, красный Attio).
    "modern": dict(title="Современное", dark=False, font='"Inter", "Segoe UI", sans-serif', fs="14px", fsSmall="13px",
                   fsTitle="16px", r1="7px", r2="8px", chainSoft=0.45, fonts=("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf"),
                   pal={"accent": "#1C1D1F", "accentHover": "#3A3C40", "accentPress": "#000000", "accentText": "#1C1D1F",
                        "accentTint": "#F3F4F6", "onAccent": "#FFFFFF",
                        "canvas": "#FFFFFF", "surface": "#FFFFFF", "raised": "#FFFFFF", "pane": "#F3F4F6",
                        "paneHover": "#E4E7EC", "line": "#D3D8DF", "line2": "#E4E7EC",
                        "text": "#1C1D1F", "text2": "#505967", "muted": "#6F7988", "subtle": "#8F99A8", "scroll": "#B5BDC9",
                        "icon": "#6F7988", "sel": "#E3ECFD", "selText": "#1C1D1F", "focus": "#407FF2",
                        "inputBorder": "#D3D8DF", "textSel": "#CFE0FF",
                        "ok": "#075A39", "okText": "#075A39", "okTint": "#E6F1EC",
                        "warning": "#705500", "warningText": "#705500", "warningTint": "#F6F0DC",
                        "danger": "#772322", "dangerText": "#772322", "dangerTint": "#F7E9E8",
                        "infoTint": "#EEF3FE", "neutralTag": "#F3F4F6", "neutralTagHover": "#E4E7EC",
                        "warningTagHover": "#EFE5C4", "dangerTagHover": "#F0D9D7",
                        "tooltipBg": "#1C1D1F", "tooltipText": "#FFFFFF"},
                   extra="""
QFrame#brandbar { background: #FFFFFF; border-bottom: 1px solid #E4E7EC; }
QLabel#brandTitle { font-weight: 600; }
QPushButton, QToolButton#primaryAction { border-radius: 10px; font-weight: 500; padding: 4px 12px; }
QPushButton { background: #FFFFFF; border: 1px solid #D3D8DF; }
QPushButton:hover { background: #F3F4F6; }
QPushButton:pressed { background: #E4E7EC; }
QPushButton:default, QToolButton#primaryAction { background: #1C1D1F; color: #FFFFFF; border: 1px solid #1C1D1F; }
QPushButton:default:hover, QToolButton#primaryAction:hover { background: #3A3C40; }
QPushButton.stat, QPushButton.statWarn, QPushButton.statDanger { border-radius: 4px; font-weight: 500; padding: 3px 8px; }
QPushButton.stat { background: #F3F4F6; color: #505967; border: none; }
QPushButton.statWarn { border: none; }
QPushButton.statDanger { border: none; }
QToolButton { border-radius: 10px; color: #505967; font-weight: 500; }
QToolButton:hover { background: #F3F4F6; color: #1C1D1F; }
QTabWidget::pane { border-top: 1px solid #E4E7EC; }
QTabBar::tab { color: #6F7988; font-weight: 500; border-bottom: 2px solid transparent; border-radius: 0px; }
QTabBar::tab:hover { color: #1C1D1F; }
QTabBar::tab:selected { color: #1C1D1F; border-bottom: 2px solid #1C1D1F; }
QHeaderView::section { color: #6F7988; font-weight: 500; background: #FFFFFF; }
QHeaderView::section:hover { color: #1C1D1F; background: #F3F4F6; }
QTableView, QTreeView, QListView { border: 1px solid #E4E7EC; gridline-color: #EEF0F3; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #407FF2; }
QComboBox { background: #FFFFFF; }
QComboBox:hover { background: #FFFFFF; border-color: #B5BDC9; }
QCheckBox::indicator, QTreeView::indicator, QListView::indicator { border-radius: 4px; }
QFrame#taskpane { background: #F7F8FA; border-right: 1px solid #E4E7EC; }
QLabel.tpHeader, QLabel.tpHeaderMain { color: #6F7988; font-size: 13px; font-weight: 500; }
QPushButton.tpLink { border-radius: 6px; font-weight: 400; color: #1C1D1F; }
QPushButton.tpLink:hover { background: #ECEEF1; }
QLabel.tpText { border: 1px solid #E4E7EC; border-radius: 8px; }
QStatusBar { background: #FFFFFF; border-top: 1px solid #E4E7EC; color: #6F7988; }
QMenu { border-radius: 8px; border: 1px solid #E4E7EC; }
QMenu::item { border-radius: 6px; }
QMenu::item:selected { background: #F3F4F6; color: #1C1D1F; }
QToolTip { border-radius: 6px; }
"""),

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

    # тёмная тема Blueprint (.bp6-dark): фон Dark Gray1, панели Dark Gray2/3, текст Light Gray5, ссылки Blue5
    "graphite": dict(title="Тёмное (Blueprint)", dark=True, font=SEGOE, pal={
        "accent": BP["blue3"], "accentHover": BP["blue2"], "accentPress": BP["blue1"], "accentText": BP["blue5"],
        "canvas": BP["dg1"], "surface": BP["dg2"], "raised": BP["dg3"], "pane": BP["dg1"], "paneHover": BP["dg3"],
        "line": _mix(BP["dg2"], "#FFFFFF", 0.2), "line2": _mix(BP["dg2"], "#FFFFFF", 0.1),
        "text": BP["lg5"], "text2": BP["lg3"], "muted": BP["g4"], "subtle": BP["g3"], "icon": BP["g4"], "scroll": BP["dg5"],
        "sel": _mix(BP["dg2"], BP["blue3"], 0.4), "selText": BP["lg5"], "focus": BP["blue4"],
        "tooltipBg": BP["lg3"], "tooltipText": BP["dg1"]},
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

from .ui_control_style import FLUENT_LIGHT, SITE_LIGHT, site_font_family
THEMES["fluent_light"] = FLUENT_LIGHT
THEMES["courtmonitor_light"] = SITE_LIGHT

# «Windows XP» и «Стандартное» — отдельные оформления со своими правилами
OTHER_THEMES = {"xp": "Windows XP (проводник)", "standard": "Стандартное (системное)"}
LEGACY = {"seal": "brand"}      # оформление версии 0.14.0 заменено фирменным
ORDER = ["courtmonitor_light", "fluent_light", "burgundy", "navy", "orange", "graphite_red", "tech_blue", "brand", "modern", "space", "future", "matrix", "gold", "macos", "xp", "win98", "aero", "norton", "graphite", "contrast", "standard"]
DEFAULT = "burgundy"   # основное оформление с версии 0.65.0 («Бордо с графитом», палитра 4); до него - «navy»
_current = "brand"
_P = _palette(PALETTE)


def choices():
    """[(ключ, название)] в порядке показа в настройках."""
    return [(k, THEMES[k]["title"] if k in THEMES else OTHER_THEMES[k]) for k in ORDER]


def normalize(name):
    name = LEGACY.get(name, name)
    return name if name in THEMES or name in OTHER_THEMES else DEFAULT


def current():
    return _current


def is_branded(name=None):
    """Оформление на общей основе (полоса со сводкой, значки, боковая панель нового вида)."""
    return normalize(name or _current) in THEMES


def icon_set():
    """Семейство значков: собственное семейство CourtMonitor ('cm') во всех оформлениях (решение от 31.10.2026);
    оформление может явно указать 'blueprint' или 'phosphor'."""
    return THEMES[_current].get("icons", "cm") if _current in THEMES else "cm"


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
    "warn": ("Назначено заседание", "Дата заседания", "Заседание не назначено", "Обжалование", "Процессуальный срок"),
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
    soft = THEMES[_current].get("chainSoft")
    if soft and len(c) == 7:
        return _mix(c, _P["surface"], soft)
    return color_


def build_qss(name):
    """Готовая таблица стилей для варианта на общей основе (без картинок — они подставляются в apply)."""
    t = THEMES[name]
    p = _palette(t["pal"], t.get("dark", False))
    fs = t.get("fs", "14px")
    vals = dict(p, font=t.get("font", SEGOE), titleFont=t.get("titleFont", t.get("font", SEGOE)),
                fs=fs, fsSmall=t.get("fsSmall", "12px" if "fs" not in t else fs), fsTitle=t.get("fsTitle", "16px"),
                r1=t.get("r1", "4px"), r2=t.get("r2", "4px"))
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
    # переключатели 34x18: дорожка и ручка (вкл. — ручка справа на синем, выкл. — слева на сером)
    on, off = p["ok"], _mix(p["surface"], p["text"], 0.28)
    for key, track, knob, x in (("swon", on, "#FFFFFF", 25), ("swonh", _mix(on, "#FFFFFF", 0.12), "#FFFFFF", 25),
                                ("swoff", off, "#E9EEF5", 9), ("swoffh", _mix(off, "#FFFFFF", 0.1), "#FFFFFF", 9),
                                ("swdis", _mix(p["surface"], p["text"], 0.12), p["subtle"], 9),
                                ("swondis", _mix(p["surface"], on, 0.45), _mix(p["surface"], "#FFFFFF", 0.6), 25)):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 34 18"><rect x="0.5" y="0.5" width="33" height="17" '
               f'rx="8.5" fill="{track}"/><circle cx="{x}" cy="9" r="6.5" fill="{knob}"/></svg>')
        path = d / f"{name}_{key}.png"
        _save_wide(svg, path, 34, 18)
        out[key] = path.as_posix()
    if THEMES[name].get("stars"):
        out["stars"] = _starfield(d / "space_stars.png")
    return out


def _save_wide(svg, path, w, h):
    """Сохранить SVG в PNG заданного размера (с запасом по чёткости: вдвое крупнее, Qt масштабирует сам)."""
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied); img.fill(Qt.transparent)
    pa = QPainter(img); pa.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(pa, QRectF(0, 0, w, h)); pa.end()
    img.save(str(path))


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


_fonts_loaded = set()


def _load_fonts(files):
    """Подключить шрифты, поставляемые с программой (assets/fonts; в собранном .exe — из его временной папки)."""
    import sys
    from pathlib import Path
    from PySide6.QtGui import QFontDatabase
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets" / "fonts"
    for f in files:
        if f in _fonts_loaded:
            continue
        path = base / f
        if path.exists() and QFontDatabase.addApplicationFont(str(path)) >= 0:
            _fonts_loaded.add(f)


def _ensure_fusion_style(app):
    """Do not reinstall an identical base style and repolish every live widget.

    A Qt application stylesheet wraps the base style in QStyleSheetStyle; in
    that case objectName() is empty. Only accept the unambiguous single Fusion
    child, otherwise fall back to setStyle as before.
    """
    from PySide6.QtWidgets import QStyle
    style = app.style()

    def is_fusion(candidate):
        return (candidate.objectName().casefold() == "fusion"
                and candidate.metaObject().className() == "QFusionStyle")

    if is_fusion(style):
        return
    if style.metaObject().className() == "QStyleSheetStyle":
        bases = [child for child in style.children() if isinstance(child, QStyle)]
        if len(bases) == 1 and is_fusion(bases[0]):
            return
    app.setStyle("Fusion")


def _apply_font(app, font):
    if app.font() != font:
        app.setFont(font)


def apply(app, name="brand"):
    """Применить оформление: ключ из ORDER (см. choices())."""
    global _current, _P
    from PySide6.QtGui import QFont
    _current = normalize(name)
    name = _current
    if name in THEMES:
        t = THEMES[name]
        _P = _palette(t["pal"], t.get("dark", False))
        if t.get("fonts"):
            try:
                _load_fonts(t["fonts"])
            except Exception:  # noqa: без своего шрифта остаётся Segoe UI
                pass
        _ensure_fusion_style(app)
        fam = site_font_family() if name == "courtmonitor_light" else t.get("font", SEGOE).split(",")[0].strip().strip('"')
        f = QFont(fam); size = t.get("fs", "14px")
        if size.endswith("px"):
            f.setPixelSize(int(float(size[:-2])))
        else:
            f.setPointSizeF(float(size.rstrip("pt")))
        _apply_font(app, f)
        s = build_qss(name)
        try:
            im = _brand_images(name, _P)
            s = s.replace("@ARROW@", im["arrow"]).replace("@CHECK@", im["check"]).replace("@PART@", im["part"])
            s = s.replace("@STARS@", im.get("stars", ""))
            for k in ("SWONDIS", "SWOFFH", "SWONH", "SWOFF", "SWDIS", "SWON"):
                s = s.replace(f"@{k}@", im[k.lower()])
        except Exception:  # noqa: без картинок оформление всё равно применяется
            s = s.replace("image: url(@ARROW@);", "").replace("image: url(@CHECK@);", "").replace("image: url(@PART@);", "")
            s = s.replace("background-image: url(@STARS@);", "")
            import re as _re
            s = _re.sub(r"image: url\(@SW[A-Z]+@\);", "", s)
        app.setStyleSheet(s)
    elif name == "xp":
        _ensure_fusion_style(app)
        _apply_font(app, QFont(FONT, 8))
        try:
            im = _images()
            qss = XP_QSS.replace("@ARROW@", im["arrow"]).replace("@CHECK@", im["check"]).replace("@PART@", im["part"])
        except Exception:  # noqa — без значков тема всё равно применяется
            qss = XP_QSS.replace("image: url(@ARROW@);", "").replace("image: url(@CHECK@);", "background: #21A121;") \
                        .replace("image: url(@PART@);", "background: #73C473;")
        app.setStyleSheet(qss)
    else:
        app.setStyleSheet("")
        import sys
        if sys.platform == "darwin":
            # "Standard" should restore the native Cocoa style after a
            # branded theme forced Fusion. The plugin may not be installed
            # (or the platform may be a non-Cocoa fixture); do not force it.
            from PySide6.QtGui import QFontDatabase
            from PySide6.QtWidgets import QStyleFactory
            if (app.platformName() == "cocoa"
                    and app.style().objectName().casefold() != "macos"
                    and any(key.casefold() == "macos" for key in QStyleFactory.keys())):
                app.setStyle("macos")
            _apply_font(app, QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont))
        else:
            _apply_font(app, QFont("Segoe UI", 10))
