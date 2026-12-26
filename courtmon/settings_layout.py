"""Compact, responsive settings layout. No values or application signals are changed."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
    QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget,
)

# Explicitly listed short fields. Paths, URLs and legal text retain their space.
SHORT_FIELDS = (
    "token", "check_times", "summary_time", "esia_login", "esia_password", "esia_totp",
    "sync_name", "sync_pass", "mobile_token", "tg_sync_chat", "web_pw", "cf_token",
    "web_pages_token", "feed_token", "cal_user", "cal_pass", "cal_name", "ai_key",
    "ai_model", "ai_context", "rep_name", "rep_phone", "rep_email",
    "cons_login", "cons_password", "gh_token",
)


def help_label(summary, details):
    """Short visible guidance; full context remains in tooltip/accessibility."""
    label = QLabel(summary)
    label.setWordWrap(True)
    label.setToolTip(details)
    label.setAccessibleDescription(details)
    label.setObjectName("dialogDescription")
    return label


class CompactChoiceDelegate(QStyledItemDelegate):
    """Qt menu-mode combos may ignore stylesheet item height; enforce a logical hit row."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(32, size.height()))


def compact_fields(owner, excluded=()):
    """Keep normal labels and long-value exceptions; never inspect a field value."""
    for name in SHORT_FIELDS:
        field = getattr(owner, name, None)
        if isinstance(field, QLineEdit):
            field.setMaximumWidth(min(field.maximumWidth(), 380))
    def is_excluded(widget):
        return widget is not None and any(container is widget or container.isAncestorOf(widget) for container in excluded)

    for combo in owner.findChildren(QComboBox):
        if is_excluded(combo):
            continue
        combo.setMaximumWidth(min(combo.maximumWidth(), 420))
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        # Keep custom delegates intact. Qt's native default combo delegates
        # can otherwise ignore QSS min-height for dropdown rows.
        delegate = combo.itemDelegate()
        if delegate.metaObject().className() in ("QStyledItemDelegate", "QComboBoxDelegate", "QComboMenuDelegate"):
            combo.setItemDelegate(CompactChoiceDelegate(combo))
        for i in range(combo.count()):
            if not combo.itemData(i, Qt.ToolTipRole):
                combo.setItemData(i, combo.itemText(i), Qt.ToolTipRole)
        # Match the popup to its current screen rather than to a short trigger.
        # The source text remains available as a tooltip and keyboard selection.
        screen = combo.screen()
        available = screen.availableGeometry().width() if screen else 900
        text_width = max((combo.fontMetrics().horizontalAdvance(combo.itemText(i))
                          for i in range(combo.count())), default=0)
        combo.view().setMinimumWidth(min(max(240, text_width + 54), max(180, available - 32)))
    for form in owner.findChildren(QFormLayout):
        if is_excluded(form.parentWidget()):
            continue
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)


def fold_advanced(form, fields, label="Дополнительные параметры подключения"):
    """Fold existing optional rows without reconstructing the widgets or their signals."""
    positions = [form.getWidgetPosition(field)[0] for field in fields]
    if not fields or any(row < 0 for row in positions) or not hasattr(form, "setRowVisible"):
        return None
    toggle = QToolButton()
    toggle.setObjectName("settingsAdvanced")
    toggle.setText(label)
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    toggle.setArrowType(Qt.RightArrow)
    toggle.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)

    def update(expanded):
        toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        for field in fields:
            form.setRowVisible(field, expanded)

    form.insertRow(min(positions), toggle)
    toggle.toggled.connect(update)
    update(False)
    return toggle


