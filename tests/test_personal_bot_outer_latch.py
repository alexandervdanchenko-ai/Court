"""Synthetic Service-owned Event latch; no real Telegram, DB or socket."""
import threading

import pytest

from courtmon.tg_api import TgError
from test_personal_bot_exit_admission import make,until


def test_owned_pause_refuses_legacy_resume_and_foreign_latch(monkeypatch):
    b,api,_=make(monkeypatch)
    latch,foreign=threading.Event(),threading.Event()
    assert not b.stage_resume_admission(latch)
    assert b.pause_admission(latch)
    assert b.pause_admission(latch)
    assert not b.pause_admission(foreign)
    assert not b.pause_admission()
    assert not b.resume_admission()
    assert not b.stage_resume_admission(foreign)
    assert not b.staged_resume_ready(foreign)
    assert not b.release_staged_resume(foreign)
    assert b.stage_resume_admission(latch)
    assert b.staged_resume_ready(latch)
    assert b.activity_drained()
    assert not b.release_staged_resume(latch)  # outer still closed
    assert not b._enter()
    b.send_report(1,1);b.run_check(1,[1]);b.add_batch(1,[])
    with pytest.raises(TgError):
        b.start()
    assert api.mock_calls==[]
    latch.set()
    assert b._enter()  # only exact outer commit authorizes the stage
    b._leave()
    assert not b.activity_drained()
    assert b.release_staged_resume(latch)
    assert not b.release_staged_resume(latch)
    assert b.pause_admission(foreign)
    assert not b.release_staged_resume(latch)
    assert not b._enter()
    b.stop()
    assert b.stopped()


def test_unknown_open_latch_and_independent_pause_cannot_be_taken(monkeypatch):
    b,api,_=make(monkeypatch)
    latch=threading.Event()
    latch.set()
    assert not b.pause_admission(latch)
    assert not b.pause_admission(object())
    assert b.pause_admission()
    closed=threading.Event()
    assert not b.pause_admission(closed)
    assert not b.stage_resume_admission(closed)
    assert not b._enter()
    assert b.resume_admission()
    assert b._enter()
    b._leave()
    assert api.mock_calls==[]


def test_abort_staged_does_not_open_even_if_event_is_set_without_readiness(monkeypatch):
    b,api,_=make(monkeypatch)
    latch=threading.Event()
    assert b.pause_admission(latch)
    assert b.stage_resume_admission(latch)
    assert b.abort_staged_resume(latch)
    assert not b.staged_resume_ready(latch)
    assert not b._enter()
    latch.set()  # invalid outer release; unready inner stays closed
    assert not b.release_staged_resume(latch)
    assert not b.resume_admission()
    assert not b._enter()
    assert api.mock_calls==[]
    b.stop()
    assert b.stopped()


def test_stop_after_stage_never_restarts_or_certifies_ready(monkeypatch):
    b,api,_=make(monkeypatch)
    latch=threading.Event()
    assert b.pause_admission(latch)
    assert b.stage_resume_admission(latch)
    b.stop()
    assert not b.staged_resume_ready(latch)
    assert not b.resume_admission()
    latch.set()  # simulated stale final notification, cannot reverse terminal stop
    assert b.release_staged_resume(latch)
    assert not b._enter()
    with pytest.raises(TgError):
        b.start()
    assert api.mock_calls==[] and b.stopped()


def test_inflight_poll_parked_until_single_outer_release_same_poller(monkeypatch):
    b,api,dbs=make(monkeypatch)
    latch=threading.Event()
    entered,return_poll=threading.Event(),threading.Event()
    seen,offsets=[],[]
    def updates(offset,timeout):
        offsets.append(offset)
        if len(offsets)==1:
            entered.set()
            assert return_poll.wait(3)
            return [{"update_id":10},{"update_id":11}]
        b.stop()
        return []
    api.updates.side_effect=updates
    b.handle=lambda u:seen.append(u["update_id"])
    b.start()
    try:
        assert entered.wait(3)
        thread=b.thread
        assert b.pause_admission(latch)
        assert not b.activity_drained()
        assert b.stage_resume_admission(latch)
        assert b.staged_resume_ready(latch)
        return_poll.set()
        until(b.activity_drained)
        assert not b.stopped() and thread.is_alive()
        assert seen==[] and offsets==[None]
        # No separately released Bot. The final Event alone permits dispatch.
        latch.set()
        until(b.stopped)
        assert b.thread is thread and seen==[10,11] and offsets==[None,12]
        assert all(db.conn.closed for db in dbs)
        assert b.release_staged_resume(latch)
        assert not b.resume_admission()  # terminal status not reversed
    finally:
        return_poll.set()
        b.stop()
        b.thread.join(3)
