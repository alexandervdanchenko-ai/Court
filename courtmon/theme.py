"""Оформление в стиле проводника Windows XP (тема «Luna», синяя): бежевый фон окон, шрифт Tahoma,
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
    """name: 'xp' — Windows XP; 'standard' — стандартное оформление системы."""
    from PySide6.QtGui import QFont
    if name == "xp":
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
