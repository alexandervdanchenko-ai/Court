"""Точка входа: Мониторинг судебных дел."""
import sys
import traceback

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from courtmon.db import Database
from courtmon.paths import app_dir, db_path
from courtmon.ui_main import MainWindow


def excepthook(exc_type, exc, tb):
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        (app_dir() / "error.log").open("a", encoding="utf-8").write(text + "\n")
    except Exception:
        pass
    QMessageBox.critical(None, "Ошибка", "Произошла ошибка. Подробности записаны в файл error.log "
                         "в рабочей папке программы.\n\n" + str(exc))


def main():
    sys.excepthook = excepthook
    app = QApplication(sys.argv)
    app.setApplicationName("Мониторинг судебных дел")
    app.setFont(QFont("Segoe UI", 10))
    db = Database(db_path())
    app.setQuitOnLastWindowClosed(False)  # программа продолжает работать в трее
    w = MainWindow(db)
    if "--minimized" not in sys.argv:
        w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
