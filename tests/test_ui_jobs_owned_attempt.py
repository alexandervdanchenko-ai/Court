"""GUI ownership capability and staged cancellation, synthetic offscreen only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from courtmon.ui_jobs import AdmissionClosed, UiJobs


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def pump(app,predicate):
    end=time.monotonic()+3
    while not predicate() and time.monotonic()<end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_owned_claim_is_exact_owner_and_duplicate_only(app):
    jobs=UiJobs()
    owner,other=object(),object()
    token=jobs.claim_owned(owner)
    assert jobs.claim_owned(owner) is token
    assert jobs.owned_drained(owner,token)
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(other)
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned("not an opaque owner")
    with pytest.raises(AdmissionClosed):
        jobs.begin()
    assert not jobs.drained(token)
    assert not jobs.resume(token) and not jobs.cancel(token)
    assert not jobs.prepare_owned_resume(other,token)
    assert not jobs.stage_owned_resume(other,token)
    assert not jobs.release_owned_resume(other,token)
    assert not jobs.prepare_owned_resume(owner,object())
    assert jobs.prepare_owned_resume(owner,token)
    assert jobs.stage_owned_resume(owner,token)
    assert jobs.release_owned_resume(owner,token)


def test_legacy_generation_cannot_be_taken_over_and_retains_behavior(app):
    jobs=UiJobs()
    legacy=jobs.begin()
    assert jobs.begin() is legacy and jobs.drained(legacy)
    owner=object()
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(owner)
    assert not jobs.prepare_owned_resume(owner,legacy)
    assert jobs.resume(legacy) and jobs.accepting()
    token=jobs.claim_owned(owner)
    assert not jobs.resume(legacy) and not jobs.resume(token)
    assert jobs.prepare_owned_resume(owner,token)
    assert jobs.stage_owned_resume(owner,token)
    assert jobs.release_owned_resume(owner,token)


def test_ready_and_staged_never_admit_before_explicit_release(app):
    jobs=UiJobs()
    owner=object()
    token=jobs.claim_owned(owner)
    new=object()
    assert not jobs.release_owned_resume(owner,token)
    assert not jobs.stage_owned_resume(owner,token)
    assert jobs.prepare_owned_resume(owner,token)
    assert jobs.prepare_owned_resume(owner,token)
    assert not jobs.owned_drained(owner,token)
    assert not jobs.accepting()
    assert not jobs.release_owned_resume(owner,token)
    called=[]
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda:called.append("new"),on_done=lambda *_:None)
    assert jobs.stage_owned_resume(owner,token)
    assert jobs.stage_owned_resume(owner,token)
    assert jobs.claim_owned(owner) is token
    assert not jobs.accepting()
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda:called.append("new"),on_done=lambda *_:None)
    assert called==[]
    assert not jobs.release_owned_resume(new,token)
    assert jobs.release_owned_resume(owner,token)
    assert not jobs.release_owned_resume(owner,token) and jobs.accepting()
    worker=jobs.start(lambda:called.append("new"),on_done=lambda *_:None)
    worker.join(timeout=3)
    pump(app, lambda:not jobs.busy())
    assert called==["new"]


def test_repeated_same_owner_new_generation_rejects_stale_token(app):
    jobs=UiJobs()
    owner=object()
    first=jobs.claim_owned(owner)
    assert jobs.prepare_owned_resume(owner,first) and jobs.stage_owned_resume(owner,first)
    assert jobs.release_owned_resume(owner,first)
    second=jobs.claim_owned(owner)
    assert first is not second
    assert not jobs.owned_drained(owner,first)
    assert not jobs.prepare_owned_resume(owner,first)
    assert not jobs.stage_owned_resume(owner,first)
    assert not jobs.release_owned_resume(owner,first)
    assert jobs.owned_drained(owner,second)
    assert jobs.prepare_owned_resume(owner,second)
    assert jobs.stage_owned_resume(owner,second) and jobs.release_owned_resume(owner,second)


def test_cancel_can_stage_with_owned_active_ticket_but_not_fake_drain(app):
    jobs=UiJobs()
    gate=threading.Event()
    entered=threading.Event()
    result=[]
    owner=object()
    def work():
        entered.set()
        assert gate.wait(3)
        return "old"
    worker=jobs.start(work,on_done=lambda value,error:result.append((value,error,jobs.busy())))
    try:
        assert entered.wait(3)
        token=jobs.claim_owned(owner)
        assert not jobs.owned_drained(owner,token)
        assert jobs.prepare_owned_resume(owner,token)
        assert jobs.stage_owned_resume(owner,token)
        assert not jobs.accepting()
        # A cancelled attempt releases admission, but the old ticket lives.
        assert jobs.release_owned_resume(owner,token)
        assert jobs.accepting() and jobs.busy()
        gate.set();worker.join(timeout=3)
        pump(app,lambda:not jobs.busy())
        assert result==[("old",None,True)]
    finally:
        gate.set();worker.join(timeout=3)


def test_callback_fault_after_staging_blocks_final_release(app):
    jobs=UiJobs()
    gate=threading.Event()
    owner=object()
    seen=[]
    def broken(*_):
        seen.append(True)
        raise ValueError("fixture completion fault")
    worker=jobs.start(lambda:gate.wait(3),on_done=broken)
    try:
        token=jobs.claim_owned(owner)
        assert jobs.prepare_owned_resume(owner,token)
        assert jobs.stage_owned_resume(owner,token)
        gate.set();worker.join(timeout=3)
        pump(app,lambda:bool(seen))
        assert not jobs.owned_drained(owner,token)
        assert not jobs.prepare_owned_resume(owner,token)
        assert not jobs.stage_owned_resume(owner,token)
        assert not jobs.release_owned_resume(owner,token)
        assert not jobs.accepting()
        with pytest.raises(AdmissionClosed):
            jobs.start(lambda:None,on_done=lambda *_:None)
    finally:
        gate.set();worker.join(timeout=3)


def test_wrong_thread_has_no_ownership_or_release_authority(app):
    jobs=UiJobs()
    owner=object()
    token=jobs.claim_owned(owner)
    decisions=[]
    def wrong():
        for fn in (jobs.owned_drained,jobs.prepare_owned_resume,jobs.stage_owned_resume,jobs.release_owned_resume):
            decisions.append(fn(owner,token))
        try:
            jobs.claim_owned(owner)
        except AdmissionClosed:
            decisions.append("closed")
    worker=threading.Thread(target=wrong)
    worker.start();worker.join(timeout=3)
    assert decisions==[False,False,False,False,"closed"]
    assert jobs.owned_drained(owner,token)
    assert jobs.prepare_owned_resume(owner,token)
    assert jobs.stage_owned_resume(owner,token)
    assert jobs.release_owned_resume(owner,token)
