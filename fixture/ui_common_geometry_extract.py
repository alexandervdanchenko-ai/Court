from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QBoxLayout, QComboBox, QHBoxLayout, QLabel, QLayout, QLineEdit, QSizePolicy,
    QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator, QWidget, QScrollArea, QFrame, QFormLayout, QStatusBar,
)

class FlowLayout(QLayout):
    """Строка элементов, переносящаяся на следующую строку, если не помещается по ширине окна
    (как слова в абзаце). Минимальная ширина — ширина самого широкого элемента."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            if it.widget() and it.widget().isHidden():
                continue
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do(self, rect, test):
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        visible = [it for it in self._items if not (it.widget() and it.widget().isHidden())]
        for it in visible:
            hint = it.sizeHint().expandedTo(it.minimumSize())
            w = max(0, min(hint.width(), r.width()))
            if x + w > r.right() + 1 and line_h > 0:
                x, y, line_h = r.x(), y + line_h + self._sp, 0
            h = max(it.minimumSize().height(), it.heightForWidth(w)) if it.hasHeightForWidth() else hint.height()
            if not test:
                it.setGeometry(QRect(QPoint(x, y), QSize(w, h)))
            x += w + self._sp
            line_h = max(line_h, h)
        return y + line_h - rect.y() + m.bottom()


_SMALL = (QAbstractButton, QLabel, QComboBox, QLineEdit, QAbstractSpinBox)


def compact_input(field, chars=None):
    """Keep short semantic fields short, using the current font rather than a global pixel floor."""
    if chars is None:
        chars = field.property("compactChars")
        if chars is None and 0 < field.maxLength() <= 16:
            chars = field.maxLength()
    if not isinstance(chars, int) or not 1 <= chars <= 32:
        return
    # Respect explicit fixed widths and QLineEdit margins/action decorations.
    if field.minimumWidth() == field.maximumWidth():
        return
    fm = field.fontMetrics()
    margins = field.textMargins()
    width = max(field.minimumWidth(), field.minimumSizeHint().width(),
                fm.horizontalAdvance("М" * chars) + margins.left() + margins.right() + 28)
    field.setMaximumWidth(min(field.maximumWidth(), width))
    field.setSizePolicy(QSizePolicy.Maximum, field.sizePolicy().verticalPolicy())



def wrap_rows(root, min_width=460, *, preserve=()):
    """Строки кнопок и фильтров (QHBoxLayout), которые не помещаются в узкое окно, заменяются переносящимися
    строками (FlowLayout). Благодаря этому окно программы можно уменьшить до ширины экрана ноутбука
    и развернуть на весь экран при любом разрешении и масштабе. Подпись «Показать:» остаётся рядом со своим списком."""
    prepare_window_content(root)
    for lay in root.findChildren(QHBoxLayout):
        if lay in preserve:
            continue
        try:
            if lay.minimumSize().width() < min_width:
                continue
        except RuntimeError:
            continue
        try:
            parent = lay.parent()
        except RuntimeError:
            continue
        widgets, ok = [], True
        for i in range(lay.count()):
            it = lay.itemAt(i)
            if it.spacerItem() is not None:
                continue
            wd = it.widget()
            if wd is None or not isinstance(wd, _SMALL):
                ok = False
                break
            widgets.append(wd)
        if not ok or not widgets or not isinstance(parent, (QBoxLayout, QWidget)):
            continue
        if isinstance(lay.parentWidget(), QStatusBar):
            continue          # строку состояния раскладывает сама QStatusBar — перестройка ломает её
        if isinstance(parent, QWidget) and parent.layout() is not lay:
            continue
        while lay.count():
            lay.takeAt(0)
        # подписи вида «Показать:» объединяются со следующим элементом
        units, i = [], 0
        while i < len(widgets):
            wd = widgets[i]
            if isinstance(wd, QLabel) and wd.text().rstrip().endswith(":") and i + 1 < len(widgets):
                pair = QWidget(); hl = QHBoxLayout(pair); hl.setContentsMargins(0, 0, 0, 0); hl.setSpacing(4)
                hl.addWidget(wd); hl.addWidget(widgets[i + 1])
                units.append(pair); i += 2
            else:
                units.append(wd); i += 1
        m = lay.contentsMargins()
        flow = FlowLayout(spacing=max(4, lay.spacing()))
        flow.setContentsMargins(m)
        for u in units:
            flow.addWidget(u)
        if isinstance(parent, QBoxLayout):
            idx = parent.indexOf(lay)
            parent.removeItem(lay)
            box = QWidget(); box.setLayout(flow)
            box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            parent.insertWidget(idx, box)
            try:
                lay.deleteLater()
            except RuntimeError:        # раскладка уже удалена вместе с объектом Python
                pass
        else:
            holder = QWidget(); holder.setLayout(lay)  # отсоединяем пустую раскладку от окна
            parent.setLayout(flow)
            holder.deleteLater()   # не накапливать скрытые окна при повторных открытиях
    # минимальные размеры пересчитываются сразу, иначе окно при первом показе получит прежнюю (большую) ширину
    widgets = [root] + root.findChildren(QWidget)
    for wd in reversed(widgets):         # сначала вложенные, затем охватывающие
        wd.updateGeometry()
        if wd.layout() is not None:
            wd.layout().invalidate()
            wd.layout().activate()

class _InfoScroll(QScrollArea):
    """Long informational content contributes a bounded size hint, not an entire document."""
    def sizeHint(self):
        return QSize(300, 112)

    def minimumSizeHint(self):
        return QSize(72, 48)


def prepare_window_content(w):
    for form in w.findChildren(QFormLayout):
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    for le in w.findChildren(QLineEdit):
        compact_input(le)
    for lbl in w.findChildren(QLabel):
        if lbl.property("nowrap") or (lbl.pixmap() is not None and not lbl.pixmap().isNull()):
            continue
        lbl.setWordWrap(True)
        value = lbl.text()
        force = bool(lbl.property("boundedInfo"))
        if (lbl.isHidden() or lbl.buddy() is not None or lbl.property("_courtInfoBounded")
                or (not force and len(value) <= 200 and not any(len(word) > 80 for word in value.split()))):
            continue
        parent = lbl.parentWidget()
        if parent is None or isinstance(parent, (QStatusBar, _InfoScroll)) or parent.layout() is None:
            continue
        # The QLabel is preserved (signals, rich/plain format, links, later updates).
        # Only the informational region scrolls; the form and action buttons remain outside.
        scroll = _InfoScroll(parent)
        item = parent.layout().replaceWidget(lbl, scroll)
        if item is None:
            scroll.deleteLater()
            continue
        del item
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(48)
        scroll.setMaximumHeight(150)
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lbl.setTextInteractionFlags(lbl.textInteractionFlags() | Qt.TextSelectableByMouse)
        lbl.setProperty("_courtInfoBounded", True)
        scroll.setWidget(lbl)

def fit_to_screen(w, width=1100, height=720, frac_w=0.92, frac_h=0.88):
    """Окно не больше видимой области экрана; все надписи переносятся по словам."""
    prepare_window_content(w)
    for child in reversed([w] + w.findChildren(QWidget)):
        child.updateGeometry()
        if child.layout() is not None:
            child.layout().invalidate()
            child.layout().activate()
    hint = w.sizeHint()
    width = max(1, hint.width()) if width is None else width
    height = max(1, hint.height()) if height is None else height
    parent = w.parentWidget()
    screen = (parent.window().screen() if parent is not None else w.screen()) or QGuiApplication.primaryScreen()
    if screen is None:
        w.resize(width, height)
        return
    g = screen.availableGeometry()
    # availableGeometry excludes taskbars. Reserve logical pixels for native window decorations;
    # after showing, Qt may report frame margins, but before showing they are platform-dependent.
    ww = max(1, min(width, int(g.width() * frac_w), max(1, g.width() - 24)))
    layout = w.layout()
    if layout is not None and layout.hasHeightForWidth():
        height = max(height, layout.heightForWidth(ww))
    hh = max(1, min(height, int(g.height() * frac_h), max(1, g.height() - 56)))
    # максимальный размер не ограничивается: окно можно развернуть на весь экран и перенести на другой монитор
    w.resize(ww, hh)
    w.move(g.x() + max(0, (g.width() - w.width()) // 2), g.y() + max(0, (g.height() - w.height()) // 2))
