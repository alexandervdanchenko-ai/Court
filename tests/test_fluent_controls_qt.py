"""Synthetic Qt gallery and interactions for the optional Fluent light theme."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QPoint, QBuffer, QIODevice
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
    QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from courtmon import theme
from courtmon.settings_layout import compact_fields, compact_page_groups, fold_advanced, ResponsiveGroups


APP = QApplication.instance() or QApplication([])


def apply_fixture_theme(name):
    # Optional repo-local fonts are loaded only into this test process.
    # Never access app_dir or install system fonts.
    from pathlib import Path
    from PySide6.QtGui import QFontDatabase
    font_dir = os.environ.get("COURTMON_TEST_FONT_DIR")
    if font_dir:
        for face in ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf"):
            if QFontDatabase.addApplicationFont(str(Path(font_dir) / face)) < 0:
                raise RuntimeError("Could not load repo-local preview font: " + face)
    with patch.object(theme, "_brand_images", side_effect=RuntimeError("fixture: no files")), \
         patch.object(theme, "_load_fonts", return_value=None):
        theme.apply(APP, name)


def group(title, page_layout):
    box = QGroupBox(title)
    form = QFormLayout(box)
    page_layout.addWidget(box)
    return box, form


class SettingsGallery(QWidget):
    """Same synthetic settings data under the previous and proposed appearance."""

    def __init__(self, compact=True):
        super().__init__()
        self.setObjectName("page")
        self.setWindowTitle("CourtMonitor: учебный экран настроек")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame(objectName="brandbar")
        head = QHBoxLayout(header)
        head.setContentsMargins(16, 8, 16, 8)
        title = QLabel("Настройки CourtMonitor", objectName="brandTitle")
        head.addWidget(title)
        head.addStretch()
        self.help = QPushButton("Справка")
        self.help.setProperty("class", "quiet")
        head.addWidget(self.help)
        outer.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setMovable(False)
        outer.addWidget(self.tabs, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        layout = QVBoxLayout(page)
        scroll.setWidget(page)
        self.tabs.addTab(scroll, "Подключения")
        self.connection_groups = []

        account, account_form = group("Учётные данные", layout)
        self.connection_groups.append(account)
        self.esia_login = QLineEdit("demo@example.invalid")
        self.esia_password = QLineEdit("synthetic")
        self.esia_password.setEchoMode(QLineEdit.Password)
        account_form.addRow("Логин", self.esia_login)
        account_form.addRow("Пароль", self.esia_password)
        self.auth_method = QComboBox()
        self.auth_method.addItems(["Логин и пароль", "Электронная подпись"])
        account_form.addRow("Способ входа", self.auth_method)
        self.test_connection = QPushButton("Проверить подключение")
        account_form.addRow("", self.test_connection)

        telegram, tg_form = group("Уведомления Telegram", layout)
        self.connection_groups.append(telegram)
        self.token = QLineEdit("synthetic-fixture-token")
        self.token.setEchoMode(QLineEdit.Password)
        tg_form.addRow("Токен", self.token)
        self.proxy = QLineEdit("")
        self.api_base = QLineEdit("https://example.invalid")
        tg_form.addRow("Прокси", self.proxy)
        tg_form.addRow("Сервер API", self.api_base)
        self.notify = QCheckBox("Уведомлять об изменениях")
        self.notify.setChecked(True)
        tg_form.addRow("", self.notify)

        monitor, monitor_form = group("Мониторинг", layout)
        self.connection_groups.append(monitor)
        self.check_times = QLineEdit("07:30, 13:00, 18:00")
        monitor_form.addRow("Проверки", self.check_times)
        self.mode = QComboBox()
        self.mode.addItems(["Один раз в день", "Каждые 30 минут", "При открытии программы",
                            "После завершения плановой проверки всех дел"])
        monitor_form.addRow("Режим", self.mode)
        self.enabled = QCheckBox("Искать связанные инстанции")
        monitor_form.addRow("", self.enabled)

        appearance, appearance_form = group("Внешний вид и поддержка", layout)
        self.connection_groups.append(appearance)
        self.theme_choice = QComboBox()
        self.theme_choice.addItems(["Светлое (Fluent)", "Бордо с графитом", "Стандартное"])
        appearance_form.addRow("Тема", self.theme_choice)
        self.menu_button = QToolButton()
        self.menu_button.setText("Действия")
        self.menu_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.menu_button.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.menu_button)
        self.menu_action = self.menu.addAction("Проверить подключение")
        self.menu_action.setShortcut("Ctrl+R")
        self.menu.addAction("Скопировать адрес")
        self.menu.addSeparator()
        self.menu.addAction("Параметры подключения")
        disabled = self.menu.addAction("Недоступная операция")
        disabled.setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction("Удалить сохранённое подключение")
        self.menu_button.setMenu(self.menu)
        appearance_form.addRow("Команды", self.menu_button)

        layout.addStretch()
        for title in ("Дела и мониторинг", "Уведомления", "Внешний вид"):
            p = QWidget()
            v = QVBoxLayout(p)
            v.addWidget(QLabel(title))
            v.addStretch()
            self.tabs.addTab(p, title)

        footer = QFrame(objectName="dialogFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 8, 16, 8)
        fl.setSpacing(8)
        fl.addStretch()
        self.cancel = QPushButton("Отмена")
        self.save = QPushButton("Сохранить настройки")
        self.save.setProperty("class", "primary")
        fl.addWidget(self.cancel)
        fl.addWidget(self.save)
        outer.addWidget(footer)

        self.advanced = fold_advanced(tg_form, (self.proxy, self.api_base)) if compact else None
        if compact:
            compact_fields(self)
            compact_page_groups(layout)
        self.scroll = scroll
        self.group_host = self.findChild(ResponsiveGroups)


def make_dialog():
    dialog = QDialog()
    dialog.setWindowTitle("Подключение")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(16, 16, 16, 12)
    layout.setSpacing(12)
    layout.addWidget(QLabel("Проверить подключение", objectName="dialogTitle"))
    description = QLabel("Проверьте параметры. Рабочие данные не отправляются.", objectName="dialogDescription")
    description.setWordWrap(True)
    layout.addWidget(description)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    body = QWidget()
    form = QFormLayout(body)
    form.setVerticalSpacing(8)
    for i, caption in enumerate(("Имя подключения", "Сервер", "Логин", "Дополнительное имя", "Режим")):
        field = QLineEdit("Учебное значение")
        form.addRow(caption, field)
    scroll.setWidget(body)
    layout.addWidget(scroll, 1)

    footer = QFrame(objectName="dialogFooter")
    foot = QHBoxLayout(footer)
    foot.setContentsMargins(0, 8, 0, 0)
    box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    box.button(QDialogButtonBox.Ok).setText("Проверить")
    box.button(QDialogButtonBox.Ok).setDefault(True)
    box.button(QDialogButtonBox.Cancel).setText("Отмена")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    foot.addWidget(box)
    layout.addWidget(footer)
    return dialog, scroll, footer, box


def png_bytes(widget):
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert widget.grab().save(buffer, "PNG")
    return bytes(buffer.data())


class FluentControlsTest(unittest.TestCase):
    def setUp(self):
        apply_fixture_theme("fluent_light")
        self.window = SettingsGallery(True)
        self.window.resize(1040, 700)
        self.window.show()
        APP.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def test_theme_registered_without_changing_original_default(self):
        self.assertIn("fluent_light", dict(theme.choices()))
        self.assertIn("burgundy", dict(theme.choices()))
        self.assertEqual(theme.DEFAULT, "burgundy")
        self.assertEqual(theme.color("accent"), "#5B3980")
        self.assertEqual(theme.color("canvas"), "#F6F7FA")
        self.assertEqual(theme.color("text"), "#252A34")

    def test_compact_fields_and_advanced_preserve_input_and_mask(self):
        w = self.window
        self.assertEqual(w.esia_login.maximumWidth(), 380)
        self.assertEqual(w.esia_password.echoMode(), QLineEdit.Password)
        self.assertEqual(w.token.echoMode(), QLineEdit.Password)
        self.assertLessEqual(w.mode.maximumWidth(), 420)
        self.assertFalse(w.proxy.isVisible())
        self.assertEqual(w.api_base.text(), "https://example.invalid")
        QTest.mouseClick(w.advanced, Qt.LeftButton)
        APP.processEvents()
        self.assertTrue(w.proxy.isVisible())
        self.assertEqual(w.api_base.text(), "https://example.invalid")
        QTest.mouseClick(w.advanced, Qt.LeftButton)
        self.assertFalse(w.proxy.isVisible())

    def test_button_keyboard_and_tabs_keep_behavior(self):
        w = self.window
        calls = []
        w.save.clicked.connect(lambda: calls.append("save"))
        w.save.setFocus()
        QTest.keyClick(w.save, Qt.Key_Space)
        self.assertEqual(calls, ["save"])
        self.assertGreaterEqual(w.save.sizeHint().height(), 30)
        self.assertLessEqual(w.save.sizeHint().height(), 40)
        w.tabs.tabBar().setFocus()
        QTest.keyClick(w.tabs.tabBar(), Qt.Key_Right)
        APP.processEvents()
        self.assertEqual(w.tabs.currentIndex(), 1)
        w.tabs.setCurrentIndex(0)
        self.assertGreaterEqual(w.tabs.tabBar().tabRect(0).height(), 30)

    def test_menu_and_dropdown_keyboard_and_hit_rows(self):
        w = self.window
        fired = []
        w.menu_action.triggered.connect(lambda: fired.append(True))
        w.menu.popup(w.menu_button.mapToGlobal(QPoint(0, w.menu_button.height())))
        APP.processEvents()
        self.assertGreaterEqual(w.menu.actionGeometry(w.menu_action).height(), 28)
        w.menu.setActiveAction(w.menu_action)
        QTest.keyClick(w.menu, Qt.Key_Return)
        APP.processEvents()
        self.assertEqual(fired, [True])
        self.assertEqual(w.mode.itemData(3, Qt.ToolTipRole), w.mode.itemText(3))
        w.mode.setCurrentIndex(0)
        w.mode.setFocus()
        QTest.keyClick(w.mode, Qt.Key_Down)
        self.assertEqual(w.mode.currentIndex(), 1)
        w.mode.showPopup()
        APP.processEvents()
        index = w.mode.model().index(0, 0)
        self.assertGreaterEqual(w.mode.view().visualRect(index).height(), 26)
        w.mode.hidePopup()

    def test_settings_groups_reflow_without_recreating_controls(self):
        w = self.window
        host = w.group_host
        self.assertIsNotNone(host)
        original = w.esia_login
        host.reflow(1000)
        positions = [host.grid.getItemPosition(host.grid.indexOf(g)) for g in w.connection_groups]
        self.assertTrue(any(p[1] == 1 for p in positions))
        w.resize(600, 700)
        APP.processEvents()
        host.reflow(540)
        positions = [host.grid.getItemPosition(host.grid.indexOf(g)) for g in w.connection_groups]
        self.assertTrue(all(p[1] == 0 and p[3] == 2 for p in positions))
        self.assertIs(w.esia_login, original)
        self.assertTrue(w.save.isVisible())

    def test_dialog_footer_stays_clickable_at_small_height(self):
        dialog, scroll, footer, box = make_dialog()
        dialog.resize(450, 320)
        dialog.show()
        APP.processEvents()
        self.assertTrue(footer.isVisible())
        self.assertTrue(box.button(QDialogButtonBox.Cancel).isVisible())
        self.assertLessEqual(scroll.geometry().bottom(), footer.geometry().top())
        QTest.mouseClick(box.button(QDialogButtonBox.Cancel), Qt.LeftButton)
        self.assertEqual(dialog.result(), QDialog.Rejected)
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
