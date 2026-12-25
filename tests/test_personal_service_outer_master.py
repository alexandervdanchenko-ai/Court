"""External master is capability only; no actual global exit."""
import threading

from test_personal_service_owned_staging import OwnedHarness, OwnedBot
from test_personal_service_exit_admission import wait_for


def test_master_not_set_by_service_and_local_release_exact_once():
    h=OwnedHarness(); b=OwnedBot(); h.bot=b;h._bot_owned.add(b)
    owner=object();outer=threading.Event()
    token=h.claim_owned_service_exit(owner,outer)
    assert token and h.claim_owned_service_exit(owner,outer) is token
    assert h.claim_owned_service_exit(owner) is None
    assert h.claim_owned_service_exit(owner,threading.Event()) is None
    assert not h.owned_service_exit_drained(owner,token)
    assert h.owned_service_exit_drained(owner,token,outer)
    h.callback("deferred")
    assert h.stage_owned_service_resume(owner,token,outer)
    assert h.staged_owned_service_resume_ready(owner,token,outer)
    assert not outer.is_set() and not b.latch.is_set()
    assert not h.release_owned_service_resume(owner,token,outer)
    outer.set()
    assert not b.latch.is_set() and h.calls==[]
    assert not h.release_owned_service_resume(object(),token,outer)
    assert not h.release_owned_service_resume(owner,token)
    assert h.release_owned_service_resume(owner,token,outer)
    assert outer.is_set() and b.releases==1 and h.calls==["deferred"]
    assert not h.release_owned_service_resume(owner,token,outer)
    outer.clear()
    assert h.claim_owned_service_exit(owner,outer) is None
    assert h._pools["long"].shutdown()


def test_premature_master_open_never_releases_parked_worker():
    h=OwnedHarness();p=h._pools["long"]
    started,finish=threading.Event(),threading.Event();calls=[]
    def active():
        started.set();finish.wait(3)
    assert p.submit("active",active);assert started.wait(2)
    assert p.submit("parked",lambda:calls.append(1))
    owner=object();outer=threading.Event();token=h.claim_owned_service_exit(owner,outer)
    finish.set();assert wait_for(p.exit_workers_drained)
    assert h.stage_owned_service_resume(owner,token,outer)
    inner=h._service_exit_latch
    assert not inner.is_set()
    outer.set()
    assert not h.release_owned_service_resume(owner,token,outer)
    assert not inner.is_set() and calls==[] and h._service_exit_unknown
    assert not p.submit("new",lambda:None)
    outer.clear()
    assert not h.staged_owned_service_resume_ready(owner,token,outer)
    assert p.abort_staged_resume(inner)
    assert wait_for(p.exit_workers_drained)
    assert p.stats()["queued"]==["parked"] and calls==[]


def test_readiness_revoked_by_abort_and_foreign_event_refused():
    h=OwnedHarness();owner=object();outer=threading.Event();token=h.claim_owned_service_exit(owner,outer)
    alien=threading.Event()
    assert not h.stage_owned_service_resume(owner,token,alien)
    assert not h.prepare_owned_service_resume(owner,token)
    assert h.stage_owned_service_resume(owner,token,outer)
    assert h.staged_owned_service_resume_ready(owner,token,outer)
    assert h.abort_owned_service_resume_stage(owner,token,outer)
    assert h.stage_owned_service_resume(owner,token,outer)
    outer.set()
    assert not h.release_owned_service_resume(owner,token,outer)
    assert not h._service_exit_latch.is_set()
    assert h._service_exit_unknown
    assert h._pools["long"].abort_staged_resume(h._service_exit_latch)


def test_failed_recheck_after_outer_open_keeps_children_closed():
    h=OwnedHarness();b=OwnedBot();h.bot=b;h._bot_owned.add(b)
    owner=object();outer=threading.Event();token=h.claim_owned_service_exit(owner,outer)
    assert h.stage_owned_service_resume(owner,token,outer)
    assert h.staged_owned_service_resume_ready(owner,token,outer)
    b.staged_resume_ready=lambda latch:False
    outer.set()
    assert not h.release_owned_service_resume(owner,token,outer)
    assert h._service_exit_unknown and not b.latch.is_set() and b.releases==0
    assert h._pools["long"].abort_staged_resume(h._service_exit_latch)


def test_observed_open_then_clear_is_not_a_valid_attempt():
    h=OwnedHarness();owner=object();outer=threading.Event()
    token=h.claim_owned_service_exit(owner,outer)
    assert h.stage_owned_service_resume(owner,token,outer)
    assert h.staged_owned_service_resume_ready(owner,token,outer)
    outer.set()
    assert not h.owned_service_exit_drained(owner,token,outer)
    outer.clear()
    assert not h.stage_owned_service_resume(owner,token,outer)
    assert h._service_exit_unknown and not h._service_exit_latch.is_set()
    assert h._pools["long"].abort_staged_resume(h._service_exit_latch)


def test_real_gui_registry_and_service_wait_for_same_master_then_release_locally():
    import pytest
    from courtmon.ui_jobs import UiJobs, AdmissionClosed
    h=OwnedHarness();b=OwnedBot();h.bot=b;h._bot_owned.add(b)
    jobs=UiJobs();owner=object();outer=threading.Event()
    s=h.claim_owned_service_exit(owner,outer);g=jobs.claim_owned(owner,outer)
    assert h.owned_service_exit_drained(owner,s,outer)
    assert jobs.owned_drained(owner,g,outer)
    h.callback("deferred")
    assert h.stage_owned_service_resume(owner,s,outer)
    assert jobs.prepare_owned_resume(owner,g,outer)
    assert jobs.stage_owned_resume(owner,g,outer)
    assert h.staged_owned_service_resume_ready(owner,s,outer)
    assert jobs.staged_owned_resume_ready(owner,g,outer)
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda:None,on_done=lambda *_:None)
    assert not h.release_owned_service_resume(owner,s,outer)
    assert not jobs.release_owned_resume(owner,g,outer)
    assert not outer.is_set() and not b.latch.is_set()
    outer.set()
    assert not b.latch.is_set() and not jobs.accepting() and h.calls==[]
    assert h.release_owned_service_resume(owner,s,outer)
    assert b.latch.is_set() and not jobs.accepting() and h.calls==["deferred"]
    assert jobs.release_owned_resume(owner,g,outer)
    assert jobs.accepting() and outer.is_set()
    assert not h.release_owned_service_resume(owner,s,outer)
    assert not jobs.release_owned_resume(owner,g,outer)
    assert h._pools["long"].shutdown()
