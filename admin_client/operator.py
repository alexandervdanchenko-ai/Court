"""Separate operator entry point. Disconnected by default; no demo records.

The existing staff web surface is the authority for staff authentication, MFA,
owner/support roles and permitted actions. This launcher never handles them.
It makes no requests, stores no profile, and cannot open arbitrary user URLs.
"""
from pathlib import Path
from urllib.parse import urlsplit
import webbrowser

from admin_client.staff_origin import staff_url

APP_NAME = "CourtMonitor Admin"
APP_ID = "Danchenko.CourtMonitor.Admin"
# Future signed admin release only, after explicit verified server deployment.
# Neither environment, command line nor a local setting can enable this gate.
LIVE_STAFF_ENABLED = False
LIVE_STAFF_ORIGIN = ""


def live_target():
    return staff_url(LIVE_STAFF_ORIGIN) if LIVE_STAFF_ENABLED is True else None


def launch_staff(*, approved=False, expected_target=None, opener=None):
    """Explicitly open exactly the previously displayed fixed HTTPS staff page."""
    target = live_target()
    if approved is not True or target is None or expected_target != target:
        return False
    try:
        return bool((opener or webbrowser.open)(target, new=2))
    except Exception:
        # The UI must not expose an arbitrary exception containing local details.
        return False


def operator_font_family():
    """Use the repository's existing OFL-licensed Inter, not user font/profile data."""
    from PySide6.QtGui import QFontDatabase
    root = Path(__file__).resolve().parents[1] / "assets" / "fonts"
    registered = set()
    for name in ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf"):
        path = root / name
        if path.is_file():
            font_id = QFontDatabase.addApplicationFont(str(path))
            if font_id >= 0:
                registered.update(QFontDatabase.applicationFontFamilies(font_id))
    return "Inter" if "Inter" in registered else "Segoe UI"


def create_window(*, opener=None):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QFrame, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea,
        QSizePolicy, QVBoxLayout, QWidget,
    )

    family=operator_font_family()

    class OperatorWindow(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle(APP_NAME + " | Вход администратора")
            self.resize(760, 590)
            self.setMinimumSize(360, 400)
            shell = QScrollArea()
            shell.setWidgetResizable(True)
            shell.setFrameShape(QFrame.Shape.NoFrame)
            self.setCentralWidget(shell)
            page = QWidget()
            shell.setWidget(page)
            layout = QVBoxLayout(page)
            layout.setContentsMargins(20, 20, 20, 20)
            layout.setSpacing(12)

            def label(text, name=""):
                widget = QLabel(text)
                widget.setTextFormat(Qt.TextFormat.PlainText)
                widget.setWordWrap(True)
                # The label must wrap at the current viewport; a long label's
                # preferred width may not force horizontal scrolling.
                policy=widget.sizePolicy()
                policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
                widget.setSizePolicy(policy)
                if name:
                    widget.setObjectName(name)
                return widget

            layout.addWidget(label("COURTMONITOR  /  ADMIN", "Brand"))
            layout.addWidget(label("Управление подписками", "Heading"))
            layout.addWidget(label("Отдельная программа для владельца и сотрудников поддержки. "
                                   "Не открывает реестр судебных дел.", "Subtitle"))
            card = QFrame()
            card.setObjectName("Card")
            box = QVBoxLayout(card)
            box.setContentsMargins(16, 16, 16, 16)
            box.setSpacing(10)
            target = live_target()
            self.connection = label("Вход не выполнен" if target else "Сервер не подключён", "Connection")
            box.addWidget(self.connection)
            self.description = label(
                "Адрес входа: " + urlsplit(target).hostname +
                "\nПерейдите в браузер, чтобы войти. Статус входа и права проверяет сервер."
                if target else
                "В этой сборке серверный адрес не настроен. "
                "Данные аккаунтов и платежей не загружены. "
                "Подключение будет доступно после отдельной проверенной серверной поставки.")
            box.addWidget(self.description)
            self.open_button = QPushButton("Открыть вход")
            self.open_button.setObjectName("OpenStaff")
            self.open_button.setEnabled(bool(target))
            self.open_button.setToolTip("Только закреплённый HTTPS-адрес административной системы.")
            self.open_button.clicked.connect(self._open)
            box.addWidget(self.open_button)
            self.status = label("Вход и права не подтверждены.", "Status")
            box.addWidget(self.status)
            layout.addWidget(card)

            permission = QFrame()
            permission.setObjectName("Card")
            info = QVBoxLayout(permission)
            info.setContentsMargins(16, 16, 16, 16)
            info.setSpacing(8)
            info.addWidget(label("Правила доступа", "CardTitle"))
            info.addWidget(label("Вход · пароль и одноразовый код (2FA) на серверной странице."))
            info.addWidget(label("Владелец · подписки, подтверждённые платежи, журнал действий."))
            info.addWidget(label("Поддержка · разрешённые сведения об аккаунтах и обращения; "
                                 "не изменяет лицензию."))
            info.addWidget(label("Судебные дела, документы, пароли пользователей и закрытые ключи "
                                 "в администраторское приложение не поступают."))
            info.addWidget(label("Локальные телефоны не являются вторым ПК; их доверенные "
                                 "подключения не подтверждаются этим экраном."))
            layout.addWidget(permission)
            layout.addStretch(1)
            self.setStyleSheet('QWidget { font-family:"%s"; }' % family + """
                QWidget { background:#F6F7FA; color:#252A34; font-size:13px; }
                QScrollArea { background:#F6F7FA; border:0; }
                QFrame#Card { background:#FFFFFF; border:1px solid #DDE1E8; border-radius:12px; }
                QLabel { background:transparent; }
                QLabel#Brand { color:#5B3980; font-weight:700; font-size:13px; }
                QLabel#Heading { font-size:25px; font-weight:700; }
                QLabel#Subtitle { color:#515969; font-size:14px; }
                QLabel#Connection { font-size:18px; font-weight:700; color:#5B3980; }
                QLabel#CardTitle { font-size:16px; font-weight:700; }
                QLabel#Status { color:#515969; }
                QPushButton { background:#5B3980; color:#FFFFFF; padding:10px 14px;
                              border:1px solid #5B3980; border-radius:8px; font-weight:600; min-height:22px; }
                QPushButton:hover { background:#4A2C6A; }
                QPushButton:focus { border:2px solid #875EB1; }
                QPushButton:disabled { background:#E6E8EE; border-color:#DDE1E8; color:#6B7380; }
            """)

        def _open(self):
            target = live_target()
            if target is None:
                self.open_button.setEnabled(False)
                self.status.setText("Серверный адрес не подтверждён.")
                return
            confirmed = QMessageBox.question(
                self, "Открыть серверную страницу",
                "Открыть в системном браузере закреплённый адрес " + target +
                "?\nВход и права будет проверять сервер.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) == QMessageBox.StandardButton.Yes
            if not confirmed:
                return
            if launch_staff(approved=True, expected_target=target, opener=opener):
                self.status.setText("Страница передана браузеру. Вход ещё не подтверждён.")
            else:
                self.status.setText("Не удалось открыть страницу. Вход не подтверждён.")

    return OperatorWindow()


def main():
    import sys
    from PySide6.QtWidgets import QApplication
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass
    qt = QApplication(sys.argv[:1])
    qt.setApplicationName(APP_NAME)
    qt.setOrganizationName("Danchenko")
    window = create_window()
    window.show()
    return qt.exec()


if __name__ == "__main__":
    raise SystemExit(main())
