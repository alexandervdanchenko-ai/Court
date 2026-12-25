"""Inert optional LAN integration: real local coordinator, fake LAN listener."""
import threading
from unittest.mock import Mock

import pytest

from courtmon.local_exit_attempt import LocalExitAttempt
from courtmon.personal_lan import LanError
from test_personal_local_exit_attempt import pair
from test_personal_lan_terminal import (
    make_owner, FakeListener, attach, cleanup, worker_call, finish, proof,
)



def release_synthetic_gui_service_owners(attempt, jobs, service):
    """Fixture cleanup only after frozen/terminal assertions.

    There is no global resume, LAN retry, or production terminal cancellation.
    These isolated owners contain no work or external endpoints; releasing
    them is solely required by the imported pool teardown fixture.
    """
    owner, outer=attempt._owner, attempt._outer
    g, st=attempt._gui_token, attempt._service_token
    assert not outer.is_set()
    assert service._pools["long"].shutdown() is False
    assert jobs.prepare_owned_resume(owner,g,outer)
    assert service.prepare_owned_service_resume(owner,st,outer)
    assert jobs.stage_owned_resume(owner,g,outer)
    assert service.stage_owned_service_resume(owner,st,outer)
    assert jobs.staged_owned_resume_ready(owner,g,outer)
    assert service.staged_owned_service_resume_ready(owner,st,outer)
    outer.set()
    assert jobs.release_owned_resume(owner,g,outer)
    assert service.release_owned_service_resume(owner,st,outer)

def test_lan_reversible_cancel_preserves_pairing_and_shared_owner(pair):
    jobs,service=pair
    lan=make_owner()
    lan._http=object()  # synthetic QR-only state, no socket
    lan._binding="synthetic-binding"
    lan._origin="https://192.168.10.11:12345"
    lan._node="p-fixture";lan._pin="fixture"
    lan.issue_qr()
    devices=dict(lan._devices)
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    assert token and attempt.state()=="paused"
    assert lan._exit_outer is attempt._outer
    assert attempt.local_drained(owner,token) and not attempt.global_exit_ready(owner,token)
    assert not jobs.accepting() and service._service_exit_paused
    with pytest.raises(LanError):lan.issue_qr()
    assert attempt.cancel(owner,token)
    assert jobs.accepting() and not service._service_exit_paused
    assert lan._devices==devices and not lan._stop.is_set()
    assert lan._exit_token is None


def test_active_lan_keeps_cancel_pending_and_never_early_admits(pair):
    jobs,service=pair;lan=make_owner()
    op=lan._admit_exit_operation()
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    assert not attempt.local_drained(owner,token)
    assert attempt.begin_lan_terminal(owner,token) is None
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="cancel_pending" and not attempt._outer.is_set()
    assert not jobs.accepting() and service._service_exit_paused
    assert lan._admit_exit_operation() is None
    lan._finish_exit_operation(op)
    assert attempt.cancel(owner,token)
    assert jobs.accepting() and not service._service_exit_paused
    ticket=lan._admit_exit_operation()
    assert ticket is not None
    lan._finish_exit_operation(ticket)


def test_foreign_lan_preclaim_refusal_never_releases_foreign_owner(pair):
    jobs,service=pair;lan=make_owner()
    prior=proof(lan)
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    assert attempt.state()=="partial" and not attempt.local_drained(owner,token)
    assert attempt.cancel(owner,token)
    assert jobs.accepting() and not service._service_exit_paused
    assert lan._exit_token is prior[1] and not prior[2].is_set()
    assert lan._admit_exit_operation() is None
    # Synthetic fixture cleanup: only the original owner may release.
    assert lan.prepare_exit_resume(*prior)
    assert lan.stage_exit_resume(*prior)
    assert lan.staged_exit_resume_ready(*prior)
    prior[2].set()
    assert lan.release_exit_resume(*prior)


def test_lan_unknown_claim_cannot_be_cancelled(pair,monkeypatch):
    jobs,service=pair;lan=make_owner()
    real=lan.claim_exit_admission
    def uncertain(*args):
        real(*args)
        raise RuntimeError("synthetic lost acknowledgement")
    monkeypatch.setattr(lan,"claim_exit_admission",uncertain)
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    assert token and attempt.state()=="claim_unknown"
    assert not attempt.local_drained(owner,token) and not attempt.cancel(owner,token)
    assert not jobs.accepting() and service._service_exit_paused
    assert lan._admit_exit_operation() is None
    assert not attempt.global_exit_ready(owner,token)
    release_synthetic_gui_service_owners(attempt,jobs,service)


