"""Перезапуск и обновление: новая копия распаковывается в свою папку; сертификаты — вне временной папки."""
import os
import sys
from pathlib import Path

from courtmon import selfproc as S


def test_child_env_resets_pyinstaller(monkeypatch):
    env = S.child_env({"_PYI_APPLICATION_HOME_DIR": r"C:\Temp\_MEI1", "_PYI_PARENT_PROCESS_LEVEL": "1",
                       "_MEIPASS2": r"C:\Temp\_MEI1", "PATH": "x"})
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and env["PATH"] == "x"
    assert not any(k.startswith("_PYI_") or k == "_MEIPASS2" for k in env)


def test_spawn_uses_clean_env(monkeypatch):
    got = {}
    monkeypatch.setattr(S.subprocess, "Popen", lambda args, **k: got.update(args=args, **k))
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "/tmp/_MEI1")
    S.spawn(["prog.exe", "--restart"])
    assert got["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1" and "_PYI_APPLICATION_HOME_DIR" not in got["env"]


def test_persist_certs(tmp_path, monkeypatch):
    import certifi
    import requests.adapters
    monkeypatch.setattr(certifi, "where", certifi.where)
    monkeypatch.setattr(requests.adapters, "DEFAULT_CA_BUNDLE_PATH", requests.adapters.DEFAULT_CA_BUNDLE_PATH)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    p = S.persist_certs(tmp_path)
    assert Path(p) == tmp_path / "certs" / "cacert.pem" and Path(p).stat().st_size > 1000
    assert os.environ["REQUESTS_CA_BUNDLE"] == p and requests.adapters.DEFAULT_CA_BUNDLE_PATH == p


def test_unpack_watch(tmp_path, monkeypatch):
    d = tmp_path / "_MEI1"; d.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(d), raising=False)
    assert S.unpack_ok()
    d.rmdir()
    assert not S.unpack_ok()


def test_handover_quits_when_successor_answers(tmp_path, monkeypatch):
    """Обновление: новая копия запускается; прежняя завершается, только когда новая откликнулась."""
    import os as _os
    _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from courtmon.ui_main import MainWindow
    launched, quits = [], []
    w = MainWindow.__new__(MainWindow)
    from PySide6.QtWidgets import QMainWindow
    QMainWindow.__init__(w)
    monkeypatch.setattr(MainWindow, "quit_app", lambda self: quits.append(1))
    monkeypatch.setattr(MainWindow, "_toast", lambda self, *a, **k: None)
    w.handover(lambda: launched.append(1))
    assert launched == [1] and not quits and w._handover
    w.successor_ready()
    assert quits == [1] and w._hard_exit and not w._handover
    w.successor_ready()                                   # повторный отклик — без повторного выхода
    assert quits == [1]


def test_launch_new_args(monkeypatch):
    from courtmon import updater as U
    got = []
    monkeypatch.setattr(S, "spawn", lambda args: got.append(args))
    monkeypatch.setattr(sys, "executable", r"C:\CourtMonitor\CourtMonitor.exe")
    U.launch_new(["--minimized"])
    assert got == [[r"C:\CourtMonitor\CourtMonitor.exe", "--after-update", "--minimized"]]
