"""Offline automatic update idle gate: no installer, network, real windows or processes."""
from types import SimpleNamespace
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from courtmon.ui_main import MainWindow
from courtmon import ui_update, ui_windows, updater


INFO = {"version": "fixture-next", "build": 999}
PATH = "synthetic-verified-package.zip"


class FixtureWindow:
    _auto_update = MainWindow._auto_update
    _auto_downloaded = MainWindow._auto_downloaded
    _cancel_auto_update = MainWindow._cancel_auto_update
    _auto_update_idle = MainWindow._auto_update_idle
    _defer_auto_install = MainWindow._defer_auto_install
    _try_install = MainWindow._try_install
    _auto_installed = MainWindow._auto_installed

    def __init__(self):
        self.mode = "1"
        self.busy = False
        self.windows = []
        self.modal = None
        self.db = SimpleNamespace(get_setting=lambda key, default="": self.mode if key == "auto_install" else default)
        self.svc = SimpleNamespace(busy=lambda: self.busy)
        self.messages, self.notifications, self.handovers = [], [], []
        self._quit = False
        self.begin()

    def begin(self, *, automatic=True, downloaded=True):
        self._auto_updating = True
        self._update_ticket = object()
        self._update_automatic = automatic
        self._download_pending = None if downloaded else self._update_ticket
        self._ready_update = (INFO, PATH) if downloaded else None
        self._installed_update = self._installing_update = self._install_retry_pending = None
        return self._update_ticket

    def _upd(self, text, show=True):
        self.messages.append(text)

    def _notify_update(self, info):
        self.notifications.append(info)

    def handover(self, launch, text):
        self.handovers.append((launch,text))


@pytest.fixture
def env(monkeypatch):
    w=FixtureWindow()
    queued, starts = [], []
    def schedule(ms, callback):
        assert ms == 60_000
        queued.append(callback)
    def install(path, callback, *, launch):
        assert path == PATH and launch is False
        starts.append(callback)
    monkeypatch.setattr(QTimer,"singleShot",schedule)
    monkeypatch.setattr(QApplication,"instance",lambda: w)
    monkeypatch.setattr(QApplication,"activeModalWidget",lambda: w.modal)
    monkeypatch.setattr(ui_windows,"open_windows",lambda: w.windows)
    monkeypatch.setattr(ui_update,"install_async",install)
    monkeypatch.setattr(updater,"is_frozen",lambda: True)
    def forbidden(*args,**kwargs):
        pytest.fail("No real update/download/process operation in fixture")
    monkeypatch.setattr(updater,"download",forbidden)
    monkeypatch.setattr(updater,"launch_new",forbidden)
    return w,queued,starts


def tick(q):
    assert len(q)==1
    q.pop(0)()


@pytest.mark.parametrize("reason",["busy","unknown","falsey-non-bool","modal","window","unknown-windows","probe-error"])
def test_busy_or_unknown_defers_one_retry_then_idle_installs_once(env,reason):
    w,q,starts=env
    w.busy={"busy":True,"unknown":None,"falsey-non-bool":0}.get(reason,False)
    w.modal=object() if reason=="modal" else None
    w.windows=None if reason=="unknown-windows" else ([object()] if reason=="window" else [])
    if reason=="probe-error":
        def error():raise RuntimeError("fixture probe")
        w.svc.busy=error
    w._try_install()
    w.busy=False; w.modal=None; w.windows=[]
    w._try_install()
    assert not q and not starts and not w.handovers
    assert w._downloaded_update==(INFO,PATH) and w.notifications==[INFO]


def test_more_than_old_timeout_never_installs_or_duplicates_retry(env):
    w,q,starts=env
    w._install_waits=1000
    for _ in range(35): w._try_install()
    assert not q and not starts and not w.handovers


def test_busy_after_async_install_defers_handover_without_reinstall(env):
    w,q,starts=env
    ticket=w._update_ticket
    w._ready_update=None; w._installing_update=ticket
    w._auto_installed(INFO,"",ticket)
    assert not q and not starts and not w.handovers
    assert w.notifications==[INFO] and not w._auto_updating


def test_user_cancels_or_quits_before_install_stale_timer_cannot_restart(env):
    w,q,starts=env
    first=w._update_ticket
    w._cancel_auto_update(first)
    w._try_install(first)
    w.begin(); w._quit=True; w._try_install()
    assert not q and not starts and not w.handovers and not w._auto_updating


def test_old_generation_callback_and_duplicate_download_are_not_action_targets(env):
    w,q,starts=env
    first=w.begin(downloaded=False)
    w._cancel_auto_update(first)
    second=w.begin(downloaded=False)
    w._auto_downloaded(INFO,PATH,"",first)
    assert not w.notifications
    w._auto_downloaded(INFO,PATH,"",second)
    w._auto_downloaded(INFO,PATH,"",second)
    assert w.notifications==[INFO] and not starts and not q
    assert w._downloaded_update==(INFO,PATH)


def test_disable_auto_install_waits_but_explicit_request_respects_idle(env):
    w,q,starts=env
    for mode in (None,"0","1"):
        w.mode=mode; w.begin(); w._try_install()
    w.begin(automatic=False); w._try_install()
    assert not q and not starts and not w.handovers


def test_disable_auto_after_install_does_not_handover_or_reinstall(env):
    w,q,starts=env
    t=w._update_ticket
    w.mode="0"; w._ready_update=None; w._installing_update=t
    w._auto_installed(INFO,"",t)
    assert not w.handovers and not starts and not q and not w._auto_updating


def test_install_failure_notifies_without_retry_or_handover(env):
    w,q,starts=env
    t=w._update_ticket
    w._ready_update=None; w._installing_update=t
    w._auto_installed(INFO,"fixture failure",t)
    assert w.notifications==[INFO] and not starts and not q and not w.handovers
    assert not w._auto_updating


def test_existing_manual_handover_cancels_waiting_auto_attempt(env):
    w,q,starts=env
    w._handover=True; w._try_install()
    assert not starts and not w.handovers and not q and not w._auto_updating
