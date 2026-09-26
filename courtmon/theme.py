"""Оформление программы.

«seal» — фирменное оформление «Сургуч и чернила» (по умолчанию): бумажный фон, тёмно-синие «чернила»,
красный «сургуч» как акцент, латунь для важного (ближайшие заседания); тёмная боковая панель действий,
фирменная полоса с эмблемой и сводкой по делам.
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


# ================================================================ «Сургуч и чернила»
PALETTE = {
    # чернила — основной (тексты, линии, боковая панель)
    "ink900": "#161E33", "ink800": "#1F2A44", "ink700": "#2E3B5E", "ink500": "#56648A", "ink300": "#A9B1C7",
    "ink100": "#E4E7F0", "ink50": "#F1F3F8",
    # сургуч — акцент (выбор, главное действие, сбои)
    "wax700": "#7E1F1B", "wax600": "#9E2B25", "wax500": "#B8372F", "wax100": "#F6E4E1",
    # латунь — важное (ближайшие заседания, заголовки панели)
    "brass600": "#9A7A2E", "brass500": "#B08D3C", "brass300": "#D9BE78", "brass100": "#F5EBCF",
    # бумага и нейтральные
    "paper": "#F6F3EC", "paper2": "#EFEBE1", "surface": "#FFFFFF", "line": "#DCD5C6", "line2": "#E9E4D8",
    "text": "#1B1D23", "muted": "#6B6557",
    # состояния
    "ok": "#2F7D4F", "okbg": "#E1F0E6", "warn": "#B7791F", "warnbg": "#FCEFD6", "err": "#9E2B25", "errbg": "#F6E4E1",
}

SEAL_QSS = """
* { font-family: "Segoe UI", "Segoe UI Variable Text", "Arial", sans-serif; font-size: 9pt; }
QMainWindow, QDialog, QWidget#page { background: @paper@; }
QWidget { color: @text@; }
QLabel:disabled { color: @ink300@; }

/* ---------- фирменная полоса ---------- */
QFrame#brandbar {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @ink900@, stop:0.6 @ink800@, stop:1 @ink700@);
    border: none; border-bottom: 2px solid @brass500@;
}
QFrame#brandbar QLabel { color: #FFFFFF; background: transparent; }
QLabel#brandTitle { font-family: "Georgia", "Cambria", "Times New Roman", serif; font-size: 15pt; font-weight: bold; color: #FFFFFF; }
QLabel#brandSub { color: @brass300@; font-size: 8pt; }
QPushButton.chip {
    background: rgba(255, 255, 255, 0.07); color: #E9ECF4; border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 13px; padding: 4px 12px; min-height: 16px; font-weight: 600;
}
QPushButton.chip:hover { background: rgba(255, 255, 255, 0.14); border-color: @brass300@; }
QPushButton.chipBrass { background: @brass500@; color: @ink900@; border: 1px solid @brass300@; border-radius: 13px;
    padding: 4px 12px; min-height: 16px; font-weight: 700; }
QPushButton.chipBrass:hover { background: @brass300@; }
QPushButton.chipWax { background: @wax600@; color: #FFFFFF; border: 1px solid @wax500@; border-radius: 13px;
    padding: 4px 12px; min-height: 16px; font-weight: 700; }
QPushButton.chipWax:hover { background: @wax500@; }

/* ---------- вкладки ---------- */
QTabWidget::pane { border: none; border-top: 1px solid @line@; background: @paper@; top: -1px; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: @muted@; border: none; border-bottom: 3px solid transparent;
    padding: 8px 16px 7px 12px; margin-right: 2px; font-weight: 600;
}
QTabBar::tab:hover { color: @ink800@; border-bottom: 3px solid @line@; }
QTabBar::tab:selected { color: @ink800@; border-bottom: 3px solid @wax600@; }

