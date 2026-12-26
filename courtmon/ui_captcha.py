"""Очередь ручных проверок браузера в главном окне."""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)


SITE_NAMES = {
    "gas": "ГАС «Правосудие»",
    "mos": "Личный кабинет mos-gorsud.ru",
    "mos-gorsud": "Портал mos-gorsud.ru",
    "kad": "КАД Арбитр",
    "sudrf": "Сайты судов общей юрисдикции",
    "my-arbitr": "Мой арбитр",
    "vsrf": "Верховный Суд РФ",
    "ksrf": "Конституционный Суд РФ",
}

# Вкладка создаётся лениво; открытие страницы выполняет её существующий метод open_site.
SITE_TABS = {"gas": "gas", "mos": "mos"}
SITE_URLS = {
    "gas": "https://ej.sudrf.ru/history/appeals/",
    "mos": "https://mos-gorsud.ru/lk",
    "mos-gorsud": "https://mos-gorsud.ru/",
    "kad": "https://kad.arbitr.ru/",
    "sudrf": "https://sudrf.ru/",
    "my-arbitr": "https://my.arbitr.ru/",
}

REASON_NAMES = {
    "captcha": "Нужна капча",
    "session_expired": "Сессия истекла",
    "site_down": "Сайт недоступен",
    "layout_changed": "Изменилась разметка",
}


def site_name(site):
    return SITE_NAMES.get(site, site)


def _item(text, data=None):
    item = QTableWidgetItem(str(text or ""))
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    if data is not None:
        item.setData(Qt.UserRole, data)
    return item


class CaptchaQueueButton(QPushButton):
    """Заметная кнопка в строке состояния; при пустой очереди места не занимает."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setObjectName("captchaQueueButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Сайты, которым требуется ручная проверка во встроенном браузере")
        self.clicked.connect(self.main.show_captcha_queue)
        self.refresh()

    def refresh(self):
        pending = self.main.svc.captcha.pending()
        count = sum(row["case_count"] for row in pending)
        self.setText(f"⚠ Требуют действия: {len(pending)}")
        self.setToolTip("Требуют ручной проверки браузера: сайтов "
                        f"{len(pending)}, дел {count}. Нажмите, чтобы открыть очередь.")
        self.setVisible(bool(pending))


class CaptchaDialog(QDialog):
    """Единая очередь: один явный переход к сайту и одно подтверждение прохождения."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Требуют действия — проверка браузера")
        self.resize(760, 330)
        lay = QVBoxLayout(self)
        note = QLabel("Проверку проходит человек. Остальные сайты продолжают проверяться. "
                      "После подтверждения программа повторит проверку только затронутых дел.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Сайт", "Дел", "Причина", "Время запроса"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self._go)
        lay.addWidget(self.table)
        buttons = QHBoxLayout()
        self.go_button = QPushButton("Пройти проверку")
        self.passed_button = QPushButton("Проверка пройдена")
        refresh_button = QPushButton("Обновить")
        close_button = QPushButton("Закрыть")
        self.go_button.clicked.connect(self._go)
        self.passed_button.clicked.connect(self._passed)
        refresh_button.clicked.connect(self.refresh)
        close_button.clicked.connect(self.hide)
        buttons.addWidget(self.go_button)
        buttons.addWidget(self.passed_button)
        buttons.addWidget(refresh_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        lay.addLayout(buttons)
        self.refresh()
        from .ui_common import fit_to_screen
        fit_to_screen(self, 760, 330)

    def refresh(self):
        pending = self.main.svc.captcha.pending()
        self.table.setRowCount(len(pending))
        for row, status in enumerate(pending):
            site = status["site"]
            when = status.get("requested_at")
            stamp = datetime.fromtimestamp(when).strftime("%d.%m.%Y %H:%M") if when is not None else "—"
            values = [site_name(site), status["case_count"], REASON_NAMES.get(status.get("reason"),
                                                                               status.get("reason") or "—"), stamp]
            for col, value in enumerate(values):
                item = _item(value, site if col == 0 else None)
                if col == 0:
                    item.setToolTip(site)
                self.table.setItem(row, col, item)
        enabled = bool(pending)
        self.go_button.setEnabled(enabled)
        self.passed_button.setEnabled(enabled)
        if enabled:
            self.table.selectRow(0)

    def selected_site(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.data(Qt.UserRole) if item is not None else None

    def _go(self, *_):
        site = self.selected_site()
        if site and self.main.open_captcha_site(site):
            self.hide()

    def _passed(self):
        site = self.selected_site()
        if not site:
            return
        self.main.complete_captcha(site)
        self.refresh()
        if not self.main.svc.captcha.pending():
            self.hide()


def open_site_in_browser(main, site):
    """Источник без собственной вкладки: существующий публичный браузерный интерфейс."""
    url = SITE_URLS.get(site)
    if not url:
        QMessageBox.information(main, "Проверка браузера",
                                f"Для источника «{site_name(site)}» пока нет вкладки или адреса перехода. "
                                "Откройте сайт в браузере программы и вернитесь к этой очереди.")
        return False
    from .browser import open_url
    if open_url(url, main.db):
        return True
    QMessageBox.warning(main, "Проверка браузера",
                        f"Не удалось открыть сайт «{site_name(site)}» в выбранном браузере. "
                        "Проверьте настройку браузера в параметрах программы.")
    return False
