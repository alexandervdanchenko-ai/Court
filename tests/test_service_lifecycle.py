"""Resource safety for real shutdown, reversible quit and maintenance."""
import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from courtmon import service as S


def _wait(condition, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


def test_quit_pool_parks_queue_without_cancelling_active_write():
    pool = S.TaskPool("synthetic-v1", 1, 4)
    started, release, completed, queued = (threading.Event() for _ in range(4))
    cancellation = []

    def active_write():
        started.set()
        release.wait(5)
        cancellation.append(S.task_cancelled())
        completed.set()

    try:
        assert pool.submit("active", active_write)
        assert started.wait(2)
        assert pool.submit("queued", queued.set)
        pool.suspend(park_queued=True)
        assert pool.stats()["parked"] == ["queued"] and not pool.stats()["queued"]
        assert not pool.submit("new", lambda: None)
        assert not queued.is_set()
        release.set()
        assert completed.wait(2)
        assert _wait(lambda: pool.stats()["threads"] == 0)
        assert cancellation == [False] and not queued.is_set()
        assert pool.resume()
        assert queued.wait(2)
    finally:
        release.set()
        assert pool.shutdown(3)


def test_maintenance_drains_admitted_tasks_and_retires_threads():
    pool = S.TaskPool("synthetic-v2", 1, 4)
    started, gate, queued = (threading.Event() for _ in range(3))

    def work():
        started.set()
        gate.wait(5)

    try:
        assert pool.submit("active", work)
        assert started.wait(2)
        assert pool.submit("queued", queued.set)
        pool.suspend()
        assert not pool.submit("later", lambda: None)
        gate.set()
        assert queued.wait(2)
        assert _wait(lambda: pool.stats()["threads"] == 0)
        assert pool.resume()
        next_job = threading.Event()
        assert pool.submit("resumed", next_job.set) and next_job.wait(2)
    finally:
        gate.set()
        assert pool.shutdown(3)


def test_actual_shutdown_cancels_queue_and_signals_active_not_killing_it():
    pool = S.TaskPool("synthetic-v3", 1, 4)
    started, cancel_seen, release, finished, never_started = (threading.Event() for _ in range(5))

    def active():
        started.set()
        event = S.current_cancel_event()
        if event.wait(3):
            cancel_seen.set()
        release.wait(5)  # simulate a write's safe boundary, not a forced interruption
        finished.set()

    try:
        assert pool.submit("active", active)
        assert started.wait(2)
        assert pool.submit("queued", never_started.set)
        pool.suspend(park_queued=True)
        pool.request_shutdown(cancel_running=True)
        assert cancel_seen.wait(2)
        assert not pool.wait_closed(0.03)
        assert not finished.is_set()
        assert not never_started.is_set() and not pool.stats()["parked"]
        assert not pool.resume() and not pool.submit("new", lambda: None)
        release.set()
        assert finished.wait(2) and pool.wait_closed(2)
    finally:
        release.set()
        assert pool.shutdown(3)


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_service_quit_cancel_resumes_same_scheduler_then_actual_exit(app, monkeypatch):
    from courtmon.db import Database
    monkeypatch.setattr(S.lic, "COMMERCIAL_BUILD", False)
    db = Database(Path(":memory:"))
    svc = S.Service(db)
    # Isolate all networking and prove callback ordering with real executors.
    stopped, left = [], []
    monkeypatch.setattr(svc, "wifi_stop", lambda: stopped.append("wifi"))
    monkeypatch.setattr(svc, "web_stop", lambda: stopped.append("web"))
    monkeypatch.setattr(svc, "stop_bot", lambda: stopped.append("bot"))
    monkeypatch.setattr(svc, "_sync_leave", lambda: left.append(True))
    pool = S.TaskPool("single-synthetic", 1, 4)
    old = svc.long
    svc.long = svc._pools["long"] = pool
    started, release, queued = threading.Event(), threading.Event(), threading.Event()
    cancellation = []

    def active():
        started.set()
        release.wait(5)
        cancellation.append(S.task_cancelled())

    try:
        assert svc.timer.isActive()
        assert pool.submit("active", active)
        assert started.wait(2)
        assert pool.submit("queued", queued.set)
        assert svc.begin_quit_preflight()
        assert not svc.timer.isActive() and not svc.quit_preflight_drained()
        assert pool.stats()["parked"] == ["queued"]
        assert not svc._submit("backup", lambda: None)
        svc.cancel_quit_preflight()
        assert svc.timer.isActive() and svc.long is pool
        release.set()
        assert queued.wait(2)
        assert cancellation == [False]
        assert svc.begin_quit_preflight()
        assert _wait(svc.quit_preflight_drained)
        svc._on_application_quit()
        assert not svc.timer.isActive()
        assert all(p.stats()["threads"] == 0 for p in svc._pools.values())
        assert not svc._submit("backup", lambda: None)
        assert left == [True]
        svc._on_application_quit()
        assert left == [True]
    finally:
        release.set()
        svc.shutdown_tasks(3)
        old.shutdown(3)
        svc.deleteLater()
        app.processEvents()
        db.conn.close()


def test_ui_jobs_track_legacy_edition_without_paid_guard(app, monkeypatch):
    from courtmon import ui_jobs
    monkeypatch.setattr(ui_jobs.LIC, "COMMERCIAL_BUILD", False)
    def forbid(*a, **k):
        raise AssertionError("legacy paid argument must not change authorization")
    monkeypatch.setattr(ui_jobs.LIC, "paid_operation", forbid)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def work():
        started.set()
        release.wait(5)
        finished.set()

    t = ui_jobs.start(work, paid=True, name="synthetic UI write")
    try:
        assert started.wait(2) and ui_jobs.busy()
        release.set()
        assert finished.wait(2)
        t.join(2)
        end = time.monotonic() + 2
        while ui_jobs.busy() and time.monotonic() < end:
            app.processEvents()
        assert not ui_jobs.busy()
    finally:
        release.set()
        t.join(2)
        app.processEvents()


def test_mainwindow_tray_cancel_exit_and_handover(app, monkeypatch):
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QApplication, QMainWindow
    from courtmon.ui_main import MainWindow

    class DB:
        def get_setting(self, key, default=""):
            return "1" if key == "close_to_tray" else default

    class Service:
        def __init__(self):
            self.ready = False
            self.begun = self.canceled = self.stopped = 0

        def begin_quit_preflight(self, keep_tunnel=False):
            self.begun += 1
            return True

        def quit_preflight_drained(self):
            return self.ready

        def cancel_quit_preflight(self):
            self.canceled += 1

        def stop_bot(self):
            self.stopped += 1

    class Window(QMainWindow):
        _quit_ready = MainWindow._quit_ready
        _finish_quit = MainWindow._finish_quit
        _poll_quit_preflight = MainWindow._poll_quit_preflight
        _cancel_quit_preflight = MainWindow._cancel_quit_preflight
        quit_app = MainWindow.quit_app
        closeEvent = MainWindow.closeEvent

        def __init__(self):
            super().__init__()
            self.db, self.svc, self._quit = DB(), Service(), False

        def _save_window(self):
            pass

        def _toast(self, *args):
            pass

    exited = []
    monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: exited.append(True)))
    win, successor, maintenance = Window(), Window(), Window()
    try:
        # Ordinary close hides to tray; monitoring stays active.
        win.show()
        ev = QCloseEvent()
        win.closeEvent(ev)
        assert not ev.isAccepted() and not win.isVisible() and not win.svc.begun
        assert not exited

        # Explicit quit waits. Cancel leaves the same service running.
        win.quit_app()
        app.processEvents()
        assert win._quit_wait_dialog.isVisible() and win._quit_wait_timer.isActive()
        assert not exited
        win._quit_wait_dialog.reject()
        app.processEvents()
        assert win.svc.canceled == 1 and not win._quit and not exited
        assert win._quit_wait_dialog is None

        # Retry, then the active operation completes.
        win.quit_app()
        assert win.svc.begun == 2
        win.svc.ready = True
        win._poll_quit_preflight()
        assert win._quit and exited == [True] and win._quit_wait_dialog is None

        # Legacy successor handshake keeps its tunnel and existing fast path.
        successor._hard_exit = True
        successor.quit_app()
        assert successor._quit and successor.svc.web_keep_tunnel and successor.svc.begun == 0

        # Commercial maintenance already preflighted; don't restart a drain.
        maintenance._commercial_switch = object()
        maintenance.quit_app()
        assert not maintenance._quit
        maintenance._commercial_switch_exiting = True
        maintenance.quit_app()
        assert maintenance._quit and maintenance.svc.begun == 0
        assert len(exited) == 3
    finally:
        for window in (win, successor, maintenance):
            window._quit = True
            window.close()
            window.deleteLater()
        app.processEvents()


