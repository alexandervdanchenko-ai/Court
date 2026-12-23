"""Synthetic gate/admission, GUI locking, and safe rollback controller regression."""
from pathlib import Path
import sqlite3

import pytest

from courtmon import license as LIC, maintenance as M, updater
from courtmon.db import Database


@pytest.fixture
def db(tmp_path, monkeypatch):
    d=Database(tmp_path/"gate.db")
    from courtmon import build_config
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"background_allowed",lambda db:True)
    monkeypatch.setattr(LIC,"_secure_account_token",lambda db:"x"*43)
    yield d
    d.conn.close()


def test_exclusion_against_other_connections(db):
    second=Database(db.path)
    try:
        with LIC.paid_operation(second):
            with pytest.raises(M.MaintenanceBusy):
                M.acquire(db)
        token=M.acquire(db)
        assert M.pending(second)
        M.require(db.path,token)
        with pytest.raises(M.MaintenanceBusy):
            M.acquire(second)
        with pytest.raises(LIC.LicenseDenied):
            with LIC.paid_operation(second):
                pytest.fail("operation admitted during maintenance")
        with pytest.raises(M.MaintenanceBusy):
            M.release(second,"z"*64)
        with pytest.raises(M.MaintenanceBusy):
            M.require(db.path,"z"*64)
        M.release(db,token)
        with LIC.paid_operation(second):
            assert not M.pending(second)
    finally:
        second.conn.close()


def test_interrupted_switch_recovers_only_without_active_ops(db):
    token=M.acquire(db)
    db.conn.execute("INSERT INTO personal_active_ops VALUES('synthetic','tag','2026-01-01')")
    db.conn.commit()
    with pytest.raises(M.MaintenanceBusy):
        M.recover_gui(db)
    assert M.pending(db)
    db.conn.execute("DELETE FROM personal_active_ops")
    db.conn.commit()
    M.recover_gui(db)
    assert not M.pending(db)
    with pytest.raises(M.MaintenanceBusy):
        M.require(db.path,token)


