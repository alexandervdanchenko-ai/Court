"""Synthetic owner-bound staged service resume, no actual global exit."""
import threading
import time
from courtmon import service as S
from test_personal_service_exit_admission import Harness, wait_for


class OwnedHarness(Harness):
    _matches_service_owner = S.Service._matches_service_owner
    claim_owned_service_exit = S.Service.claim_owned_service_exit
    owned_service_exit_drained = S.Service.owned_service_exit_drained
    prepare_owned_service_resume = S.Service.prepare_owned_service_resume
    stage_owned_service_resume = S.Service.stage_owned_service_resume
    abort_owned_service_resume_stage = S.Service.abort_owned_service_resume_stage
    _service_owned_children_ready = S.Service._service_owned_children_ready
    staged_owned_service_resume_ready = S.Service.staged_owned_service_resume_ready
    release_owned_service_resume = S.Service.release_owned_service_resume


class OwnedBot:
    def __init__(self):
        self.latch = None
        self.staged = False
        self.releases = 0
    def stopped(self):
        return False
    def pause_admission(self, latch=None):
        assert latch is not None and not latch.is_set()
        self.latch = latch
        return True
    def activity_drained(self):
        return self.latch is not None and not self.latch.is_set()
    def stage_resume_admission(self, latch):
        assert latch is self.latch and not latch.is_set()
        self.staged = True
        return True
    def staged_resume_ready(self, latch):
        return latch is self.latch and self.staged and not latch.is_set()
    def abort_staged_resume(self, latch):
        assert latch is self.latch and not latch.is_set()
        self.staged = False
        return True
    def release_staged_resume(self, latch):
        assert latch is self.latch and latch.is_set() and self.staged
        self.releases += 1
        return True


def test_exact_owner_stages_bot_and_timer_without_opening_or_replaying():
    h=OwnedHarness(); b=OwnedBot(); h.bot=b;h._bot_owned.add(b)
    owner=object(); token=h.claim_owned_service_exit(owner)
    assert token and h.claim_owned_service_exit(owner) is token
    assert h.claim_owned_service_exit(object()) is None
    assert not h.cancel_service_exit_admission()
    assert not h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    assert h.owned_service_exit_drained(owner,token)
    h.callback("deferred")
    assert h.prepare_owned_service_resume(owner,token)
    assert h.stage_owned_service_resume(owner,token)
    assert b.staged and not b.latch.is_set() and b.releases==0
    assert h.timer.isActive() and h.calls==[]
    assert h.tick() is None
    assert not h.release_owned_service_resume(object(),token)
    assert not h.release_owned_service_resume(owner,object())
    assert h.release_owned_service_resume(owner,token)
    assert b.latch.is_set() and b.releases==1 and h.calls==["deferred"]
    assert not h.release_owned_service_resume(owner,token)
    assert h._pools["long"].shutdown()


def test_parked_worker_start_failure_retry_keeps_closed_then_runs_once(monkeypatch):
    h=OwnedHarness(); p=h._pools["long"]; started=threading.Event(); release=threading.Event()
    work=[]
    def active():
        started.set();release.wait(4)
    assert p.submit("active",active);assert started.wait(2)
    assert p.submit("parked",lambda:work.append("one"))
    owner=object(); token=h.claim_owned_service_exit(owner)
    assert token;release.set();assert wait_for(p.exit_workers_drained)
    assert h.prepare_owned_service_resume(owner,token)
    real=threading.Thread.start
    def fail(self):
        if self.name=="CourtMonitor-staged-pool-waiter":raise RuntimeError("synthetic start failure")
        return real(self)
    monkeypatch.setattr(threading.Thread,"start",fail)
    assert not h.stage_owned_service_resume(owner,token)
    assert work==[] and not h._service_exit_latch.is_set()
    assert not h.release_owned_service_resume(owner,token)
    monkeypatch.setattr(threading.Thread,"start",real)
    assert h.stage_owned_service_resume(owner,token)
    assert work==[] and not h._service_exit_latch.is_set()
    assert not p.submit("new",lambda:None)
    assert not p.resume_after_exit_cancel()
    assert h.release_owned_service_resume(owner,token)
    assert wait_for(lambda:work==["one"])
    assert p.shutdown(4)


