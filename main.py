"""Точка входа: Мониторинг судебных дел."""
import getpass
import os
import sys
import traceback

from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from courtmon.db import Database
from courtmon.paths import app_dir, db_path
from courtmon.ui_main import MainWindow

SERVER_NAME = f"CourtMonitor-{getpass.getuser()}"


def excepthook(exc_type, exc, tb):
    from courtmon.tg_api import scrub
    from datetime import datetime
    from courtmon import __version__
    text = f"{datetime.now():%Y-%m-%d %H:%M:%S} версия {__version__}\n" + \
        scrub("".join(traceback.format_exception(exc_type, exc, tb)))
    try:
        from courtmon.backup import rotate_log
        rotate_log(app_dir() / "error.log")
        (app_dir() / "error.log").open("a", encoding="utf-8").write(text + "\n")
    except Exception:
        pass
    where = ""
    try:
        last = traceback.extract_tb(tb)[-1]
        where = f"\nМесто: {os.path.basename(last.filename)}, строка {last.lineno} ({last.name})"
    except Exception:  # noqa
        pass
    QMessageBox.critical(None, "Ошибка", "Произошла ошибка. Подробности записаны в файл error.log "
                         f"в рабочей папке программы ({app_dir()}).\n\n{exc_type.__name__}: {scrub(exc)}{where}")


def already_running() -> bool:
    """Если программа уже запущена, просим её показать окно и завершаемся (без второй копии).
    После обновления новая версия сначала дожидается завершения прежней."""
    import time
    if "--after-update" in sys.argv or "--restart" in sys.argv:
        for _ in range(40):
            probe = QLocalSocket(); probe.connectToServer(SERVER_NAME)
            if not probe.waitForConnected(200):
                break
            probe.disconnectFromServer(); time.sleep(0.5)
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if sock.waitForConnected(500):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(500)
        sock.disconnectFromServer()
        return True
    return False


def main():
    sys.excepthook = excepthook
    app = QApplication(sys.argv)
    app.setApplicationName("Мониторинг судебных дел")
    app.setFont(QFont("Segoe UI", 10))
    from courtmon import icons
    app.setWindowIcon(icons.app_icon())
    if already_running():
        return 0
    QLocalServer.removeServer(SERVER_NAME)   # после аварийного завершения мог остаться «мёртвый» канал
    server = QLocalServer()
    server.listen(SERVER_NAME)

    from courtmon import updater
    updater.cleanup_old()
    from courtmon import backup
    restored = backup.apply_pending_restore()     # восстановление из копии — до открытия базы
    db = Database(db_path())
    from courtmon import theme
    from courtmon.service import setting
    theme.apply(app, setting(db, "theme"))
    app.setQuitOnLastWindowClosed(False)  # программа продолжает работать в трее
    w = MainWindow(db)

    def on_connect():
        c = server.nextPendingConnection()
        if c:
            c.readyRead.connect(lambda: (c.readAll(), w.show_normal()))
            w.show_normal()
    server.newConnection.connect(on_connect)

    if "--minimized" not in sys.argv:
        w.show()
    if restored:
        QMessageBox.information(w, "Восстановление базы", restored)
    if "--after-update" in sys.argv:
        from PySide6.QtCore import QTimer
        from courtmon import __version__
        QTimer.singleShot(2500, lambda: w._toast("Программа обновлена",
                                                 f"Установлена версия {__version__}. Данные и настройки сохранены."))
        w.statusBar().showMessage(f"Программа обновлена до версии {__version__}")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
