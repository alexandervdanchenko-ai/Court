"""Exact shared Event capability of GUI authority, synthetic only."""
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


def test_shared_event_stage_never_opens_until_exact_final_release(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    token=jobs.claim_owned(owner,outer)
    assert jobs.claim_owned(owner,outer) is token
    assert jobs.owned_drained(owner,token,outer)
    assert not jobs.accepting()
    assert jobs.prepare_owned_resume(owner,token,outer)
    assert jobs.stage_owned_resume(owner,token,outer)
    assert jobs.staged_owned_resume_ready(owner,token,outer)
    assert not outer.is_set()
    assert not jobs.release_owned_resume(owner,token,outer)
    called=[]
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda:called.append("new"),on_done=lambda *_:None)
    assert called==[] and not outer.is_set()
    # Only the external master may open this exact Event.
    outer.set()
    assert not jobs.accepting()
    assert not jobs.staged_owned_resume_ready(owner,token,outer)
    assert jobs.release_owned_resume(owner,token,outer)
    assert jobs.accepting() and outer.is_set()
    worker=jobs.start(lambda:called.append("new"),on_done=lambda *_:None)
    worker.join(timeout=3)
    pump(app,lambda:not jobs.busy())
    assert called==["new"]


def test_foreign_event_owner_and_legacy_never_authorize_shared_attempt(app):
    jobs=UiJobs()
    owner,other=object(),object()
    outer,foreign=threading.Event(),threading.Event()
    token=jobs.claim_owned(owner,outer)
    for candidate in (None,foreign):
        with pytest.raises(AdmissionClosed):
            jobs.claim_owned(owner,candidate)
        assert not jobs.owned_drained(owner,token,candidate)
        assert not jobs.prepare_owned_resume(owner,token,candidate)
        assert not jobs.stage_owned_resume(owner,token,candidate)
        assert not jobs.staged_owned_resume_ready(owner,token,candidate)
        assert not jobs.release_owned_resume(owner,token,candidate)
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(other,outer)
    with pytest.raises(AdmissionClosed):
        jobs.begin()
    assert not jobs.resume(token)
    assert not jobs.prepare_owned_resume(other,token,outer)
    assert not jobs.stage_owned_resume(other,token,outer)
    assert not jobs.release_owned_resume(other,token,outer)
    assert jobs.prepare_owned_resume(owner,token,outer)
    assert jobs.stage_owned_resume(owner,token,outer)
    foreign.set()
    assert not jobs.release_owned_resume(owner,token,foreign)
    assert not jobs.release_owned_resume(owner,token,outer)
    outer.set()
    assert jobs.release_owned_resume(owner,token,outer)


def test_early_observed_opening_and_clear_cannot_recover_attempt(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    token=jobs.claim_owned(owner,outer)
    assert jobs.prepare_owned_resume(owner,token,outer)
    outer.set()
    assert not jobs.stage_owned_resume(owner,token,outer)
    assert not jobs.release_owned_resume(owner,token,outer)
    outer.clear()
    assert not jobs.prepare_owned_resume(owner,token,outer)
    assert not jobs.stage_owned_resume(owner,token,outer)
    assert not jobs.staged_owned_resume_ready(owner,token,outer)
    outer.set()
    assert not jobs.release_owned_resume(owner,token,outer) and not jobs.accepting()


def test_staged_observed_open_clear_cycle_is_not_second_release(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    token=jobs.claim_owned(owner,outer)
    assert jobs.prepare_owned_resume(owner,token,outer)
    assert jobs.stage_owned_resume(owner,token,outer)
    outer.set()
    assert not jobs.staged_owned_resume_ready(owner,token,outer)
    outer.clear()
    assert not jobs.staged_owned_resume_ready(owner,token,outer)
    outer.set()
    assert not jobs.release_owned_resume(owner,token,outer)
    assert not jobs.accepting()


def test_used_event_and_stale_generation_cannot_be_reclaimed(app):
    jobs=UiJobs()
    owner=object()
    first=threading.Event()
    prior=jobs.claim_owned(owner,first)
    assert jobs.prepare_owned_resume(owner,prior,first)
    assert jobs.stage_owned_resume(owner,prior,first)
    first.set()
    assert jobs.release_owned_resume(owner,prior,first)
    first.clear()
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(owner,first)
    second=threading.Event()
    token=jobs.claim_owned(owner,second)
    assert token is not prior
    assert not jobs.prepare_owned_resume(owner,prior,second)
    assert not jobs.release_owned_resume(owner,prior,first)
    assert jobs.prepare_owned_resume(owner,token,second)
    assert jobs.stage_owned_resume(owner,token,second)
    second.set()
    assert jobs.release_owned_resume(owner,token,second)


def test_terminal_callback_runs_as_owned_work_not_replay_or_drain(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    tokens=[]
    statuses=[]
    followed=[]
    def terminal(result,error):
        token=jobs.claim_owned(owner,outer)
        tokens.append(token)
        statuses.append((jobs.busy(),jobs.owned_drained(owner,token,outer)))
        with pytest.raises(AdmissionClosed):
            jobs.start(lambda:followed.append("unexpected"),on_done=lambda *_:None)
    worker=jobs.start(lambda:"fixture",on_done=terminal)
    worker.join(timeout=3)
    pump(app,lambda:bool(tokens))
    token=tokens[0]
    assert statuses==[(True,False)] and followed==[]
    pump(app,lambda:jobs.owned_drained(owner,token,outer))
    assert jobs.prepare_owned_resume(owner,token,outer)
    assert jobs.stage_owned_resume(owner,token,outer)
    outer.set()
    assert jobs.release_owned_resume(owner,token,outer)


def test_callback_fault_after_staged_blocks_release_even_outer_open(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    gate=threading.Event()
    seen=[]
    def broken(*_):
        seen.append(True)
        raise ValueError("fixture completion fault")
    worker=jobs.start(lambda:gate.wait(3),on_done=broken)
    try:
        token=jobs.claim_owned(owner,outer)
        assert jobs.prepare_owned_resume(owner,token,outer)
        assert jobs.stage_owned_resume(owner,token,outer)
        gate.set();worker.join(timeout=3)
        pump(app,lambda:bool(seen))
        assert not jobs.staged_owned_resume_ready(owner,token,outer)
        outer.set()
        assert not jobs.release_owned_resume(owner,token,outer)
        assert not jobs.accepting()
    finally:
        gate.set();worker.join(timeout=3)


def test_invalid_or_already_open_event_refused_before_claim(app):
    jobs=UiJobs()
    owner=object()
    outer=threading.Event()
    outer.set()
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(owner,outer)
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(owner,object())
    class Imposter(threading.Event):
        pass
    with pytest.raises(AdmissionClosed):
        jobs.claim_owned(owner,Imposter())
    assert jobs.accepting()
