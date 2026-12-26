"""Open only the reviewed, bundled offline user guide, on explicit request."""
from hashlib import sha256
from pathlib import Path
import stat

_NAME = "help_ru.html"
_SIZE = 65497
_SHA256 = "55de1ecc635a138ffef2c9bdaf10e58bd0811e095f965de48cbb88bf1d7dd6b8"
_FALLBACK = ("Руководство пользователя недоступно в этой сборке. "
             "Проверьте установку или обновите программу официальным способом.")


def bundled_guide_path():
    """No database/settings/environment/current working directory or input path."""
    try:
        # PyInstaller supplies __file__ under _internal/courtmon in onedir builds.
        path = Path(__file__).resolve().with_name(_NAME)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != _SIZE:
            return None
        with path.open("rb") as stream:
            data = stream.read(_SIZE + 1)
        if len(data) != _SIZE or sha256(data).hexdigest() != _SHA256:
            return None
        return path
    except (OSError, RuntimeError, ValueError):
        return None


def open_user_guide(parent=None):
    """Call only from an explicit user click. Do not fetch a fallback URL."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox

    path = bundled_guide_path()
    if path is not None:
        try:
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                return True
        except (OSError, RuntimeError, ValueError):
            pass
    QMessageBox.information(parent, "Руководство пользователя", _FALLBACK)
    return False


def user_guide_button(parent=None):
    """Create the compact explicit action without opening anything at startup."""
    from PySide6.QtWidgets import QPushButton

    button = QPushButton("Руководство пользователя", parent)
    button.setToolTip("Открыть подробную автономную справку в браузере.")
    button.clicked.connect(lambda checked=False: open_user_guide(parent))
    return button
