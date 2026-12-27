"""Synthetic commercial X-button default, preserving stored opt-in and voluntary drain."""
import os
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication,QMainWindow
from courtmon import service as S, build_config
from courtmon.db import Database
from courtmon.ui_main import MainWindow


class FakeService:
    def __init__(self):
        self.ready=False
        self.begun=self.canceled=self.stopped=0

    def begin_quit_preflight(self,keep_tunnel=False):
        assert keep_tunnel is False
        self.begun+=1
        return True

    def quit_preflight_drained(self):
        return self.ready

    def cancel_quit_preflight(self):
        self.canceled+=1

    def stop_bot(self):
        self.stopped+=1


class Window(QMainWindow):
    _quit_ready=MainWindow._quit_ready
    _finish_quit=MainWindow._finish_quit
    _poll_quit_preflight=MainWindow._poll_quit_preflight
    _cancel_quit_preflight=MainWindow._cancel_quit_preflight
    quit_app=MainWindow.quit_app
    closeEvent=MainWindow.closeEvent

    def __init__(self,db):
        super().__init__()
        self.db,self.svc,self._quit=db,FakeService(),False
        self.toasts=[]
        self.saved=0

    def _save_window(self):
        self.saved+=1

    def _toast(self,*args):
        self.toasts.append(args)


@pytest.fixture
def db():
    # Build only an in-memory schema before simulated commercial flag.
    d=Database(Path(":memory:"))
    try:yield d
    finally:d.conn.close()


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_commercial_default_no_write_and_saved_settings(db,monkeypatch):
    from courtmon import ui_settings
    monkeypatch.setattr(S.lic,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    assert db.get_setting("close_to_tray",None) is None
    assert S.setting(db,"close_to_tray")=="0"
    assert ui_settings.setting(db,"close_to_tray")=="0"
    assert db.get_setting("close_to_tray",None) is None
    for value in ("1","0"):
        db.set_setting("close_to_tray",value)
        assert S.setting(db,"close_to_tray")==value
        assert ui_settings.setting(db,"close_to_tray")==value
        assert db.get_setting("close_to_tray")==value
    assert S.setting(db,"summary_time")=="08:00"


@pytest.mark.parametrize("commercial,saved,hide",[(True,None,False),(True,"0",False),(True,"1",True),(False,None,True)])
def test_x_respects_default_or_opt_in_and_no_early_quit(db,app,monkeypatch,commercial,saved,hide):
    monkeypatch.setattr(S.lic,"COMMERCIAL_BUILD",commercial)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",commercial)
    if saved is not None:db.set_setting("close_to_tray",saved)
    exits=[]
    monkeypatch.setattr(QApplication,"quit",staticmethod(lambda:exits.append(True)))
    win=Window(db)
    try:
        win.show();app.processEvents()
        ev=QCloseEvent();win.closeEvent(ev);app.processEvents()
        assert not ev.isAccepted() and win.saved==1
        assert win.isVisible() is not hide
        assert not exits and not win._quit and win.svc.stopped==0
        if hide:
            assert win.svc.begun==0 and len(win.toasts)==1
            assert getattr(win,"_quit_wait_dialog",None) is None
        else:
            assert win.svc.begun==1 and not win.toasts
            dlg=win._quit_wait_dialog
            assert dlg.isVisible() and win._quit_wait_timer.isActive()
            # Cancel keeps the same service and profile. Retry closes only once
            # the already-admitted operation voluntarily completes.
            dlg.reject();app.processEvents()
            assert win.svc.canceled==1 and not win._quit and not exits and win.isVisible()
            ev2=QCloseEvent();win.closeEvent(ev2);app.processEvents()
            assert not ev2.isAccepted() and win.svc.begun==2 and not exits
            win.svc.ready=True
            win._poll_quit_preflight()
            assert win._quit and exits==[True] and win.svc.stopped==1
            assert win._quit_wait_dialog is None
        assert db.get_setting("close_to_tray",None)==saved
    finally:
        dlg=getattr(win,"_quit_wait_dialog",None)
        if dlg is not None:dlg.reject();app.processEvents()
        win._quit=True;win.close();win.deleteLater();app.processEvents()


def test_fresh_commercial_ready_exit_routes_existing_finish(db,app,monkeypatch):
    monkeypatch.setattr(S.lic,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    exits=[]
    monkeypatch.setattr(QApplication,"quit",staticmethod(lambda:exits.append(True)))
    win=Window(db);win.svc.ready=True
    try:
        win.show();app.processEvents()
        ev=QCloseEvent();win.closeEvent(ev)
        assert not ev.isAccepted() and win._quit and exits==[True]
        assert win.svc.begun==1 and win.svc.stopped==1 and not win.toasts
        assert getattr(win,"_quit_wait_dialog",None) is None
        assert db.get_setting("close_to_tray",None) is None
    finally:
        win._quit=True;win.close();win.deleteLater();app.processEvents()
