"""Light, scoped layout helpers for the commercial personal cabinet.

CourtMonitor website palette with existing compact control rhythm; never changes global theme.
Only layout/rendering. The existing licence authority supplies every state.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .ui_common import FlowLayout


def cabinet_font():
    # The scoped pane uses the same bundled fonts as the website theme even
    # when the user has selected an unrelated global theme.
    from . import theme
    from .ui_control_style import SITE_LIGHT, site_font_family
    try:
        theme._load_fonts(SITE_LIGHT["fonts"])
    except Exception:
        pass
    return site_font_family()


def apply_cabinet_style(root, name):
    """Style just this pane and its descendants, not QApplication or settings."""
    root.setObjectName(name)
    root.setProperty("cabinetStyle", "fluent-light")
    scope = "QWidget#" + name
    font = cabinet_font()
    root.setStyleSheet(f"""
        {scope} {{ background: #F7FAFB; color: #26313B; font-family: "{font}"; font-size: 10pt; }}
        {scope} QLabel, {scope} QCheckBox {{ color: #26313B; background: transparent; font-family: "{font}"; font-size: 10pt; }}
        {scope} QFrame[cabinetSection="true"] {{ background: #FFFFFF; border: 1px solid #CBD9DF; border-radius: 6px; }}
        {scope} QLabel[cabinetTitle="true"] {{ font-size: 12pt; font-weight: 600; }}
        {scope} QLabel[cabinetHint="true"] {{ color: #526371; font-size: 9pt; }}
        {scope} QLabel[cabinetStatus="true"] {{
            font-weight: 600; color: #910029; background: #F7FAFB; padding: 6px 8px; border-radius: 4px;
        }}
        {scope} QLabel[cabinetStatus="true"][cabinetAttention="true"] {{
            color: #7A4900; background: #FFF3D6;
        }}
        {scope} QLineEdit, {scope} QComboBox {{
            background: #FFFFFF; color: #26313B; border: 1px solid #778691; border-radius: 5px;
            padding: 4px 8px; min-height: 23px; selection-background-color: #910029;
            selection-color: #FFFFFF; font-family: "{font}"; font-size: 10pt;
        }}
        {scope} QLineEdit:focus, {scope} QComboBox:focus {{
            border: 2px solid #910029; padding: 3px 7px;
        }}
        {scope} QLineEdit:read-only, {scope} QComboBox:disabled {{
            background: #F7FAFB; color: #526371; border-color: #CBD9DF;
        }}
        {scope} QComboBox::drop-down {{ border: none; width: 22px; subcontrol-position: top right; }}
        {scope} QComboBox QAbstractItemView {{
            background: #FFFFFF; color: #26313B; selection-background-color: #910029;
            selection-color: #FFFFFF;
        }}
        {scope} QPushButton {{
            background: #FFFFFF; color: #26313B; border: 1px solid #778691; border-radius: 5px;
            padding: 5px 10px; min-height: 24px; font-family: "{font}"; font-size: 10pt; font-weight: 500;
        }}
        {scope} QPushButton:hover {{ background: #F7FAFB; border-color: #910029; }}
        {scope} QPushButton:pressed {{ background: #E2EDF2; }}
        {scope} QPushButton:checked {{ background: #F7FAFB; border-color: #910029; }}
        {scope} QPushButton:focus {{ border: 2px solid #910029; padding: 4px 9px; }}
        {scope} QPushButton[cabinetPrimary="true"] {{ background: #910029; color: #FFFFFF; border-color: #910029; }}
        {scope} QPushButton[cabinetPrimary="true"]:hover {{ background: #710020; }}
        {scope} QPushButton[cabinetPrimary="true"]:pressed {{ background: #710020; }}
        {scope} QPushButton[cabinetPrimary="true"]:focus {{ border-color: #FFFFFF; }}
        {scope} QPushButton:disabled {{
            color: #526371; background: #F7FAFB; border-color: #CBD9DF;
        }}
    """)


def label(text="", *, hint=False, parent=None):
    item = QLabel(text, parent)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    if hint:
        item.setProperty("cabinetHint", True)
    return item


def section(title, explanation=None):
    frame = QFrame()
    frame.setProperty("cabinetSection", True)
    frame.setAccessibleName(title)
    outer = QVBoxLayout(frame)
    outer.setContentsMargins(11, 8, 11, 8)
    outer.setSpacing(6)
    heading = label(title)
    heading.setProperty("cabinetTitle", True)
    outer.addWidget(heading)
    if explanation:
        outer.addWidget(label(explanation, hint=True))
    return frame, outer


def compact_input(field, width=380):
    field.setMinimumWidth(140)
    field.setMaximumWidth(width)
    field.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
    return field


def add_field(form, title, field):
    caption = label(title)
    caption.setBuddy(field)
    form.addRow(caption, field)


def actions(layout, *buttons):
    row = QWidget()
    flow = FlowLayout(row, spacing=7)
    for button in buttons:
        button.setAutoDefault(False)
        flow.addWidget(button)
    layout.addWidget(row)
    return row


class CabinetGrid(QWidget):
    """Reflow the same real section widgets without recreating their controls."""
    def __init__(self, sections, wide_positions, threshold=720):
        super().__init__()
        self._sections = tuple(sections)
        self._wide_positions = tuple(wide_positions)
        self._threshold = threshold
        self._wide = None
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(7)
        self._arrange(False)

    def _arrange(self, wide):
        if self._wide == wide:
            return
        self._wide = wide
        while self._grid.count():
            self._grid.takeAt(0)
        positions = self._wide_positions if wide else tuple(
            (row, 0, 1, 1) for row in range(len(self._sections)))
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1 if wide else 0)
        for widget, position in zip(self._sections, positions):
            self._grid.addWidget(widget, *position)
        self._grid.invalidate()
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(event.size().width() >= self._threshold)


class ActionResult(QLabel):
    """Feedback only occupies space after an actual user action."""
    def __init__(self):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setWordWrap(True)
        self.setAccessibleName("Результат действия")
        self.setProperty("boundedInfo", True)
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class CabinetOverview(QWidget):
    """Visible modular facts plus compatible text for existing callers."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card, body = section("Подписка и доступ")
        self.state = label()
        self.state.setProperty("cabinetStatus", True)
        body.addWidget(self.state)
        facts = QFormLayout()
        facts.setContentsMargins(0, 0, 0, 0)
        facts.setHorizontalSpacing(14)
        facts.setVerticalSpacing(5)
        facts.setRowWrapPolicy(QFormLayout.WrapLongRows)
        facts.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.facts = {}
        for key, title in (
            ("email", "Почта профиля"),
            ("paid", "Подписка до"),
            ("lease", "Офлайн до"),
            ("term", "Тариф"),
            ("price", "Цена продления"),
            ("trial", "Пробный период"),
        ):
            value = label()
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            value.setMinimumWidth(0)
            value.setAccessibleName(title)
            facts.addRow(label(title, hint=True), value)
            self.facts[key] = value
        body.addLayout(facts)
        body.addWidget(label("Сроки по подписанному разрешению. Обновляются проверкой лицензии.", hint=True))
        outer.addWidget(card)

    def set_snapshot(self, snapshot):
        self._text = snapshot.text()
        self.setAccessibleDescription(self._text)
        self.state.setText(snapshot.state)
        self.state.setProperty("cabinetAttention", snapshot.blocked)
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)
        self.state.update()
        for key, value in {
            "email": snapshot.email or "Не указана",
            "paid": snapshot.paid or "Нет подтверждённых данных",
            "lease": snapshot.lease or "Нет подтверждённых данных",
            "term": "30 дней / безлимит дел",
            "price": "В веб-кабинете",
            "trial": "Уточнить в веб-кабинете",
        }.items():
            self.facts[key].setText(value)

    def text(self):
        return self._text