def test_lan_readiness_failure_keeps_outer_closed_then_releases_before_service(pair,monkeypatch):
    jobs,service=pair;lan=make_owner()
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    real_ready=lan.staged_exit_resume_ready
    monkeypatch.setattr(lan,"staged_exit_resume_ready",lambda *a:False)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="cancel_pending" and not attempt._outer.is_set()
    assert lan._admit_exit_operation() is None and not jobs.accepting()
    monkeypatch.setattr(lan,"staged_exit_resume_ready",real_ready)
    release=service.release_owned_service_resume
    seen=[]
    def wrapped(*args):
        op=lan._admit_exit_operation()
        seen.append((jobs.accepting(),op is not None))
        if op is not None:lan._finish_exit_operation(op)
        return release(*args)
    monkeypatch.setattr(service,"release_owned_service_resume",wrapped)
    assert attempt.cancel(owner,token)
    assert seen==[(True,True)]


def test_lan_postcommit_failure_never_replays_other_release(pair,monkeypatch):
    jobs,service=pair;lan=make_owner()
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    real=lan.release_exit_resume
    fail=Mock(return_value=False)
    monkeypatch.setattr(lan,"release_exit_resume",fail)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="postcommit_unknown" and attempt._outer.is_set()
    assert jobs.accepting() and service._service_exit_paused
    assert lan._admit_exit_operation() is None
    assert not attempt.cancel(owner,token)
    fail.assert_called_once()
    # Synthetic fixture cleanup only; production coordinator never retries.
    monkeypatch.setattr(lan,"release_exit_resume",real)
    assert real(owner,attempt._lan_token,attempt._outer)
    assert service.release_owned_service_resume(owner,attempt._service_token,attempt._outer)


def test_lan_terminal_worker_is_exact_one_shot_and_global_false(pair):
    jobs,service=pair;lan=make_owner();fake=FakeListener();thread=attach(lan,fake)
    try:
        lan._devices["synthetic"]=object()
        attempt=LocalExitAttempt(jobs,service,lan=lan)
        owner=object();token=attempt.claim(owner)
        assert attempt.begin_lan_terminal(object(),token) is None
        wrong=[]
        t=threading.Thread(target=lambda:wrong.append(attempt.begin_lan_terminal(owner,token)))
        t.start();t.join(2)
        assert wrong==[None]
        work=attempt.begin_lan_terminal(owner,token)
        assert callable(work) and attempt.state()=="lan_terminal_pending"
        assert not lan._devices and lan._stop.is_set()
        assert not work()  # claiming thread must not execute shutdown
        assert fake.shutdown_calls==0
        assert attempt.begin_lan_terminal(owner,token) is None
        assert not attempt.cancel(owner,token)
        assert not attempt.lan_terminal_ready(owner,token)
        assert finish(*worker_call(work))
        assert not finish(*worker_call(work))
        assert fake.shutdown_calls==fake.close_calls==1
        assert attempt.lan_terminal_ready(owner,token)
        assert attempt.state()=="lan_terminal_complete"
        assert not attempt.global_exit_ready(owner,token)
        assert not jobs.accepting() and service._service_exit_paused
        assert not attempt.cancel(owner,token)
        release_synthetic_gui_service_owners(attempt,jobs,service)
    finally:cleanup(fake,thread)


def test_terminal_timeout_preserves_refs_and_rejects_late_ack(pair):
    jobs,service=pair;lan=make_owner();fake=FakeListener(block_shutdown=True);thread=attach(lan,fake)
    try:
        attempt=LocalExitAttempt(jobs,service,lan=lan)
        owner=object();token=attempt.claim(owner)
        work=attempt.begin_lan_terminal(owner,token)
        worker,out=worker_call(work)
        assert fake.shutdown_entered.wait(3)
        assert not attempt.observe_lan_terminal_timeout(object(),token)
        assert attempt.observe_lan_terminal_timeout(owner,token)
        assert attempt.state()=="lan_terminal_unknown"
        assert not attempt.cancel(owner,token)
        fake.unblock.set()
        assert finish(worker,out) is False
        assert lan._http is fake and lan._thread is thread
        assert not attempt.lan_terminal_ready(owner,token)
        assert not attempt.global_exit_ready(owner,token)
        assert not attempt.observe_lan_terminal_timeout(owner,token)
        assert not jobs.accepting() and service._service_exit_paused
        release_synthetic_gui_service_owners(attempt,jobs,service)
    finally:cleanup(fake,thread)


def test_lan_success_is_not_readiness_if_service_proof_later_missing(pair,monkeypatch):
    jobs,service=pair;lan=make_owner()
    attempt=LocalExitAttempt(jobs,service,lan=lan)
    owner=object();token=attempt.claim(owner)
    work=attempt.begin_lan_terminal(owner,token)
    assert finish(*worker_call(work))
    real_drained=service.owned_service_exit_drained
    monkeypatch.setattr(service,"owned_service_exit_drained",lambda *a:False)
    assert not attempt.lan_terminal_ready(owner,token)
    assert not attempt.global_exit_ready(owner,token)
    assert not attempt.cancel(owner,token)
    monkeypatch.setattr(service,"owned_service_exit_drained",real_drained)
    release_synthetic_gui_service_owners(attempt,jobs,service)
