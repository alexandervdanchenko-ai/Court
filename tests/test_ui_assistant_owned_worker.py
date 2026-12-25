"""Synthetic assistant ownership: real consent contract, fake AI and database."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from courtmon import db, ui_assistant as U
from courtmon.ui_jobs import application_jobs


@pytest.fixture
def fixture(monkeypatch):
    app = QApplication.instance() or QApplication([])
    jobs = application_jobs()
    assert not jobs.busy()
    cfg = {"provider":"fixture","base":"https://example.invalid/v1","model":"fixture",
           "web":False,"proxy":"","key":"synthetic-key","port":None,"context":None}
    monkeypatch.setattr(U.ai, "settings", lambda _: dict(cfg))
    monkeypatch.setattr(U.ai, "Conversation", lambda *args: SimpleNamespace(messages=[], usage={}))
    monkeypatch.setattr(U.A, "tools", lambda _: [])
    monkeypatch.setattr(U.A, "system_prompt", lambda *_: "fixture")
    connection = Mock()
    database = Mock(return_value=SimpleNamespace(conn=connection))
    monkeypatch.setattr(db, "Database", database)
    question = Mock(return_value=QMessageBox.Yes)
    monkeypatch.setattr(U.QMessageBox, "question", question)
    form = SimpleNamespace(db=object(), busy=False, conv=None, session=SimpleNamespace(undo=[]),
                           input=Mock(), send=Mock(), state=Mock(), worker=U._Worker(),
                           _append=Mock(), _current_case=lambda: None,
                           _update_undo=Mock(), _refresh_main=Mock(), last="")
    form.input.toPlainText.return_value="fixture request"
    done=[]
    def terminal(text,error):
        done.append((text,error,jobs.busy()))
        U.AssistantWindow._done(form,text,error)
    form.worker.done.connect(terminal)
    yield app,jobs,cfg,form,database,connection,question,done
    assert not jobs.busy()


def pump(app, predicate):
    until=time.monotonic()+3
    while not predicate() and time.monotonic()<until:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_explicit_external_refusal_starts_no_worker(fixture,monkeypatch):
    _,jobs,_,form,database,_,question,done=fixture
    question.return_value=QMessageBox.No
    run=Mock(side_effect=AssertionError("not authorized"))
    monkeypatch.setattr(U.A,"run_turn",run)
    U.AssistantWindow.ask(form)
    question.assert_called_once()
    run.assert_not_called();database.assert_not_called()
    form.input.clear.assert_not_called();form._append.assert_not_called()
    assert not form.busy and not jobs.busy() and done==[]


def test_admission_denial_preserves_input_history_and_existing_grant(fixture,monkeypatch):
    _,jobs,_,form,database,_,question,done=fixture
    old_conv=SimpleNamespace(messages=[{"role":"assistant","content":"fixture"}],usage={})
    form.conv=old_conv
    prior=object()
    form._provider_grant=prior
    run=Mock(side_effect=AssertionError("not admitted"))
    monkeypatch.setattr(U.A,"run_turn",run)
    token=jobs.begin()
    try:
        U.AssistantWindow.ask(form)
        question.assert_called_once()
        run.assert_not_called();database.assert_not_called()
        assert form.conv is old_conv and form._provider_grant is prior and not form.busy
        form.input.clear.assert_not_called();form._append.assert_not_called()
        assert "недоступен" in form.state.setText.call_args.args[0]
        assert jobs.drained(token) and not done
    finally:
        assert jobs.resume(token)


def test_confirmed_turn_remains_owned_through_terminal_handler(fixture,monkeypatch):
    app,jobs,cfg,form,database,connection,question,done=fixture
    entered=threading.Event()
    release=threading.Event()
    grants=[]
    def run(conv,tools,tdb,text,progress):
        grants.append(U.P.require(cfg))
        entered.set()
        assert text=="fixture request"
        assert release.wait(3)
        return "fixture answer"
    monkeypatch.setattr(U.A,"run_turn",run)
    U.AssistantWindow.ask(form)
    try:
        assert entered.wait(3)
        question.assert_called_once()
        assert form.busy and jobs.busy()
        assert grants==[form._provider_grant]
        form.input.clear.assert_called_once()
        token=jobs.begin()
        assert not jobs.drained(token)
        release.set()
        pump(app,lambda:jobs.drained(token))
        assert done==[("fixture answer","",True)]
        connection.close.assert_called_once()
        assert not form.busy and form.last=="fixture answer"
        assert form.send.setEnabled.call_args.args==(True,)
        assert jobs.resume(token)
    finally:
        release.set()


def test_changed_settings_after_grant_block_ai_and_deliver_error(fixture,monkeypatch):
    app,jobs,cfg,form,database,connection,question,done=fixture
    changed=dict(cfg,model="changed-after-consent")
    first=form.db
    monkeypatch.setattr(U.ai,"settings",lambda d: dict(cfg if d is first else changed))
    run=Mock(side_effect=AssertionError("stale grant"))
    monkeypatch.setattr(U.A,"run_turn",run)
    U.AssistantWindow.ask(form)
    pump(app,lambda:not jobs.busy())
    run.assert_not_called()
    connection.close.assert_called_once()
    assert len(done)==1 and done[0][0]=="" and done[0][1] and done[0][2]
    assert not form.busy


def test_worker_failure_is_terminal_and_closes_database(fixture,monkeypatch):
    app,jobs,cfg,form,_,connection,_,done=fixture
    def run(*_):
        assert U.P.require(cfg)
        raise ValueError("fixture failure")
    monkeypatch.setattr(U.A,"run_turn",run)
    U.AssistantWindow.ask(form)
    pump(app,lambda:not jobs.busy())
    assert done==[("","fixture failure",True)]
    assert not form.busy
    connection.close.assert_called_once()


def test_undo_not_allowed_while_worker_owns_turn(fixture):
    _,_,_,form,_,_,question,_=fixture
    form.busy=True
    form.session.undo=["fixture"]
    form.session.revert=Mock()
    U.AssistantWindow.revert(form)
    question.assert_not_called()
    form.session.revert.assert_not_called()