class ResponsiveGroups(QWidget):
    """Reflow existing groups into one/two columns without recreating any control."""

    def __init__(self, groups, parent=None):
        super().__init__(parent)
        self.groups = tuple(groups)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self._arrangement = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.reflow(0)

    def reflow(self, width):
        # Wide groups keep a full row; do not force a legacy form into half width.
        half = (width - 12) // 2
        allowed = width >= 850
        compact = [allowed and group.minimumSizeHint().width() <= half for group in self.groups]
        arrangement = (allowed, tuple(compact))
        if arrangement == self._arrangement:
            return
        self._arrangement = arrangement
        for group in self.groups:
            self.grid.removeWidget(group)
        row = col = 0
        for i, group in enumerate(self.groups):
            if not compact[i]:
                if col:
                    row += 1
                    col = 0
                self.grid.addWidget(group, row, 0, 1, 2, Qt.AlignTop)
                row += 1
            else:
                self.grid.addWidget(group, row, col, 1, 1, Qt.AlignTop)
                col += 1
                if col == 2:
                    row += 1
                    col = 0
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self.updateGeometry()

    def minimumSizeHint(self):
        # Avoid locking the scroll area at the previous two-column minimum.
        width = max((group.minimumSizeHint().width() for group in self.groups if not group.isHidden()), default=0)
        return QSize(width, self.grid.minimumSize().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow(event.size().width())


def compact_page_groups(layout):
    """Group consecutive existing QGroupBox widgets; preserve their order and other content."""
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(8)
    i = 0
    while i < layout.count():
        end = i
        groups = []
        while end < layout.count():
            widget = layout.itemAt(end).widget()
            if not isinstance(widget, QGroupBox):
                break
            groups.append(widget)
            end += 1
        if len(groups) > 1:
            for group in groups:
                layout.removeWidget(group)
            host = ResponsiveGroups(groups)
            layout.insertWidget(i, host)
            i += 1
        else:
            i += 1


def compact_settings_page(root):
    """Preserve existing controls, allowing explanatory text and rows to reflow."""
    from .ui_common import FlowLayout, wrap_rows
    for label in root.findChildren(QLabel):
        pixmap = label.pixmap()
        if label.wordWrap() and (pixmap is None or pixmap.isNull()):
            policy = label.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Ignored)
            label.setSizePolicy(policy)
            label.setMinimumWidth(0)
            label.updateGeometry()
    for combo in root.findChildren(QComboBox):
        # The full option remains in the popup and in its tooltip.
        policy = combo.sizePolicy()
        # Ignored policy can allocate a grid cell below the actual minimum
        # and then the widget expands beyond its parent (notification table).
        policy.setHorizontalPolicy(QSizePolicy.Preferred)
        combo.setSizePolicy(policy)
        combo.setMinimumWidth(max(combo.minimumWidth(), 96))
    # wrap_rows supports box-layout parents but not form rows. Move only the
    # existing simple field widgets, leaving labels, signals and values intact.
    for form in root.findChildren(QFormLayout):
        for i in range(form.rowCount()):
            item = form.itemAt(i, QFormLayout.FieldRole) or form.itemAt(i, QFormLayout.SpanningRole)
            row = item.layout() if item is not None else None
            if not isinstance(row, QHBoxLayout) or row.minimumSize().width() < 300:
                continue
            widgets = [row.itemAt(j).widget() for j in range(row.count())
                       if row.itemAt(j).spacerItem() is None]
            if not widgets or any(widget is None for widget in widgets):
                continue
            visible = form.isRowVisible(i)
            taken = form.takeRow(i)
            caption = taken.labelItem.widget() if taken.labelItem is not None else None
            while row.count():
                row.takeAt(0)
            holder = QWidget()
            flow = FlowLayout(holder, spacing=6)
            for widget in widgets:
                flow.addWidget(widget)
            if caption is None:
                form.insertRow(i, holder)
            else:
                form.insertRow(i, caption, holder)
            form.setRowVisible(holder, visible)
            row.deleteLater()
    for checkbox in root.findChildren(QCheckBox):
        text = checkbox.text()
        if checkbox.minimumSizeHint().width() <= 260 or "\n" in text:
            continue
        line, lines = "", []
        for word in text.split():
            candidate = (line + " " + word).strip()
            if line and checkbox.fontMetrics().horizontalAdvance(candidate) > 250:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        checkbox.setText("\n".join(lines))
        checkbox.setAccessibleName(text)
        checkbox.setMinimumHeight(max(checkbox.minimumHeight(), checkbox.minimumSizeHint().height()))
    wrap_rows(root, min_width=300)
