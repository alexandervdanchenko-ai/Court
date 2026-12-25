"""Перезапуск после обновления и повторный запуск: обмен командами с запущенной копией программы.
«Запущенная копия» — отдельный процесс с тем же обработчиком команд, что и в main.py."""
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SERVER = textwrap.dedent("""
    import sys, time
    from PySide6.QtCore import QCoreApplication, QTimer
    from PySide6.QtNetwork import QLocalServer
    name, out, quit_ok = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
    app = QCoreApplication([])
    QLocalServer.removeServer(name)
    srv = QLocalServer(); srv.listen(name)
    log = open(out, "a", encoding="utf-8")
    def note(x):
        log.write(x + "\\n"); log.flush()
    def on_connect():
        c = srv.nextPendingConnection()
        def msg():
            data = bytes(c.readAll()); c.setProperty("got", True); c.write(b"ok"); c.flush()
            if b"quit" in data:
                note("quit")
                if quit_ok:
                    QTimer.singleShot(100, app.quit)
            elif b"ping" not in data:
                note("show")
        c.readyRead.connect(msg)
        c.disconnected.connect(lambda: None if c.property("got") else note("show"))
    srv.newConnection.connect(on_connect)
    QTimer.singleShot(90000, app.quit)
    note("ready")
    app.exec()
""")


def _start(tmp_path, name, quit_ok=True):
    out = tmp_path / "log.txt"
    script = tmp_path / "srv.py"
    script.write_text(SERVER, encoding="utf-8")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    p = subprocess.Popen([sys.executable, str(script), name, str(out), "1" if quit_ok else "0"], env=env)
    for _ in range(200):
        if out.exists() and "ready" in out.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    return p, out


def _main(monkeypatch, name, argv):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    sys.path.insert(0, str(ROOT))
    import main as M
    monkeypatch.setattr(M, "SERVER_NAME", name)
    monkeypatch.setattr(sys, "argv", argv)
    return M


def test_second_launch_shows_existing_window(tmp_path, monkeypatch):
    name = f"CMTest-show-{os.getpid()}"
    p, out = _start(tmp_path, name)
    try:
        M = _main(monkeypatch, name, ["CourtMonitor.exe"])
        assert M.already_running() is True
        time.sleep(0.5)
        assert "show" in out.read_text(encoding="utf-8")
    finally:
        p.kill()


def test_after_update_asks_old_copy_to_quit_and_starts(tmp_path, monkeypatch):
    from types import SimpleNamespace
    M=_main(monkeypatch,"synthetic-not-connected",["CourtMonitor.exe","--after-update"])
    sent=[]; sock=SimpleNamespace(disconnectFromServer=lambda:None)
    monkeypatch.setattr(M,"_ping",lambda timeout:sock)
    monkeypatch.setattr(M,"_send",lambda s,data:sent.append(data))
    assert M.already_running() is True and sent==[b"show"]
    monkeypatch.setattr(M,"_ping",lambda timeout:None)
    assert M.already_running() is True
    monkeypatch.setattr(sys,"argv",["CourtMonitor.exe","--restart"])
    assert M.already_running() is True
    monkeypatch.setattr(sys,"argv",["CourtMonitor.exe"])
    assert M.already_running() is False
