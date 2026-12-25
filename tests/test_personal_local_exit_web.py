"""Optional Web stage and LocalExitAttempt: no bind, listener, tunnel or real DB."""
import threading
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from courtmon import web
from courtmon.local_exit_attempt import LocalExitAttempt
from test_personal_local_exit_attempt import pair
from test_personal_local_exit_attempt_lan import release_synthetic_gui_service_owners
from test_personal_lan_terminal import make_owner


def owned(gate):
    owner,outer=object(),threading.Event()
    epoch=gate.claim_owned(owner,outer)
    assert type(epoch) is object
    return owner,epoch,outer


def stage(gate,p,server=None):
    assert gate.prepare_owned_resume(*p,server)
    assert gate.stage_owned_resume(*p,server)
    assert gate.staged_owned_resume_ready(*p,server)


def test_exact_web_owner_legacy_cannot_cancel_and_no_late_reentry():
    gate=web._WebAdmission();p=owned(gate)
    assert gate.claim_owned(p[0],p[2]) is p[1]
    assert gate.claim_owned(object(),p[2]) is None
    assert gate.freeze() is None and not gate.cancel(p[1])
    assert not gate.owned_local_quiescent(object(),p[1],p[2],None)
    assert gate.owned_local_quiescent(*p,None)
    stage(gate,p)
    assert not gate.release_owned_resume(*p,None)
    assert gate.reserve("request") is None
    p[2].set()
    assert gate.reserve("request") is None
    assert gate.release_owned_resume(*p,None)
    assert not gate.release_owned_resume(*p,None)
    p[2].clear()
    assert gate.claim_owned(p[0],p[2]) is None
    t=gate.reserve("request");assert t is not None
    gate._release(t)


def test_owned_web_inherits_old_work_only_before_staging():
    gate=web._WebAdmission()
    parent=gate.reserve("request")
    gate._local.owner=parent
    p=owned(gate)
    child=gate.reserve("child",inherit=True)
    assert child is not None and not gate.prepare_owned_resume(*p,None)
    gate._release(child);gate._release(parent)
    gate._local.owner=None
    assert gate.owned_local_quiescent(*p,None)
    stage(gate,p)
    p[2].set()
    assert gate.release_owned_resume(*p,None)


def test_exact_serving_listener_identity_staged_forbids_inherited_callback():
    gate=web._WebAdmission();server=object()
    listener=gate.reserve("listener");gate._local.owner=listener
    gate.listener_heartbeat(listener,server)
    p=owned(gate)
    assert gate.owned_local_quiescent(*p,server)
    assert not gate.drained(p[1])  # local proof is never terminal
    assert gate.prepare_owned_resume(*p,server)
    assert gate.reserve("child",inherit=True) is None
    assert gate.stage_owned_resume(*p,server)
    assert gate.staged_owned_resume_ready(*p,server)
    p[2].set()
    assert gate.reserve("child",inherit=True) is None
    assert gate.release_owned_resume(*p,server)
    child=gate.reserve("child",inherit=True);assert child is not None
    gate._release(child);gate._release(listener)


def test_changed_listener_after_ready_fails_closed_even_after_restoration():
    gate=web._WebAdmission();server=object()
    listener=gate.reserve("listener");gate._local.owner=listener
    gate.listener_heartbeat(listener,server)
    p=owned(gate);stage(gate,p,server)
    p[2].set()
    assert not gate.release_owned_resume(*p,object())
    assert not gate.release_owned_resume(*p,server)
    assert gate.reserve("request") is None and not gate.cancel(p[1])
    gate._release(listener)


def test_observed_premature_outer_open_never_recovers_by_clearing():
    gate=web._WebAdmission();p=owned(gate)
    p[2].set()
    assert gate.reserve("request") is None
    assert not gate.release_owned_resume(*p,None)
    p[2].clear()
    assert not gate.owned_local_quiescent(*p,None)
    assert not gate.prepare_owned_resume(*p,None)
    assert gate.reserve("request") is None


def test_existing_unknown_ownership_blocks_stage_and_legacy_cancel():
    gate=web._WebAdmission()
    gate.unknown("synthetic unresolved cleanup")
    p=owned(gate)
    assert not gate.owned_local_quiescent(*p,None)
    assert not gate.prepare_owned_resume(*p,None)
    assert not gate.cancel(p[1])


def test_web_wrapper_refuses_active_tunnel_before_claim_and_after_ready(pair):
    _,service=pair;server=service.web
    owner,outer=object(),threading.Event()
    server.tunnel.pid=123  # synthetic value only; no process inspection
    assert server.claim_owned_web_exit(owner,outer) is None
    assert not server._admission.closing()
    server.tunnel.pid=0
    epoch=server.claim_owned_web_exit(owner,outer)
    p=(owner,epoch,outer)
    assert server.owned_web_exit_local_quiescent(*p)
    assert server.prepare_owned_web_resume(*p)
    assert server.stage_owned_web_resume(*p)
    assert server.staged_owned_web_resume_ready(*p)
    outer.set()
    server.tunnel.pid=123
    assert not server.release_owned_web_resume(*p)
    server.tunnel.pid=0
    assert not server.release_owned_web_resume(*p)
    assert server._admission.reserve("request") is None


