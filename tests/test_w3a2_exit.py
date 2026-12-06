"""W3-A2 (рецензия W3-A1, С2 и С1): завершение с передачей работы без os._exit при живом Qt; запись сбоя при
выходе; отсутствие модального окна ошибки в неинтерактивном режиме."""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def main_mod(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    import main
    return main


def test_handover_exit_orders_shutdown(main_mod, monkeypatch):
    from PySide6.QtCore import QObject, QTimer
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    w = QObject()
    t = QTimer(w)
    t.start(100000)
    closed = []

    class Conn:
        def commit(self):
            closed.append("commit")

        def close(self):
            closed.append("close")
    db = type("Db", (), {"conn": Conn()})()

    class Exit(Exception):
        pass

    def fake_exit(code):
        raise Exit(code)
    monkeypatch.setattr(main_mod.os, "_exit", fake_exit)
    monkeypatch.setattr(main_mod.os, "name", "posix")          # ветка TerminateProcess - только Windows
    import faulthandler
    try:
        with pytest.raises(Exit):
            main_mod.handover_exit(w, db, 0)
    finally:
        faulthandler.disable()
    assert not t.isActive() and closed == ["commit", "close"]


def test_report_exit_fault(main_mod, tmp_path, monkeypatch):
    rec = []
    from courtmon import actionlog
    monkeypatch.setattr(actionlog, "record", rec.append)
    (tmp_path / main_mod.EXIT_FAULT_LOG).write_text("", encoding="utf-8")
    assert main_mod.report_exit_fault(tmp_path) == "" and not (tmp_path / main_mod.EXIT_FAULT_LOG).exists()
    (tmp_path / main_mod.EXIT_FAULT_LOG).write_text("Windows fatal exception: access violation\n", encoding="utf-8")
    assert "access violation" in main_mod.report_exit_fault(tmp_path)
    assert rec and "access violation" in rec[0]
    assert (tmp_path / (main_mod.EXIT_FAULT_LOG + ".1")).exists()


def test_excepthook_noninteractive_no_dialog(main_mod, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QMessageBox
    QApplication.instance() or QApplication([])
    monkeypatch.setenv("COURTMON_NONINTERACTIVE", "1")
    monkeypatch.chdir(tmp_path)                       # отчёт об ошибке без рабочей папки журнала - в текущую
    monkeypatch.setattr(QMessageBox, "exec", lambda self: pytest.fail("модальное окно в неинтерактивном режиме"))
    try:
        raise RuntimeError("сбой при запуске")
    except RuntimeError:
        main_mod.excepthook(*sys.exc_info())
    assert "сбой при запуске" in (tmp_path / "error.log").read_text(encoding="utf-8")