def test_service_maintenance_retires_idle_workers_and_resumes(app, monkeypatch):
    from courtmon.db import Database
    monkeypatch.setattr(S.lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(S.lic, "is_blocked", lambda _: False)
    db = Database(Path(":memory:"))
    svc = S.Service(db)
    monkeypatch.setattr(svc, "wifi_stop", lambda: None)
    monkeypatch.setattr(svc, "web_stop", lambda: None)
    monkeypatch.setattr(svc, "stop_bot", lambda: None)
    ran = threading.Event()
    try:
        assert svc.long.submit("synthetic", ran.set) and ran.wait(2)
        assert _wait(lambda: svc.long.stats()["idle"] == 1)
        assert svc.pause_for_maintenance()
        assert _wait(svc.maintenance_drained)
        assert all(p.stats()["threads"] == 0 for p in svc._pools.values())
        assert not svc.timer.isActive()
        svc.resume_after_maintenance()
        assert svc.timer.isActive()
        ran.clear()
        assert svc.long.submit("synthetic-resumed", ran.set) and ran.wait(2)
    finally:
        svc.shutdown_tasks(3)
        svc.deleteLater()
        app.processEvents()
        db.conn.close()


def test_system_exit_reports_incomplete_operation_without_force_kill(app, monkeypatch):
    from courtmon.db import Database
    monkeypatch.setattr(S.lic, "COMMERCIAL_BUILD", False)
    db = Database(Path(":memory:"))
    svc = S.Service(db)
    monkeypatch.setattr(svc, "wifi_stop", lambda: None)
    monkeypatch.setattr(svc, "web_stop", lambda: None)
    monkeypatch.setattr(svc, "stop_bot", lambda: None)
    sync, logs = [], []
    monkeypatch.setattr(svc, "_sync_leave", lambda: sync.append(True))
    monkeypatch.setattr(S.botmod, "log", logs.append)
    started, release, completed = threading.Event(), threading.Event(), threading.Event()

    def active_write():
        started.set()
        release.wait(5)
        completed.set()

    try:
        assert svc.long.submit("active-write", active_write)
        assert started.wait(2)
        svc._on_application_quit()  # OS quit can bypass the reversible GUI gate
        assert not completed.is_set()
        assert svc.long.stats()["running"]
        assert not sync
        assert any("не подтверждён" in value for value in logs)
        release.set()
        assert completed.wait(2)
    finally:
        release.set()
        svc.shutdown_tasks(3)
        svc.deleteLater()
        app.processEvents()
        db.conn.close()