def test_gui_lock_no_second_owner(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance() or QApplication([])
    from courtmon import product_scope
    monkeypatch.setattr(product_scope,"local_root",lambda:tmp_path/"commercial")
    import main
    first=main.commercial_gui_lock()
    assert first is not None
    try:
        assert main.commercial_gui_lock() is None
    finally:
        first.unlock()
    second=main.commercial_gui_lock()
    assert second is not None
    second.unlock()


def test_controller_waits_and_preserves_gate_after_success(db,monkeypatch):
    import time
    from PySide6.QtWidgets import QApplication, QMainWindow
    from courtmon import ui_maintenance as U
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(updater,"commercial_current_matches",lambda:True)
    events=[]
    class Service:
        ready=False
        def busy(self): return False
        def pause_for_maintenance(self): events.append("pause");return True
        def maintenance_drained(self): return self.ready
        def resume_after_maintenance(self): events.append("resume")
    class Window(QMainWindow):
        def __init__(self):
            super().__init__();self.db=db;self.svc=Service()
        def quit_app(self):
            assert self._commercial_switch_exiting
            events.append("exit")
        def enforce_license_lock(self): events.append("license")
    w=Window()
    assert U.begin(w,lambda token: (M.require(db.path,token),events.append("switch")),
                   lambda error:events.append("error"),launch=lambda:events.append("launch"))
    c=w._commercial_switch
    c._poll()
    assert events==["pause"] and not w.isEnabled()
    with pytest.raises(LIC.LicenseDenied):
        with LIC.paid_operation(db): pass
    w.svc.ready=True
    c._poll()
    limit=time.monotonic()+3
    while "exit" not in events and time.monotonic()<limit:
        app.processEvents()
        time.sleep(0.01)
    assert events==["pause","switch","launch","exit"]
    assert M.pending(db)  # successor alone clears
    c.timer.stop()
    w.deleteLater()


def test_controller_refuses_busy_and_resumes_after_failed_switch(db,monkeypatch):
    import time
    from PySide6.QtWidgets import QApplication, QMainWindow
    from courtmon import ui_maintenance as U
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(updater,"commercial_current_matches",lambda:True)
    events=[]
    class Service:
        occupied=True
        def busy(self): return self.occupied
        def pause_for_maintenance(self): events.append("pause");return True
        def maintenance_drained(self): return True
        def resume_after_maintenance(self): events.append("resume")
    class Window(QMainWindow):
        def __init__(self):
            super().__init__(); self.db=db; self.svc=Service()
        def quit_app(self): pytest.fail("old window must not exit on failed switch")
        def enforce_license_lock(self): events.append("license")
    w=Window()
    def fail(_): raise OSError("synthetic")
    assert not U.begin(w,fail,lambda e:events.append("error"))
    assert not M.pending(db)
    w.svc.occupied=False
    assert U.begin(w,fail,lambda e:events.append("error"),launch=lambda:pytest.fail("failed switch launched"))
    w._commercial_switch._poll()
    limit=time.monotonic()+3
    while "error" not in events and time.monotonic()<limit:
        app.processEvents();time.sleep(.01)
    assert events==["pause","resume","error","license"]
    assert w.isEnabled() and not M.pending(db)
    w.deleteLater()


def test_previous_frozen_process_denied_after_pointer_switch(db,monkeypatch):
    import sys
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(updater,"commercial_current_matches",lambda:False)
    with pytest.raises(LIC.LicenseDenied):
        with LIC.paid_operation(db):
            pytest.fail("old executable admitted")
    assert not db.conn.execute("SELECT 1 FROM personal_active_ops").fetchone()


def test_database_open_is_admitted_before_any_migration(db,monkeypatch):
    from courtmon import build_config
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    identifier=M.register_db_open(db.conn)
    try:
        assert identifier
        with pytest.raises(M.MaintenanceBusy):
            M.acquire(db)
    finally:
        M.finish_db_open(db.conn,identifier)
    token=M.acquire(db)
    with pytest.raises(M.MaintenanceBusy):
        Database(db.path)
    assert M.pending_path(db.path)
    M.recover_gui_path(db.path)
    fresh=Database(db.path)
    fresh.conn.close()
    assert not db.conn.execute("SELECT 1 FROM personal_active_ops").fetchone()


def test_only_confirmed_dead_owner_pruned(db,monkeypatch):
    import os, psutil
    absent="p12345-"+"a"*32
    alive=f"p{os.getpid()}-"+"b"*32
    unknown="c"*32
    db.conn.executemany("INSERT INTO personal_active_ops VALUES(?,?,?)",
                       [(x,"tag","2026-01-01") for x in (absent,alive,unknown)])
    db.conn.commit()
    monkeypatch.setattr(psutil,"pid_exists",lambda pid:pid!=12345)
    # While an alive or legacy owner remains, gate refuses, rollback of prune is OK.
    with pytest.raises(M.MaintenanceBusy):
        M.acquire(db)
    db.conn.execute("BEGIN IMMEDIATE")
    M.prune_dead(db.conn)
    db.conn.commit()
    assert {r[0] for r in db.conn.execute("SELECT op_id FROM personal_active_ops")}=={alive,unknown}


def test_detached_ui_worker_retains_ticket_through_queued_callback(db,monkeypatch):
    import threading,time
    from PySide6.QtCore import QObject, Signal, Qt
    from PySide6.QtWidgets import QApplication
    from courtmon import ui_jobs
    from courtmon import paths
    monkeypatch.setattr(paths,"db_path",lambda:db.path)
    app=QApplication.instance() or QApplication([])
    seen=[]
    done=threading.Event()
    class Bridge(QObject):
        reply=Signal()
    bridge=Bridge()
    bridge.reply.connect(lambda: seen.append(ui_jobs.busy()), Qt.QueuedConnection)
    def target():
        bridge.reply.emit()
        done.set()
    t=ui_jobs.start(target,paid=True,denied=lambda:pytest.fail("unexpected denial"))
    assert done.wait(3)
    t.join(3)
    assert ui_jobs.busy()
    deadline=time.monotonic()+3
    while ui_jobs.busy() and time.monotonic()<deadline:
        app.processEvents()
    assert seen==[True]
    assert not ui_jobs.busy()