def test_abort_inert_stage_preserves_queue_and_owner_for_retry():
    h=OwnedHarness(); p=h._pools["long"]; started=threading.Event(); release=threading.Event()
    done=[]
    def active():
        started.set();release.wait(4)
    assert p.submit("active",active);assert started.wait(2)
    assert p.submit("parked",lambda:done.append(1))
    owner=object(); token=h.claim_owned_service_exit(owner)
    release.set();assert wait_for(p.exit_workers_drained)
    assert h.stage_owned_service_resume(owner,token)
    assert not h._service_exit_latch.is_set()
    assert not h.abort_owned_service_resume_stage(object(),token)
    assert h.abort_owned_service_resume_stage(owner,token)
    assert wait_for(p.exit_workers_drained)
    assert done==[] and p.stats()["queued"]==["parked"]
    assert h.stage_owned_service_resume(owner,token)
    assert h.release_owned_service_resume(owner,token)
    assert wait_for(lambda:done==[1]);assert p.shutdown(4)


def test_timer_failure_before_commit_retains_closed_retriable_stage(monkeypatch):
    h=OwnedHarness(); owner=object(); token=h.claim_owned_service_exit(owner)
    old=h.timer.start
    def fail():raise RuntimeError("timer fixture failure")
    monkeypatch.setattr(h.timer,"start",fail)
    assert not h.stage_owned_service_resume(owner,token)
    assert not h._service_exit_latch.is_set()
    assert h.tick() is None
    assert not h.release_owned_service_resume(owner,token)
    monkeypatch.setattr(h.timer,"start",old)
    assert h.stage_owned_service_resume(owner,token)
    assert h.release_owned_service_resume(owner,token)
    assert h._pools["long"].shutdown()


def test_bot_not_ready_remains_closed_and_owner_retries():
    h=OwnedHarness();b=OwnedBot();h.bot=b;h._bot_owned.add(b)
    owner=object();token=h.claim_owned_service_exit(owner)
    assert h.stage_owned_service_resume(owner,token)
    ready=b.staged_resume_ready;b.staged_resume_ready=lambda latch:False
    assert not h.release_owned_service_resume(owner,token)
    assert not b.latch.is_set() and h.tick() is None
    b.staged_resume_ready=ready
    assert h.release_owned_service_resume(owner,token)
    assert h._pools["long"].shutdown()


def test_stale_owner_and_legacy_cannot_resume_next_attempt():
    h=OwnedHarness(); owner=object(); token=h.claim_owned_service_exit(owner)
    assert h.stage_owned_service_resume(owner,token)
    assert h.release_owned_service_resume(owner,token)
    next_owner=object();next_token=h.claim_owned_service_exit(next_owner)
    assert next_token is not token
    assert not h.cancel_service_exit_admission()
    assert not h.prepare_owned_service_resume(owner,token)
    assert not h.release_owned_service_resume(next_owner,token)
    assert h.stage_owned_service_resume(next_owner,next_token)
    assert h.release_owned_service_resume(next_owner,next_token)
    assert h._pools["long"].shutdown()


def test_actual_bot_and_pool_share_closed_latch_until_exact_owner_release(monkeypatch):
    from test_personal_bot_exit_admission import make, until
    h=OwnedHarness();b,api,_=make(monkeypatch)
    h.bot=b;h._bot_owned.add(b)
    entered, finish=threading.Event(),threading.Event()
    calls=[];pool_started=threading.Event();pool_finish=threading.Event();queued=[]
    p=h._pools["long"]
    def polling(offset, timeout):
        calls.append(offset)
        if len(calls)==1:
            entered.set();finish.wait(4)
        else:
            b.stop()
        return []
    def active():
        pool_started.set();pool_finish.wait(4)
    api.updates.side_effect=polling
    try:
        b.start();assert entered.wait(2)
        original=b.thread
        assert p.submit("active",active);assert pool_started.wait(2)
        assert p.submit("parked",lambda:queued.append("once"))
        owner=object();token=h.claim_owned_service_exit(owner)
        assert token and not b.resume_admission()
        finish.set();pool_finish.set()
        until(b.activity_drained)
        assert wait_for(p.exit_workers_drained)
        assert h.stage_owned_service_resume(owner,token)
        assert not h._service_exit_latch.is_set()
        assert len(calls)==1 and queued==[] and h.tick() is None
        assert not h.release_owned_service_resume(object(),token)
        assert h.release_owned_service_resume(owner,token)
        assert wait_for(lambda:queued==["once"])
        until(b.stopped)
        assert b.thread is original and len(calls)==2
        assert not h.release_owned_service_resume(owner,token)
    finally:
        finish.set();pool_finish.set();b.stop()
        until(b.stopped)
        assert p.shutdown(4)