def test_coordinator_shared_web_lan_release_precedes_service_parked_callback(pair):
    jobs,service=pair;lan=make_owner();server=service.web
    assert server.run_check([1],"synthetic")
    service.run_check.assert_not_called()
    attempt=LocalExitAttempt(jobs,service,lan=lan,web=server)
    owner=object();token=attempt.claim(owner)
    assert token and attempt.state()=="paused"
    assert lan._exit_outer is attempt._outer
    assert server._admission._owned_outer is attempt._outer
    QApplication.instance().processEvents()
    assert service._service_web_pending["state"]=="parked"
    assert not attempt.local_drained(owner,token)
    assert not attempt.global_exit_ready(owner,token)
    seen=[]
    def replay(*args,**kwargs):
        lt=lan._admit_exit_operation()
        wt=server._admission.reserve("callback")
        seen.append((jobs.accepting(),lt is not None,wt is not None,attempt._outer.is_set()))
        if lt is not None:lan._finish_exit_operation(lt)
        if wt is not None:server._admission._release(wt)
        return True
    service.run_check.side_effect=replay
    assert server._admission.reserve("new") is None
    assert attempt.cancel(owner,token)
    assert seen==[(True,True,True,True)]
    service.run_check.assert_called_once()
    assert not attempt.cancel(owner,token)


def test_active_web_work_keeps_all_owned_gates_closed_until_cancel_ready(pair):
    jobs,service=pair;lan=make_owner();server=service.web
    op=server._admission.reserve("active")
    attempt=LocalExitAttempt(jobs,service,lan=lan,web=server)
    owner=object();token=attempt.claim(owner)
    assert not attempt.local_drained(owner,token)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="cancel_pending" and not attempt._outer.is_set()
    assert not jobs.accepting() and service._service_exit_paused
    assert lan._admit_exit_operation() is None
    assert server._admission.reserve("new") is None
    server._admission._release(op)
    assert attempt.cancel(owner,token)


def test_foreign_legacy_web_owner_partial_does_not_release_foreign(pair):
    jobs,service=pair;lan=make_owner();server=service.web
    old=server.begin_web_exit_admission()
    attempt=LocalExitAttempt(jobs,service,lan=lan,web=server)
    owner=object();token=attempt.claim(owner)
    assert attempt.state()=="partial" and not attempt.local_drained(owner,token)
    assert attempt.cancel(owner,token)
    assert jobs.accepting() and not service._service_exit_paused
    assert lan._exit_token is None
    assert server._admission.closing() and server._admission._epoch is old
    assert server.cancel_web_exit_admission(old)


def test_service_web_identity_cannot_be_substituted(pair):
    jobs,service=pair
    with pytest.raises(TypeError):LocalExitAttempt(jobs,service,web=web.WebServer())
    real=service.web
    attempt=LocalExitAttempt(jobs,service,web=real)
    owner=object();token=attempt.claim(owner)
    service.web=web.WebServer()
    assert not attempt.local_drained(owner,token)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="claim_unknown" and not attempt._outer.is_set()
    assert not attempt.global_exit_ready(owner,token)
    # Synthetic fixture cleanup only. Never release the detached Web owner.
    service.web=real
    release_synthetic_gui_service_owners(attempt,jobs,service)


def test_post_open_web_identity_failure_does_not_replay_service(pair,monkeypatch):
    jobs,service=pair;lan=make_owner();server=service.web
    attempt=LocalExitAttempt(jobs,service,lan=lan,web=server)
    owner=object();token=attempt.claim(owner)
    real=server.staged_owned_web_resume_ready
    def changed(*args):
        result=real(*args)
        if result:server.tunnel.pid=123
        return result
    monkeypatch.setattr(server,"staged_owned_web_resume_ready",changed)
    assert not attempt.cancel(owner,token)
    assert attempt.state()=="postcommit_unknown" and attempt._outer.is_set()
    assert jobs.accepting() and service._service_exit_paused
    service.run_check.assert_not_called()
    assert server._admission.reserve("new") is None
    server.tunnel.pid=0
    assert not server.release_owned_web_resume(owner,attempt._web_token,attempt._outer)
    assert not attempt.cancel(owner,token) and not attempt.global_exit_ready(owner,token)
    # Explicit cleanup of isolated Service only; no Web retry or global resume.
    assert service.release_owned_service_resume(owner,attempt._service_token,attempt._outer)
