"""Real offscreen Qt thread tests, all installation and admission actions mocked."""
import time
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from PySide6.QtCore import QThread, QCoreApplication, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QDialog
from courtmon import ui_jobs, ui_maintenance as U


APP = QApplication.instance() or QApplication([])


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.db = SimpleNamespace(path="synthetic-never-open", get_setting=lambda k,d="": "1")
        self.svc = Mock()
        self.svc.busy.return_value = False
        self.svc.pause_for_maintenance.return_value = True
        self.svc.maintenance_drained.return_value = True
        self._commercial_switch = None
        self.quit_app = Mock()
        self.enforce_license_lock = Mock()


@pytest.fixture()
def env(monkeypatch):
    w = Window()
    action, callback, launch = Mock(), Mock(), Mock()
    monkeypatch.setattr(U.updater,"commercial_current_matches",lambda:True)
    monkeypatch.setattr(U.maintenance,"acquire",Mock(return_value="synthetic-token"))
    monkeypatch.setattr(U.maintenance,"require",Mock())
    monkeypatch.setattr(U.maintenance,"release",Mock())
    monkeypatch.setattr(U,"_open_editor",lambda *a:False)
    monkeypatch.setattr(ui_jobs,"busy",lambda:False)
    workers = []
    real_thread = U.threading.Thread
    def tracked_thread(*args, **kwargs):
        worker = real_thread(*args, **kwargs)
        workers.append(worker)
        return worker
    monkeypatch.setattr(U, "threading", SimpleNamespace(Thread=tracked_thread))
    yield SimpleNamespace(w=w, action=action, callback=callback, launch=launch)
    if w._commercial_switch is not None:
        w._commercial_switch.timer.stop()
    for worker in workers:
        worker.join(2)
        assert not worker.is_alive(), "synthetic maintenance worker did not drain"
    # The tests still use actual QThread and queued Signal delivery. If a
    # QThread survives its test, fail loudly rather than destroy or terminate it.
    assert not any(t.isRunning() for t in w.findChildren(QThread))
    APP.processEvents()
    w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    APP.processEvents()


def start_thread(parent):
    thread = QThread(parent)
    thread.start()
    deadline = time.monotonic()+2
    while not thread.isRunning() and time.monotonic()<deadline:
        QTest.qWait(5)
    assert thread.isRunning()
    return thread


def stop_thread(thread):
    thread.quit()
    assert thread.wait(2000)
    assert not thread.isRunning()


def begin(e, **kwargs):
    return U.begin(e.w,e.action,e.callback,launch=e.launch,**kwargs)


def test_running_hidden_qthread_blocks_admission_even_allowed_dialog(env):
    dialog = QDialog(env.w)
    assert not dialog.isVisible()
    thread = start_thread(dialog)
    try:
        # The allowed dialog is exempt from editor checks, not its worker.
        assert U._qthreads_busy()
        assert not begin(env, allowed=dialog)
        U.maintenance.acquire.assert_not_called()
        env.w.svc.pause_for_maintenance.assert_not_called()
        env.action.assert_not_called()
    finally:
        stop_thread(thread)
        dialog.close()


def test_late_qthread_waits_then_switches_after_idle(env):
    assert begin(env)
    switch = env.w._commercial_switch
    switch.timer.stop()
    env.w.svc.pause_for_maintenance.assert_called_once()
    thread = start_thread(env.w)
    try:
        switch._poll()
        assert not switch.worker_started
        U.maintenance.require.assert_not_called()
        env.action.assert_not_called()
        env.launch.assert_not_called()
    finally:
        stop_thread(thread)
    switch._poll()
    deadline = time.monotonic()+2
    while not env.w.quit_app.called and time.monotonic()<deadline:
        QTest.qWait(10)
    env.action.assert_called_once_with("synthetic-token")
    env.launch.assert_called_once()
    U.maintenance.require.assert_called_once_with(env.w.db.path,"synthetic-token")
    env.w.quit_app.assert_called_once()
    U.maintenance.release.assert_not_called()


def test_late_qthread_times_out_releases_gate_without_launch(env):
    assert begin(env)
    switch=env.w._commercial_switch
    switch.timer.stop()
    thread=start_thread(env.w)
    try:
        switch.deadline=time.monotonic()-1
        switch._poll()
        assert env.w._commercial_switch is None and not switch.worker_started
        env.action.assert_not_called()
        env.launch.assert_not_called()
        env.w.quit_app.assert_not_called()
        U.maintenance.require.assert_not_called()
        U.maintenance.release.assert_called_once_with(env.w.db,"synthetic-token")
        env.w.svc.resume_after_maintenance.assert_called_once()
        env.callback.assert_called_once()
        assert env.w.isEnabled()
    finally:
        stop_thread(thread)


def test_unreadable_qthread_state_fails_closed_before_admission(env,monkeypatch):
    monkeypatch.setattr(U,"_qthreads_busy",Mock(side_effect=RuntimeError("unreadable synthetic")))
    assert not begin(env)
    U.maintenance.acquire.assert_not_called()
    env.action.assert_not_called()


def test_unreadable_after_pause_aborts_and_resumes(env,monkeypatch):
    assert begin(env)
    switch=env.w._commercial_switch
    switch.timer.stop()
    monkeypatch.setattr(U,"_qthreads_busy",Mock(side_effect=RuntimeError("unreadable synthetic")))
    switch._poll()
    assert env.w._commercial_switch is None
    U.maintenance.release.assert_called_once()
    env.w.svc.resume_after_maintenance.assert_called_once()
    env.action.assert_not_called()
    env.launch.assert_not_called()
    env.w.quit_app.assert_not_called()
