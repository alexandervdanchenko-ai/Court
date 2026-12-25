"""Synthetic acceptance of the first shared GUI-owner callsites, no real court/DB."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from courtmon import ui_batch, ui_case_dialog
from courtmon.ui_jobs import AdmissionClosed, application_jobs


@pytest.fixture
def owner():
    app = QApplication.instance() or QApplication([])
    jobs = application_jobs()
    assert not jobs.busy()
    yield app, jobs
    assert not jobs.busy()


def wait_gui(app, pred):
    end = time.monotonic() + 3
    while not pred() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert pred()


def test_shared_registry_and_batch_terminal_ownership(owner, monkeypatch):
    app, jobs = owner
    assert application_jobs() is jobs
    conn = Mock()
    monkeypatch.setattr(ui_batch, "Database", lambda _: SimpleNamespace(conn=conn))
    entered = threading.Event()
    release = threading.Event()
    results = []

    def add(db, items, defaults, *, progress, stop):
        assert not stop()
        entered.set()
        assert release.wait(3)
        assert stop()
        return [("fixture", "result", "", "", None)]

    monkeypatch.setattr(ui_batch.batch, "add_many", add)
    worker = ui_batch._Worker()
    worker.finished.connect(lambda rows: results.append((rows, jobs.busy())))
    thread = worker.start([{"url":"fixture"}], {})
    try:
        assert entered.wait(3)
        token = jobs.begin()
        with pytest.raises(AdmissionClosed):
            worker.start([], {})
        assert not jobs.drained(token)
        worker.stop()
        release.set()
        thread.join(timeout=3)
        assert not thread.is_alive()
        conn.close.assert_called_once()
        assert results == [] and not jobs.drained(token)
        wait_gui(app, lambda: jobs.drained(token))
        assert results == [([("fixture", "result", "", "", None)], True)]
        assert jobs.resume(token)
    finally:
        release.set()
        thread.join(timeout=3)


def test_batch_error_closes_connection_and_reports_not_success(owner, monkeypatch):
    app, jobs = owner
    conn = Mock()
    monkeypatch.setattr(ui_batch, "Database", lambda _: SimpleNamespace(conn=conn))
    def fail(*a, **k):
        raise ValueError("fixture failure")
    monkeypatch.setattr(ui_batch.batch, "add_many", fail)
    worker = ui_batch._Worker()
    received = []
    worker.finished.connect(lambda *_: received.append("success"))
    worker.failed.connect(lambda message: received.append((message, jobs.busy())))
    thread = worker.start([], {})
    thread.join(timeout=3)
    assert not thread.is_alive()
    wait_gui(app, lambda: not jobs.busy())
    assert received == [("fixture failure", True)]
    conn.close.assert_called_once()


def test_batch_dialog_rejected_resets_controls_and_keeps_links(owner, monkeypatch):
    app, jobs = owner
    monkeypatch.setattr(ui_batch.batch, "add_many", Mock(side_effect=AssertionError("not admitted")))
    dialog = ui_batch.BatchDialog()
    try:
        text = "https://example.invalid/fixture"
        dialog.text.setPlainText(text)
        monkeypatch.setattr(ui_batch.batch, "parse_lines", lambda _: [{"url": text}])
        token = jobs.begin()
        dialog.run()
        assert dialog.go.isEnabled() and dialog.close_btn.isEnabled()
        assert not dialog.stop_btn.isEnabled()
        assert "недоступна" in dialog.state.text()
        assert dialog.text.toPlainText() == text
        assert jobs.drained(token)
        ui_batch.batch.add_many.assert_not_called()
        assert jobs.resume(token)
    finally:
        dialog.close()
        dialog.deleteLater()
        app.processEvents()


def test_fetcher_result_is_terminal_and_admission_denies_network(owner, monkeypatch):
    app, jobs = owner
    from courtmon import highcourts, mosgorsud, sudrf
    fake = SimpleNamespace(number="fixture")
    monkeypatch.setattr(highcourts, "is_supported", lambda _: False)
    monkeypatch.setattr(mosgorsud, "is_card_url", lambda _: True)
    monkeypatch.setattr(sudrf, "Session", lambda: SimpleNamespace())
    get = Mock(return_value=fake)
    monkeypatch.setattr(mosgorsud, "fetch_card", get)
    worker = ui_case_dialog._Fetcher()
    seen = []
    worker.done.connect(lambda card, err: seen.append((card, err, jobs.busy())))
    thread = worker.run("https://example.invalid/fixture", None, "", "")
    thread.join(timeout=3)
    assert not thread.is_alive()
    token = jobs.begin()
    assert seen == [] and not jobs.drained(token)
    with pytest.raises(AdmissionClosed):
        worker.run("https://example.invalid/fixture", None, "", "")
    wait_gui(app, lambda: jobs.drained(token))
    assert seen == [(fake, "", True)]
    assert get.call_count == 1
    assert jobs.resume(token)


def test_kad_worker_completion(owner, monkeypatch):
    app, jobs = owner
    from courtmon.kad_search import CaseSearchResult
    result = CaseSearchResult("manual_required")
    monkeypatch.setattr(ui_case_dialog, "run_owned_search", lambda _: result)
    parent = QDialog()
    worker = ui_case_dialog._KadSearchWorker(parent)
    received = []
    ticket = object()
    worker.done.connect(lambda t, r: received.append((t, r, jobs.busy())))
    thread = worker.run(ticket)
    thread.join(timeout=3)
    assert not thread.is_alive()
    wait_gui(app, lambda: not jobs.busy())
    assert received == [(ticket, result, True)]
    # Only the standalone synthetic dialog is destroyed; no user UI.
    parent.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not jobs.busy()


def test_kad_admission_denial_cancels_only_pending_ticket(owner):
    _, jobs = owner
    controller = Mock()
    controller.begin.return_value = object()
    button = Mock()
    hint = Mock()
    worker = ui_case_dialog._KadSearchWorker()
    form = SimpleNamespace(kad_controller=controller, number=Mock(), kad_search_btn=button,
                           hint=hint, kad_worker=worker)
    form.number.text.return_value = "fixture"
    token=jobs.begin()
    ui_case_dialog.CaseDialog._kad_find(form)
    controller.cancel.assert_called_once()
    button.setEnabled.assert_called_with(True)
    assert "недоступен" in hint.setText.call_args.args[0]
    assert jobs.drained(token) and jobs.resume(token)


def test_kad_destroyed_dialog_waits_for_worker_without_result(owner, monkeypatch):
    app, jobs = owner
    from courtmon.kad_search import CaseSearchResult
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    entered=threading.Event()
    release=threading.Event()
    def work(_):
        entered.set()
        assert release.wait(3)
        return CaseSearchResult("manual_required")
    monkeypatch.setattr(ui_case_dialog,"run_owned_search",work)
    parent=QDialog()
    worker=ui_case_dialog._KadSearchWorker(parent)
    received=[]
    worker.done.connect(lambda *args: received.append(args))
    thread=worker.run(object())
    try:
        assert entered.wait(3)
        token=jobs.begin()
        parent.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
        assert not isValid(worker)
        assert not jobs.drained(token)
        release.set()
        thread.join(timeout=3)
        assert not thread.is_alive()
        wait_gui(app,lambda:jobs.drained(token))
        assert not received
        assert jobs.resume(token)
    finally:
        release.set()
        thread.join(timeout=3)
