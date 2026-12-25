"""Offscreen synthetic acceptance for GUI worker admission (no DB/network)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from courtmon.ui_jobs import AdmissionClosed, UiJobs


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def pump(app, predicate):
    until = time.monotonic() + 3
    while not predicate() and time.monotonic() < until:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_generation_duplicate_cancel_resume_and_stale(app):
    jobs = UiJobs()
    assert not jobs.busy()
    assert not jobs.drained(None)
    first = jobs.begin()
    assert jobs.begin() is first and jobs.drained(first)
    called = []
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda: called.append("started"), on_done=lambda *_: None)
    assert called == []
    assert jobs.cancel(first)
    second = jobs.begin()
    assert second is not first
    assert not jobs.resume(first) and not jobs.drained(first)
    assert jobs.drained(second) and jobs.resume(second)
    assert not jobs.drained(second)


def test_running_and_queued_completion_are_owned(app):
    jobs = UiJobs()
    go = threading.Event()
    entered = threading.Event()
    callbacks = []

    def work():
        entered.set()
        assert go.wait(3)
        return 42

    def done(result, error):
        callbacks.append((result, error, jobs.busy(), jobs.drained(token)))
        with pytest.raises(AdmissionClosed):
            jobs.start(lambda: None, on_done=lambda *_: None)

    worker = jobs.start(work, on_done=done)
    try:
        assert entered.wait(3)
        token = jobs.begin()
        assert jobs.busy() and not jobs.drained(token)
        go.set()
        worker.join(timeout=3)
        assert not worker.is_alive()
        # Even after Python work ended, queued GUI completion is still owned.
        assert callbacks == [] and jobs.busy() and not jobs.drained(token)
        pump(app, lambda: jobs.drained(token))
        assert callbacks == [(42, None, True, False)]
    finally:
        go.set()
        worker.join(timeout=3)


def test_worker_error_callback_is_delivered_before_drain(app):
    jobs = UiJobs()
    got = []

    def work():
        raise ValueError("synthetic")

    thread = jobs.start(work, on_done=lambda result, error: got.append(
        (result, type(error), jobs.busy())))
    thread.join(timeout=3)
    assert not thread.is_alive()
    token = jobs.begin()
    assert not jobs.drained(token)
    pump(app, lambda: jobs.drained(token))
    assert got == [(None, ValueError, True)]


def test_resume_preserves_old_ticket_and_allows_new_work(app):
    jobs = UiJobs()
    go = threading.Event()
    old = jobs.start(lambda: go.wait(3), on_done=lambda *_: None)
    try:
        first = jobs.begin()
        assert not jobs.drained(first) and jobs.resume(first)
        new = jobs.start(lambda: 1, on_done=lambda *_: None)
        new.join(timeout=3)
        assert not new.is_alive()
        second = jobs.begin()
        assert not jobs.drained(second)
        go.set()
        old.join(timeout=3)
        assert not old.is_alive()
        pump(app, lambda: jobs.drained(second))
        assert not jobs.drained(first)
    finally:
        go.set()
        old.join(timeout=3)


def test_wrong_thread_has_no_admission_or_idle_claim(app):
    jobs = UiJobs()
    token = jobs.begin()
    decisions = []

    def wrong():
        decisions.extend([jobs.busy(), jobs.drained(token), jobs.resume(token)])
        for action in (jobs.begin, lambda: jobs.start(lambda: None, on_done=lambda *_: None)):
            try:
                action()
            except AdmissionClosed:
                decisions.append("closed")

    worker = threading.Thread(target=wrong)
    worker.start()
    worker.join(timeout=3)
    assert decisions == [True, False, False, "closed", "closed"]
    assert jobs.drained(token)


def test_callback_failure_remains_unknown_after_resume(app):
    jobs = UiJobs()
    seen = []

    def broken(*_):
        seen.append(True)
        raise RuntimeError("synthetic terminal callback failure")

    thread = jobs.start(lambda: 1, on_done=broken)
    thread.join(timeout=3)
    assert not thread.is_alive()
    first = jobs.begin()
    pump(app, lambda: bool(seen))
    assert jobs.busy() and not jobs.drained(first)
    assert jobs.resume(first)
    with pytest.raises(AdmissionClosed):
        jobs.start(lambda: None, on_done=lambda *_: None)
    assert not jobs.drained(jobs.begin())


def test_duplicate_terminal_delivery_is_one_shot(app):
    jobs = UiJobs()
    got = []
    go = threading.Event()
    thread = jobs.start(lambda: go.wait(3), on_done=lambda *args: got.append(args))
    ticket = next(iter(jobs._active))
    try:
        token = jobs.begin()
        go.set()
        thread.join(timeout=3)
        assert not thread.is_alive()
        ticket.finished.emit("duplicate", None)
        pump(app, lambda: jobs.drained(token))
        assert len(got) == 1
        app.processEvents()
        assert len(got) == 1
    finally:
        go.set()
        thread.join(timeout=3)


def test_thread_start_failure_does_not_certify_drain(app, monkeypatch):
    jobs = UiJobs()

    class FailedThread:
        def __init__(self, **_):
            pass

        def start(self):
            raise RuntimeError("synthetic start failure")

    monkeypatch.setattr("courtmon.ui_jobs.threading.Thread", FailedThread)
    with pytest.raises(RuntimeError, match="synthetic start"):
        jobs.start(lambda: None, on_done=lambda *_: None)
    assert jobs.busy() and not jobs.drained(jobs.begin())
