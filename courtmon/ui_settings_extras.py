"""Settings-only information and explicitly approved app download destinations.

An empty catalog is intentional. Never reuse a pairing QR or invent a release URL.
Release engineering may populate this immutable, reviewed distribution catalog only
after an official store/landing page is verified. No endpoint is contacted here.
"""
from types import MappingProxyType
from urllib.parse import urlsplit
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from .author import COMPANY

_APP_DOWNLOAD_PAGES = MappingProxyType({"android": "", "ios": ""})
_APPROVED_HOSTS = MappingProxyType({"android": frozenset({"play.google.com"}),
                                   "ios": frozenset({"apps.apple.com"})})


def approved_download_url(platform: str) -> str:
    """Only an exact compiled catalog entry; never a database, environment or user URL."""
    value = _APP_DOWNLOAD_PAGES.get(platform, "")
    if not value or len(value) > 1024 or any(ord(ch) < 33 or ch == "\\" for ch in value):
        return ""
    try:
        parts = urlsplit(value)
        if (parts.scheme != "https" or parts.hostname not in _APPROVED_HOSTS.get(platform, ())
                or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or not parts.path.strip("/") or parts.fragment):
            return ""
    except ValueError:
        return ""
    return value


def _open_approved(platform):
    # Re-read the fixed catalog, rather than trusting any text stored in a widget.
    url = approved_download_url(platform)
    return bool(url and QDesktopServices.openUrl(QUrl(url)))


def _qr_pixmap(url):
    import qrcode
    code = qrcode.QRCode(box_size=4, border=4)
    code.add_data(url)
    code.make(fit=True)
    matrix = code.get_matrix()
    # Draw exact square modules with a four-module quiet zone; no optional PIL
    # dependency or fractional resampling that could make a QR unreadable.
    box = 4
    size = len(matrix) * box
    if not 0 < size <= 512:
        raise ValueError("Local QR exceeds the settings display budget")
    image = QImage(size, size, QImage.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    black = QColor("black")
    for y, line in enumerate(matrix):
        for x, dark in enumerate(line):
            if dark:
                painter.fillRect(x * box, y * box, box, box, black)
    painter.end()
    return QPixmap.fromImage(image)


class AppDownloadsGroup(QGroupBox):
    """Separate from local Wi-Fi pairing: a QR here can only open a public release page."""

    def __init__(self, parent=None):
        super().__init__("Приложения для других устройств", parent)
        self.setObjectName("appDownloadsGroup")
        v = QVBoxLayout(self)
        intro = QLabel("Скачивание приложений. Это не код подключения к компьютеру.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        for platform, name in (("android", "Android"), ("ios", "iPhone")):
            row = QHBoxLayout()
            label = QLabel(name)
            label.setMinimumWidth(80)
            row.addWidget(label)
            url = approved_download_url(platform)
            qr = QPixmap()
            if url:
                try:
                    qr = _qr_pixmap(url)
                except (ValueError, ImportError, RuntimeError, OSError):
                    pass
            if url and not qr.isNull():
                box = QLabel()
                box.setPixmap(qr)
                box.setAlignment(Qt.AlignCenter)
                box.setAccessibleName("QR для скачивания " + name)
                row.addWidget(box)
                b = QPushButton("Открыть страницу")
                b.setAccessibleName("Открыть официальную страницу " + name)
                b.clicked.connect(lambda checked=False, p=platform: _open_approved(p))
                row.addWidget(b)
            else:
                soon = QLabel("Скоро")
                soon.setAccessibleName(name + ": скоро")
                row.addWidget(soon)
            row.addStretch(1)
            v.addLayout(row)


class InformationGroup(QGroupBox):
    """One compact local informational slot, only in Settings; no network/ad SDK."""

    def __init__(self, db, parent=None):
        super().__init__("Информация и предложения", parent)
        self.setObjectName("informationOffersGroup")
        self.db = db
        v = QVBoxLayout(self)
        self.toggle = QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setFocusPolicy(Qt.StrongFocus)
        self.toggle.setAccessibleName("Показать или скрыть информационный блок")
        v.addWidget(self.toggle, alignment=Qt.AlignLeft)
        self.body = QWidget(self)
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        name = QLabel(COMPANY)
        name.setWordWrap(True)
        layout.addWidget(name)
        note = QLabel("Здесь будут полезная информация и предложения. Адрес для сотрудничества будет добавлен.")
        note.setWordWrap(True)
        layout.addWidget(note)
        v.addWidget(self.body)
        expanded = db.get_setting("settings_information_hidden", "0") != "1"
        self.toggle.setChecked(expanded)
        self._set_expanded(expanded)
        self.toggle.toggled.connect(self._changed)

    def _set_expanded(self, expanded):
        self.body.setVisible(expanded)
        self.toggle.setText("Скрыть сведения" if expanded else "Показать сведения")
        self.toggle.setArrowType(Qt.UpArrow if expanded else Qt.DownArrow)

    def _changed(self, expanded):
        self._set_expanded(expanded)
        self.db.set_setting("settings_information_hidden", "0" if expanded else "1")
