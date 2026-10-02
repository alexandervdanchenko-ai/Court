"""Перезапуск после обновления: новая копия дожидается завершения прежней, при необходимости просит её закрыться,
и всегда запускается сама (не остаётся «ни одной копии»)."""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_after_update_waits_and_asks_old_copy_to_quit(monkeypatch):
    app = _app()
    import main as M
    from PySide6.QtNetwork import QLocalServer
    monkeypatch.setattr(M, "SERVER_NAME", f"CourtMonitorTest-{os.getpid()}")
    QLocalServer.removeServer(M.SERVER_NAME)
    server = QLocalServer(); assert server.listen(M.SERVER_NAME)
    got = []

    def on_connect():
        c = server.nextPendingConnection()
        c.readyRead.connect(lambda: (got.append(bytes(c.readAll())), server.close() if b"quit" in got[-1] else None))
    server.newConnection.connect(on_connect)
    # «прежняя копия» обрабатывает соединения в цикле событий, пока новая ждёт
    import time as _t
    real_sleep = _t.sleep
    monkeypatch.setattr(_t, "sleep", lambda s: (app.processEvents(), real_sleep(0.01)))
    monkeypatch.setattr(sys, "argv", ["CourtMonitor.exe", "--after-update"])
    t0 = time.time()
    assert M.already_running() is False                 # новая версия запускается
    assert any(b"quit" in x for x in got)                # прежняя копия получила просьбу закрыться
    assert time.time() - t0 < 30


def test_second_launch_shows_existing_window(monkeypatch):
    app = _app()
    import main as M
    from PySide6.QtNetwork import QLocalServer
    monkeypatch.setattr(M, "SERVER_NAME", f"CourtMonitorTest2-{os.getpid()}")
    QLocalServer.removeServer(M.SERVER_NAME)
    server = QLocalServer(); assert server.listen(M.SERVER_NAME)
    got = []
    server.newConnection.connect(lambda: (lambda c: c.readyRead.connect(lambda: got.append(bytes(c.readAll())))
                                          )(server.nextPendingConnection()))
    monkeypatch.setattr(sys, "argv", ["CourtMonitor.exe"])
    assert M.already_running() is True
    for _ in range(50):
        app.processEvents()
        if got:
            break
        time.sleep(0.02)
    assert got and b"show" in got[0]
    server.close()
