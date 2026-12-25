"""Actual local GUI/Service attempt with isolated Qt and synthetic workers."""
import threading
import time
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from courtmon.local_exit_attempt import LocalExitAttempt
from courtmon.ui_jobs import UiJobs, AdmissionClosed
from test_personal_service_web_transfer import TransferHarness
from test_personal_service_exit_admission import wait_for


@pytest.fixture
def pair():
    app=QApplication.instance() or QApplication([])
    jobs=UiJobs()
    service=TransferHarness()
    yield jobs,service
    app.processEvents()
    assert service._pools["long"].shutdown()


def test_both_actual_owners_pause_drain_and_cancel_without_global_authority(pair):
    jobs,service=pair
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    assert token and attempt.claim(owner) is token and attempt.claim(object()) is None
    assert attempt.state()=="paused"
    assert attempt.local_drained(owner,token)
    assert not attempt.global_exit_ready(owner,token)
    assert not jobs.accepting() and service._service_exit_paused
    assert not attempt.cancel(object(),token)
    assert not attempt.cancel(owner,object())
    assert attempt.cancel(owner,token)
    assert attempt.state()=="cancelled"
    assert jobs.accepting() and not service._service_exit_paused
    assert not attempt.cancel(owner,token) and not attempt.claim(owner)


def test_partial_service_preclaim_refusal_never_certifies_drain_and_cancel_exact_gui(pair):
    jobs,service=pair
    service._service_exit_active=1
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    assert token and attempt.state()=="partial"
    assert not jobs.accepting() and not service._service_exit_paused
    assert not attempt.local_drained(owner,token)
    assert not attempt.global_exit_ready(owner,token)
    assert attempt.cancel(owner,token)
    assert jobs.accepting() and service._service_exit_active==1
    service._service_exit_active=0


def test_foreign_legacy_gui_claim_not_taken_or_released(pair):
    jobs,service=pair
    legacy=jobs.begin()
    attempt=LocalExitAttempt(jobs,service)
    assert attempt.claim(object()) is None and attempt.state()=="rejected"
    assert not jobs.accepting() and not service._service_exit_paused
    assert jobs.resume(legacy)


def test_active_service_worker_keeps_cancel_pending_then_exact_retry(pair):
    jobs,service=pair
    pool=service._pools["long"]
    entered,finish=threading.Event(),threading.Event()
    queued=[]
    def active():
        entered.set();finish.wait(3)
    assert pool.submit("active",active);assert entered.wait(2)
    assert pool.submit("parked",lambda:queued.append("once"))
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    try:
        assert token and not attempt.local_drained(owner,token)
        assert not attempt.cancel(owner,token)
        assert attempt.state()=="cancel_pending" and not attempt._outer.is_set()
        assert queued==[] and not jobs.accepting()
    finally:
        finish.set()
    assert wait_for(pool.exit_workers_drained)
    assert attempt.cancel(owner,token)
    assert wait_for(lambda:queued==["once"])
    assert jobs.accepting()


def test_readiness_failure_keeps_master_and_owners_closed(pair,monkeypatch):
    jobs,service=pair
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    real=service.staged_owned_service_resume_ready
    monkeypatch.setattr(service,"staged_owned_service_resume_ready",lambda *a:False)
    assert not attempt.cancel(owner,token) and attempt.state()=="cancel_pending"
    assert not attempt._outer.is_set() and not jobs.accepting() and service._service_exit_paused
    monkeypatch.setattr(service,"staged_owned_service_resume_ready",real)
    assert attempt.cancel(owner,token)


def test_accepted_gui_job_and_web_ticket_resume_once_after_master_open(pair):
    jobs,service=pair
    entered,finish=threading.Event(),threading.Event()
    seen=[]
    def old_job():
        entered.set();finish.wait(3);return "old"
    worker=jobs.start(old_job,on_done=lambda value,error:seen.append(value))
    assert entered.wait(2)
    assert service.web.run_check([1],"synthetic")
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    try:
        QApplication.instance().processEvents()
        assert service._service_web_pending["state"]=="parked"
        assert not attempt.local_drained(owner,token)
        assert not jobs.accepting()
        service.run_check.side_effect=lambda *a,**k:seen.append(("service",jobs.accepting())) or True
        assert attempt.cancel(owner,token)
        assert seen==[("service",True)]
        assert service._service_web_pending is None
        assert jobs.busy()
    finally:
        finish.set();worker.join(3)
    deadline=time.monotonic()+2
    while jobs.busy() and time.monotonic()<deadline:
        QApplication.instance().processEvents();time.sleep(.005)
    assert not jobs.busy() and seen==[("service",True),"old"]


def test_postcommit_service_failure_never_retries_or_resets_master(pair,monkeypatch):
    jobs,service=pair
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    real=service.release_owned_service_resume
    fail=Mock(return_value=False)
    monkeypatch.setattr(service,"release_owned_service_resume",fail)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="postcommit_unknown" and attempt._outer.is_set()
    assert jobs.accepting() and service._service_exit_paused
    assert not attempt.cancel(owner,token)
    fail.assert_called_once()
    # Synthetic fixture cleanup only: the coordinator never retries.
    monkeypatch.setattr(service,"release_owned_service_resume",real)
    assert real(owner,attempt._service_token,attempt._outer)


def test_wrong_thread_has_no_attempt_authority(pair):
    jobs,service=pair
    attempt=LocalExitAttempt(jobs,service)
    owner=object();token=attempt.claim(owner)
    result=[]
    thread=threading.Thread(target=lambda:result.extend([
        attempt.state(),attempt.local_drained(owner,token),attempt.cancel(owner,token)]))
    thread.start();thread.join(2)
    assert result==["unknown",False,False]
    assert attempt.state()=="paused" and attempt.cancel(owner,token)
