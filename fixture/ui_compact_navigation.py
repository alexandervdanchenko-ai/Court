"""Compact navigation for the optional Fluent light desktop theme.

Keep the original QTabWidget as the page owner and index authority. The menu
is transient; changing sections never resizes or re-creates a page.
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QTabWidget, QToolButton, QVBoxLayout, QWidget


class CompactTabs(QTabWidget):
    structure_changed = Signal()

    def tabInserted(self, index):
        super().tabInserted(index)
        self.tabBar().hide()
        self.structure_changed.emit()

    def tabRemoved(self, index):
        super().tabRemoved(index)
        self.tabBar().hide()
        self.structure_changed.emit()

    def setTabText(self, index, text):
        super().setTabText(index, text)
        self.structure_changed.emit()


def _section(name):
    if name in ("Дела", "Журнал изменений", "Сроки", "Календарь"):
        return "Работа"
    if name in ("ГАС «Правосудие»", "Мосгорсуд", "Суды"):
        return "Суды"
    if name == "Настройки":
        return "Программа"
    return "Другие"


class CompactNavigation(QWidget):
    """A labeled, keyboard-accessible flyout instead of a persistent sidebar."""

    def __init__(self, tabs, cabinet=None, parent=None):
        super().__init__(parent)
        self.tabs = tabs
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QWidget(self)
        header.setObjectName("compactNavigationHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(10)
        self.button = QToolButton(header)
        self.button.setText("Разделы")
        self.button.setAccessibleName("Открыть меню разделов")
        self.button.setToolTip("Выбрать раздел программы")
        self.button.setFocusPolicy(Qt.StrongFocus)
        self.button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        from . import icons
        self.button.setIcon(icons.icon("pane_show"))
        self.menu = QMenu(self.button)
        self.menu.setAccessibleName("Разделы CourtMonitor")
        self.menu.aboutToShow.connect(self.populate)
        self.button.setMenu(self.menu)
        self.button.setPopupMode(QToolButton.InstantPopup)
        row.addWidget(self.button)
        self.title = QLabel(header)
        self.title.setObjectName("compactNavigationTitle")
        self.title.setAccessibleName("Текущий раздел")
        row.addWidget(self.title)
        row.addStretch(1)
        if cabinet is not None:
            row.addWidget(cabinet)
        outer.addWidget(header)
        outer.addWidget(tabs, 1)
        tabs.tabBar().hide()
        tabs.currentChanged.connect(self.sync_title)
        tabs.structure_changed.connect(self.sync_title)
        self.sync_title()

    def sync_title(self, *_):
        index = self.tabs.currentIndex()
        self.title.setText(self.tabs.tabText(index) if index >= 0 else "")
        self.tabs.tabBar().hide()

    def _select(self, page):
        try:
            index = self.tabs.indexOf(page)
        except RuntimeError:  # page closed after opening the flyout
            return
        if index >= 0 and self.tabs.isTabEnabled(index) and self.tabs.isTabVisible(index):
            self.tabs.setCurrentWidget(page)

    def populate(self):
        self.menu.clear()
        group = {}
        for index in range(self.tabs.count()):
            if self.tabs.isTabVisible(index):
                group.setdefault(_section(self.tabs.tabText(index)), []).append(index)
        for label in ("Работа", "Суды", "Программа", "Другие"):
            if label not in group:
                continue
            self.menu.addSection(label)
            for index in group[label]:
                page = self.tabs.widget(index)
                action = self.menu.addAction(self.tabs.tabIcon(index), self.tabs.tabText(index))
                action.setCheckable(True)
                action.setChecked(index == self.tabs.currentIndex())
                action.setEnabled(self.tabs.isTabEnabled(index))
                action.setToolTip(self.tabs.tabToolTip(index))
                action.triggered.connect(lambda checked=False, page=page: self._select(page))