/* ---------- кнопки ---------- */
QPushButton {
    background: @surface@; color: @ink800@; border: 1px solid @line@; border-radius: 6px;
    padding: 5px 14px; min-height: 18px;
}
QPushButton:hover { border-color: @ink500@; background: @ink50@; }
QPushButton:pressed { background: @ink100@; }
QPushButton:default { background: @wax600@; color: #FFFFFF; border: 1px solid @wax700@; font-weight: 600; }
QPushButton:default:hover { background: @wax500@; }
QPushButton:disabled { color: @ink300@; background: @paper2@; border-color: @line2@; }
QPushButton:checked { background: @ink800@; color: #FFFFFF; border-color: @ink800@; }
QDialogButtonBox QPushButton { min-width: 80px; }

/* ---------- панели инструментов, строка состояния ---------- */
QToolBar { background: @surface@; border: none; border-bottom: 1px solid @line@; spacing: 2px; padding: 4px 6px; }
QToolBar::separator { background: @line@; width: 1px; margin: 4px 6px; }
QToolButton { background: transparent; color: @ink800@; border: 1px solid transparent; border-radius: 6px; padding: 4px 8px; }
QToolButton:hover { background: @ink50@; border: 1px solid @ink100@; }
QToolButton:pressed { background: @ink100@; }
QToolButton:checked { background: @wax100@; border: 1px solid @wax600@; }
QStatusBar { background: @ink800@; color: #E4E7F0; border: none; }
QStatusBar QLabel { color: #E4E7F0; }
QStatusBar::item { border: none; }

/* ---------- поля ввода ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QDateTimeEdit, QDateEdit, QTimeEdit, QSpinBox {
    background: @surface@; border: 1px solid @line@; border-radius: 6px; padding: 4px 6px;
    selection-background-color: @ink700@; selection-color: #FFFFFF;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QDateTimeEdit:hover, QSpinBox:hover { border-color: @ink300@; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QDateTimeEdit:focus, QSpinBox:focus { border: 1px solid @wax600@; }
QLineEdit:disabled, QDateTimeEdit:disabled { background: @paper2@; color: @ink300@; }
QTextBrowser { background: @surface@; border: 1px solid @line@; border-radius: 6px; }
QComboBox {
    background: @surface@; border: 1px solid @line@; border-radius: 6px; padding: 3px 8px; min-height: 20px;
}
QComboBox:hover { border-color: @ink300@; }
QComboBox:focus { border-color: @wax600@; }
QComboBox::drop-down { width: 22px; border: none; }
QComboBox::down-arrow { image: url(@ARROW@); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: @surface@; border: 1px solid @line@; outline: none;
    selection-background-color: @ink800@; selection-color: #FFFFFF; padding: 2px;
}

/* ---------- списки, таблицы, деревья ---------- */
QTableView, QTreeView, QListView {
    background: @surface@; alternate-background-color: #FAF8F3; border: 1px solid @line@; border-radius: 4px;
    gridline-color: @line2@; selection-background-color: @ink700@; selection-color: #FFFFFF; outline: none;
}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover { background: @ink50@; }
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected { background: @ink700@; color: #FFFFFF; }
QTableView QTableCornerButton::section { background: @paper2@; border: none; }
QHeaderView { background: @paper2@; }
QHeaderView::section {
    background: @paper2@; color: @ink700@; font-weight: 600;
    border: none; border-right: 1px solid @line@; border-bottom: 1px solid @line@;
    padding: 5px 5px;
}
QHeaderView::section:hover { background: @ink100@; }
QHeaderView::section:checked { background: @paper2@; }

/* ---------- полосы прокрутки ---------- */
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: @ink300@; border-radius: 3px; min-height: 28px; min-width: 28px; }
QScrollBar::handle:hover { background: @ink500@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }

/* ---------- группы, флажки, шкала выполнения ---------- */
QGroupBox {
    background: @surface@; border: 1px solid @line@; border-radius: 8px;
    margin-top: 16px; padding: 12px 8px 8px 8px;
}
QGroupBox::title {
    subcontrol-origin: margin; left: 12px; padding: 0 6px; color: @wax600@; font-weight: 700;
}
QCheckBox, QRadioButton { spacing: 7px; }
QCheckBox::indicator, QTreeView::indicator, QListView::indicator {
    width: 14px; height: 14px; border: 2px solid @ink500@; border-radius: 4px; background: @surface@;
}
QCheckBox::indicator:hover, QTreeView::indicator:hover { border-color: @wax600@; }
QCheckBox::indicator:checked, QTreeView::indicator:checked, QListView::indicator:checked {
    background: @ink800@; border-color: @ink800@; image: url(@CHECK@);
}
QTreeView::indicator:indeterminate { background: @ink500@; border-color: @ink500@; image: url(@PART@); }
QCheckBox::indicator:disabled { background: @paper2@; border-color: @line@; }
QRadioButton::indicator { width: 14px; height: 14px; border: 2px solid @ink500@; border-radius: 8px; background: @surface@; }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
    stop:0 @wax600@, stop:0.45 @wax600@, stop:0.55 @surface@, stop:1 @surface@); border-color: @wax600@; }
QScrollArea, QScrollArea > QWidget > QWidget { background: @paper@; }
QProgressBar { border: none; border-radius: 4px; background: @ink100@; text-align: center; height: 8px; color: @ink800@; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @wax700@, stop:1 @wax500@); border-radius: 4px; }
QSplitter::handle { background: @line@; }
QToolTip { background: @ink800@; color: #FFFFFF; border: 1px solid @brass500@; padding: 5px 7px; border-radius: 4px; }
QMenu { background: @surface@; border: 1px solid @line@; padding: 4px; }
QMenu::item { padding: 5px 22px 5px 24px; border-radius: 4px; }
QMenu::item:selected { background: @ink800@; color: #FFFFFF; }
QMenu::separator { height: 1px; background: @line@; margin: 4px 8px; }
QMenu::section { color: @wax600@; font-weight: 700; padding: 4px 10px; }
QMessageBox QLabel { color: @text@; }

/* ---------- боковая панель действий ---------- */
QFrame#taskpane {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 @ink800@, stop:1 @ink900@);
    border: none; border-right: 1px solid @ink900@;
}
QFrame#taskpane QScrollArea, QFrame#taskpane QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QFrame#taskpane QScrollBar::handle:vertical { background: @ink500@; }
QLabel.tpHeader, QLabel.tpHeaderMain {
    background: transparent; color: @brass300@; font-size: 7.5pt; font-weight: 700; padding: 2px 8px 5px 8px;
    border-bottom: 1px solid rgba(217, 190, 120, 0.28);
}
QFrame.tpBody, QFrame.tpBodyMain { background: transparent; border: none; }
QPushButton.tpLink {
    background: transparent; border: none; border-left: 3px solid transparent; border-radius: 0px;
    color: #E4E7F0; text-align: left; padding: 5px 6px 5px 7px; min-height: 16px;
}
QPushButton.tpLink:hover { background: rgba(255, 255, 255, 0.07); color: #FFFFFF; border-left: 3px solid @wax500@; }
QPushButton.tpLink:pressed { background: rgba(255, 255, 255, 0.12); }
QLabel.tpText {
    background: @paper@; color: @text@; border-radius: 6px; padding: 8px 9px; border-left: 3px solid @brass500@;
}
"""

# цвета, которые окна программы используют в своих таблицах (у каждого оформления — свои)
TOKENS = {
    "xp": {"soon": "#FFE38A", "archived": "#888888", "error_text": "#B00000"},
    "seal": {"soon": PALETTE["brass100"], "archived": "#9A9588", "error_text": PALETTE["wax600"]},
    "standard": {"soon": "#FFE38A", "archived": "#888888", "error_text": "#B00000"},
}
_current = "seal"


def current():
    return _current


def token(key):
    return TOKENS.get(_current, TOKENS["xp"]).get(key, "")


def has_taskpane(name=None):
    return (name or _current) in ("xp", "seal")


def _seal_qss():
    s = SEAL_QSS
    for k in sorted(PALETTE, key=len, reverse=True):
        s = s.replace(f"@{k}@", PALETTE[k])
    return s


def _seal_images():
    from .icons import save_png
    from .paths import app_dir
    d = app_dir() / "theme"
    d.mkdir(exist_ok=True)
    svgs = {
        "seal_arrow": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.5 4.5L6 8l3.5-3.5" fill="none" '
                      f'stroke="{PALETTE["ink700"]}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "seal_check": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M2.6 6.2l2.3 2.3 4.5-5" fill="none" '
                      'stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        "seal_part": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path d="M3 6h6" stroke="#FFFFFF" '
                     'stroke-width="1.8" stroke-linecap="round"/></svg>',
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


def apply(app, name="xp"):
    """name: 'seal' — фирменное «Сургуч и чернила»; 'xp' — Windows XP; 'standard' — стандартное оформление системы."""
    global _current
    from PySide6.QtGui import QFont
    _current = name if name in TOKENS else "seal"
    name = _current
    if name == "seal":
        app.setStyle("Fusion")
        app.setFont(QFont("Segoe UI", 9))
        qss = _seal_qss()
        try:
            im = _seal_images()
            qss = qss.replace("@ARROW@", im["seal_arrow"]).replace("@CHECK@", im["seal_check"]).replace("@PART@", im["seal_part"])
        except Exception:  # noqa — без значков оформление всё равно применяется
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
