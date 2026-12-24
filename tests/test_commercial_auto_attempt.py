"""Offline current commercial update state gate; no actual installer or process."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from courtmon import build_config, ui_main, ui_maintenance as U, ui_jobs, ui_windows, updater

INFO = {"version": "fixture-next", "build": 70001}
PATH = "synthetic-signed-package.zip"


class Window:
    _try_install = ui_main.MainWindow._try_install
    _auto_downloaded = ui_main.MainWindow._auto_downloaded
    _auto_installed = ui_main.MainWindow._auto_installed
    _update_found = ui_main.MainWindow._update_found
    def __init__(self):
        self.mode="1"
        self.db=SimpleNamespace(get_setting=lambda key,default="":self.mode if key=="auto_install" else "1")
        self._ready_update=(INFO,PATH)
        self._auto_updating=True
        self._commercial_switch=None
        self._quit=False
        self._handover=False
        self._upd=Mock()
        self._notify_update=Mock()
        self.handover=Mock()
        self._auto_update=Mock()


@pytest.fixture
def env(monkeypatch):
    w=Window()
    queued, starts=[],[]
    state={"begin":False}
    def begin(_w,action,callback,**kwargs):
        starts.append(callback)
        assert kwargs["automatic"] is True
        return state["begin"]
    def timer(ms,callback):
        assert ms==60_000
        queued.append(callback)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(U,"begin",begin)
    monkeypatch.setattr(QTimer,"singleShot",timer)
    monkeypatch.setattr(updater,"is_frozen",lambda:True)
    monkeypatch.setattr(ui_windows,"open_windows",Mock(side_effect=RuntimeError("legacy probe must not run")))
    return w,queued,starts,state


def test_indefinite_wait_one_retry_and_single_maintenance_owner(env):
    w,q,starts,state=env
    w._try_install()
    for _ in range(35):
        assert len(q)==1 and w._ready_update
        w._try_install()
        assert len(q)==1
        q.pop(0)()
    assert len(q)==1 and not w.handover.called
    stale=q[0]
    state["begin"]=True
    w._try_install()
    once=len(starts)
    assert w._ready_update is None
    stale()
    w._try_install()
    assert len(starts)==once
    starts[-1]("fixture failure")
    starts[-1]("duplicate completion")
    assert w._notify_update.call_count==1 and not w._auto_updating
    assert not w.handover.called
    stale()
    assert len(starts)==once


def test_unknown_preference_waits_and_off_cancels(env):
    w,q,starts,_=env
    w.mode=None
    w._try_install()
    w._try_install()
    assert len(q)==1 and not starts
    w.mode="0"
    stale=q.pop()
    stale()
    stale()
    assert not starts and w._ready_update is None and not w._auto_updating
    w._notify_update.assert_called_once_with(INFO)


def test_late_download_duplicate_and_quit_generation(env):
    w,q,starts,state=env
    U.cancel_automatic_attempt(w)
    first,second=object(),object()
    w._commercial_update_ticket=w._commercial_download_pending=second
    w._auto_updating=True
    w._auto_downloaded(INFO,PATH,"",first)
    assert not starts and w._ready_update is None
    w._auto_downloaded(INFO,PATH,"",second)
    w._auto_downloaded(INFO,PATH,"",second)
    assert len(starts)==1 and len(q)==1
    w._quit=True
    q.pop()()
    assert not w._auto_updating and w._ready_update is None
    w._auto_downloaded(INFO,PATH,"",second)
    assert len(starts)==1 and not w.handover.called


def test_manual_switch_or_stale_background_result_never_reenters(env):
    w,q,starts,state=env
    w._try_install()
    w._commercial_switch=object()
    queued=q.pop()
    queued()
    w._update_found(INFO)
    assert not w._auto_updating and w._ready_update is None and len(starts)==1
    assert not w._auto_update.called and not w._notify_update.called
    queued()
    assert len(starts)==1


def test_unknown_install_or_busy_refuses_gate_before_acquire(monkeypatch):
    w=SimpleNamespace(db=SimpleNamespace(get_setting=lambda *_:"1"),
                      svc=SimpleNamespace(busy=lambda:False),
                      _lazy_tabs={}, tabs=SimpleNamespace(currentWidget=lambda:object()))
    acquire=Mock()
    monkeypatch.setattr(U.maintenance,"acquire",acquire)
    monkeypatch.setattr(U,"_gui_work_idle",lambda *_:True)
    for result in (False,None,1):
        monkeypatch.setattr(U.updater,"commercial_current_matches",lambda:result)
        assert U.begin(w,Mock(),Mock()) is False
    monkeypatch.setattr(U.updater,"commercial_current_matches",Mock(side_effect=OSError("fixture")))
    assert U.begin(w,Mock(),Mock()) is False
    monkeypatch.setattr(U.updater,"commercial_current_matches",lambda:True)
    for busy in (None,0,True):
        w.svc.busy=lambda:busy
        assert U.begin(w,Mock(),Mock()) is False
    w.svc.busy=lambda:False
    w.tabs.currentWidget=Mock(side_effect=OSError("fixture"))
    assert U.begin(w,Mock(),Mock(),automatic=True) is False
    acquire.assert_not_called()


def test_unknown_ui_job_and_drain_not_affirmative_idle(monkeypatch):
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(U,"_open_editor",lambda *_:False)
    monkeypatch.setattr(U,"_qthreads_busy",lambda:False)
    for unknown in (None,0,"unknown"):
        monkeypatch.setattr(ui_jobs,"busy",lambda:unknown)
        assert U._gui_work_idle(None,None) is False
    monkeypatch.setattr(ui_jobs,"busy",lambda:False)
    assert U._gui_work_idle(None,None) is True
    monkeypatch.setattr(U,"_gui_work_idle",lambda *_:True)
    require=Mock()
    monkeypatch.setattr(U.maintenance,"require",require)
    switch=SimpleNamespace(w=SimpleNamespace(svc=SimpleNamespace(maintenance_drained=lambda:"unknown")),
                           allowed=None, worker_started=False, deadline=float("inf"))
    U.Switch._poll(switch)
    assert switch.worker_started is False
    require.assert_not_called()
