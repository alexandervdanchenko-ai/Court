"""Actual Qt queued ticket handoff with synthetic Service and Web."""
import threading
import time
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Qt, QThread
from PySide6.QtWidgets import QApplication

from courtmon import service as S, web
from test_personal_service_exit_admission import Harness


class TransferHarness(S.Service):
    def __init__(self):
        QObject.__init__(self)
        Harness.__init__(self)
        self.web=web.WebServer(self)
        self._web_check_ticket.connect(self._deliver_web_check_ticket, Qt.QueuedConnection)
        self.web_check.connect(self._deliver_legacy_web_check, Qt.QueuedConnection)
        self.run_check=Mock(return_value=True)
        self._task_report=Mock()
        self.statuses=[]
        self.status.connect(self.statuses.append)

    def busy(self):
        return False


@pytest.fixture
def h():
    app=QApplication.instance() or QApplication([])
    svc=TransferHarness()
    yield svc
    app.processEvents()
    assert svc._pools["long"].shutdown()


def pump(predicate):
    app=QApplication.instance()
    deadline=time.monotonic()+2
    while not predicate() and time.monotonic()<deadline:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def request_from_worker(h,ids):
    result=[]
    thread=threading.Thread(target=lambda:result.append(h.web.run_check(ids,"synthetic")))
    thread.start();thread.join(2)
    assert not thread.is_alive()
    return result


def test_real_web_ack_and_gui_thread_queued_transfer_once(h):
    thread_seen=[]
    h.run_check.side_effect=lambda *a,**k:thread_seen.append(QThread.currentThread()) or True
    ids=[101,102]
    assert request_from_worker(h,ids)==[True]
    pending=h._service_web_pending
    assert pending is not None and pending["ids"]==(101,102)
    ticket=pending["ticket"]
    assert not h.web._admission.has_owner("service-check-transfer")
    ids.append(103)
    h.run_check.assert_not_called()
    pump(lambda:h._service_web_pending is None)
    h.run_check.assert_called_once_with([101,102],source="synthetic")
    assert thread_seen==[h.thread()]
    h._deliver_web_check_ticket(ticket)
    h.run_check.assert_called_once()
    assert h.queue_web_check(ticket,(101,),"synthetic") is None


def test_accepted_queue_is_owned_during_freeze_and_replayed_once(h):
    assert request_from_worker(h,[1])==[True]
    ticket=h._service_web_pending["ticket"]
    assert h.begin_service_exit_admission()
    assert not h.service_exit_admission_drained()
    pump(lambda:h._service_web_pending["state"]=="parked")
    h._deliver_web_check_ticket(ticket)
    assert len(h._service_exit_deferred)==1
    assert not h.service_exit_admission_drained()
    h.run_check.assert_not_called()
    assert h.cancel_service_exit_admission()
    h.run_check.assert_called_once_with([1],source="synthetic")
    assert h._service_web_pending is None
    h._deliver_web_check_ticket(ticket)
    h.run_check.assert_called_once()


def test_outer_master_replay_only_after_local_release(h):
    assert request_from_worker(h,[2])==[True]
    owner=object();outer=threading.Event()
    token=h.claim_owned_service_exit(owner,outer)
    assert token
    pump(lambda:h._service_web_pending["state"]=="parked")
    assert not h.owned_service_exit_drained(owner,token,outer)
    assert h.stage_owned_service_resume(owner,token,outer)
    assert h.staged_owned_service_resume_ready(owner,token,outer)
    outer.set()
    h.run_check.assert_not_called()
    assert h.release_owned_service_resume(owner,token,outer)
    h.run_check.assert_called_once_with([2],source="synthetic")
    assert h._service_web_pending is None


def test_frozen_refusal_and_distinct_source_ticket_spoof(h):
    assert h.begin_service_exit_admission()
    assert request_from_worker(h,[3])==[False]
    assert h._service_web_pending is None
    assert not h.web._admission.has_owner("service-check-transfer")
    assert h.cancel_service_exit_admission()
    assert h.queue_web_check(object(),(3,),"synthetic") is False
    other=web.WebServer(h)
    fake=other._admission.reserve("service-check-transfer")
    assert h.queue_web_check(fake,(3,),"synthetic") is False
    h._deliver_web_check_ticket(fake)
    h.run_check.assert_not_called()


def test_duplicate_ticket_and_competing_transfer_never_dispatch_twice(h):
    ticket=h.web._admission.reserve("service-check-transfer")
    assert h.queue_web_check(ticket,(4,),"synthetic") is ticket
    assert h.queue_web_check(ticket,(4,),"synthetic") is None
    competing=h.web._admission.reserve("service-check-transfer")
    assert h.queue_web_check(competing,(5,),"synthetic") is False
    h.web._admission._release(competing)
    h.web._admission._release(ticket)
    pump(lambda:h._service_web_pending is None)
    h.run_check.assert_called_once_with([4],source="synthetic")


def test_scheduling_exception_retains_both_owners_and_blocks_retry(h,monkeypatch):
    def uncertain(ticket):
        # Qt can have accepted the post before the caller observes failure.
        h._web_check_ticket.emit(ticket)
        raise RuntimeError("synthetic scheduling ambiguity")
    monkeypatch.setattr(h,"_schedule_web_check_ticket",uncertain)
    with pytest.raises(ValueError):
        h.web.run_check([6],"synthetic")
    assert h.web._admission.has_owner("service-check-transfer")
    pending=h._service_web_pending
    assert pending["state"]=="unknown"
    assert h._service_exit_unknown
    with pytest.raises(ValueError):
        h.web.run_check([6],"synthetic")
    QApplication.instance().processEvents()
    h.run_check.assert_not_called()
    assert h._service_web_pending is pending


def test_terminal_refusal_is_visible_not_silent_success_or_retry(h):
    h.run_check.return_value=False
    assert request_from_worker(h,[7])==[True]
    pump(lambda:h._service_web_pending is None)
    h.run_check.assert_called_once_with([7],source="synthetic")
    assert h.statuses and "не принята" in h.statuses[-1]
    h._task_report.assert_called_once()
    assert not h._service_exit_unknown


@pytest.mark.parametrize("outcome",[None,RuntimeError("synthetic partial failure")])
def test_unknown_dispatch_retains_exact_owner_without_retry(h,outcome):
    if isinstance(outcome,Exception):h.run_check.side_effect=outcome
    else:h.run_check.return_value=outcome
    assert request_from_worker(h,[8])==[True]
    pending=h._service_web_pending;ticket=pending["ticket"]
    pump(lambda:pending["state"]=="unknown")
    assert h._service_exit_unknown and h._service_web_pending is pending
    h._deliver_web_check_ticket(ticket)
    h.run_check.assert_called_once()
    assert h.statuses
    assert request_from_worker(h,[9])==[False]


def test_legacy_signal_while_frozen_cannot_dispatch(h):
    assert h.begin_service_exit_admission()
    h.web_check.emit([10],"legacy")
    QApplication.instance().processEvents()
    h.run_check.assert_not_called()
    assert h.cancel_service_exit_admission()
    h.web_check.emit([10],"legacy")
    pump(lambda:h.run_check.call_count==1)
    h.run_check.assert_called_once_with([10],source="legacy")
