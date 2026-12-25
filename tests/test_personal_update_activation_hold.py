"""Synthetic hold boundary. No process, socket, network or current installation."""
import json
from types import SimpleNamespace
import pytest
from courtmon import appctl,layout,updater
from courtmon.personal_update_hold import HOLD_MESSAGE,activation_allowed


def fail(*args,**kwargs):
    pytest.fail("Forbidden activation effect")


@pytest.mark.parametrize("data",[b"quit",b"ping",b"showquit",b"quit\\n",b"show ping",b"",None])
def test_local_ipc_no_legacy_commands(data):
    class Wire:
        got=False
        reply=None
        def property(self,name): return self.got
        def setProperty(self,name,value): self.got=value
        def write(self,value): self.reply=value
        def flush(self): pass
    w=Wire()
    appctl.local_message(SimpleNamespace(remote_command=fail,show_normal=fail,quit_app=fail),w,data)
    assert json.loads(w.reply)["error"]==HOLD_MESSAGE


def test_local_exact_status_show():
    class Wire:
        got=False
        reply=None
        def property(self,name): return self.got
        def setProperty(self,name,value): self.got=value
        def write(self,value): self.reply=value
        def flush(self): pass
    shown=[]; calls=[]
    window=SimpleNamespace(remote_command=lambda cmd:calls.append(cmd) or {"status":"fixture"},show_normal=lambda:shown.append(1))
    w=Wire();appctl.local_message(window,w,b"status")
    assert json.loads(w.reply)=={"status":"fixture"} and calls==["status"]
    appctl.local_message(window,w,b"show")
    assert not shown
    w=Wire();appctl.local_message(window,w,b"show")
    assert w.reply==b"ok" and shown==[1]


def test_explicit_mcp_activation_denied_before_wire_or_pointer(monkeypatch):
    monkeypatch.setattr(appctl,"_qt",fail)
    monkeypatch.setattr(layout,"rollback",fail)
    assert activation_allowed() is False
    for cmd in ("update","restart"):
        assert not appctl.command(cmd)["ok"]
        assert json.loads(appctl.send(cmd))["error"]==HOLD_MESSAGE
    assert not appctl.rollback()["ok"]


def test_gui_remote_update_only_schedules_check(monkeypatch):
    from PySide6.QtCore import QTimer
    from courtmon.ui_main import MainWindow
    queued=[]
    monkeypatch.setattr(QTimer,"singleShot",lambda ms,cb:queued.append((ms,cb)))
    window=SimpleNamespace(remote_update=lambda:None,restart_app=fail)
    response=MainWindow.remote_command(window,"update")
    assert HOLD_MESSAGE in response["message"] and queued==[(0,window.remote_update)]
    assert MainWindow.remote_command(window,"restart")=={"error":HOLD_MESSAGE}
    assert len(queued)==1
