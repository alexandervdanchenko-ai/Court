"""Case AI dialog ownership: synthetic messages and files, no real AI/DB."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QLabel,QMessageBox,QPushButton

from courtmon import ui_ai as U
from courtmon.ui_jobs import application_jobs


@pytest.fixture
def fixture(monkeypatch):
    app=QApplication.instance() or QApplication([])
    jobs=application_jobs()
    assert jobs.accepting() and not jobs.busy()
    cfg={"provider":"fixture","base":"https://example.invalid/v1","model":"fixture","context":100000,
         "web":False,"proxy":"","key":"synthetic-key","port":None}
    monkeypatch.setattr(U.ai,"settings",lambda _:dict(cfg))
    connection=Mock()
    fake_db=SimpleNamespace(conn=connection)
    maker=Mock(return_value=fake_db)
    monkeypatch.setattr(U,"Database",maker)
    context=Mock(return_value=("fixture context",["fixture selected"],[]))
    monkeypatch.setattr(U.casefiles,"build_context",context)
    question=Mock(return_value=QMessageBox.Yes)
    monkeypatch.setattr(U.QMessageBox,"question",question)
    chat=Mock(return_value=("fixture answer",{"prompt_tokens":2,"completion_tokens":3}))
    monkeypatch.setattr(U.ai,"chat",chat)
    chosen=Mock();chosen.data.return_value="fixture-selected.txt";chosen.checkState.return_value=Qt.Checked
    unchosen=Mock();unchosen.data.return_value="fixture-excluded.txt";unchosen.checkState.return_value=Qt.Unchecked
    files=Mock();files.count.return_value=2;files.item.side_effect=lambda i:[chosen,unchosen][i]
    task=Mock();task.toPlainText.return_value="fixture task"
    extra=Mock();extra.toPlainText.return_value="fixture extra"
    form=SimpleNamespace(db=object(),c={"id":123},files=files,task_text=task,extra=extra,
                         go=QPushButton(),info=QLabel(),result=Mock(),runner=U._Runner(),
                         _rep=lambda:"fixture representative")
    seen=[]
    def terminal(text,error,usage):
        seen.append((text,error,usage,jobs.busy()))
        U.AIDialog._done(form,text,error,usage)
    form.runner.done.connect(terminal)
    yield app,jobs,cfg,form,context,question,maker,connection,chat,seen
    assert jobs.accepting() and not jobs.busy()


def pump(app,predicate):
    end=time.monotonic()+3
    while not predicate() and time.monotonic()<end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_initial_admission_denial_reads_no_materials_or_ai(fixture):
    _,jobs,_,f,context,question,maker,_,chat,seen=fixture
    token=jobs.begin()
    try:
        U.AIDialog.run(f)
        question.assert_not_called();maker.assert_not_called()
        context.assert_not_called();chat.assert_not_called()
        assert "не отправлены" in f.info.text() and f.go.isEnabled()
        assert jobs.drained(token) and not seen
    finally:
        jobs.resume(token)


def test_user_refuses_external_transfer_no_material_reads(fixture):
    _,jobs,_,f,context,question,maker,_,chat,seen=fixture
    question.return_value=QMessageBox.No
    U.AIDialog.run(f)
    question.assert_called_once();maker.assert_not_called()
    context.assert_not_called();chat.assert_not_called()
    assert f.go.isEnabled() and not jobs.busy() and not seen


def test_modal_recheck_before_context_collection(fixture):
    _,jobs,_,f,context,question,maker,_,chat,seen=fixture
    tokens=[]
    def confirm(*_):
        tokens.append(jobs.begin())
        return QMessageBox.Yes
    question.side_effect=confirm
    try:
        U.AIDialog.run(f)
        assert len(tokens)==1 and jobs.drained(tokens[0])
        maker.assert_not_called();context.assert_not_called();chat.assert_not_called()
        assert "не отправлены" in f.info.text() and f.go.isEnabled() and not seen
    finally:
        for t in tokens: jobs.resume(t)


def test_exact_selected_context_consent_and_terminal_ownership(fixture):
    app,jobs,cfg,f,context,question,maker,connection,chat,seen=fixture
    grants=[]
    def send(actual,messages):
        grants.append(U.P.require(actual))
        assert "fixture context" in messages[1]["content"]
        assert "fixture task" in messages[1]["content"]
        assert actual==cfg
        return "fixture answer",{"prompt_tokens":2,"completion_tokens":3}
    chat.side_effect=send
    U.AIDialog.run(f)
    token=jobs.begin()
    try:
        pump(app,lambda:jobs.drained(token))
        question.assert_called_once()
        assert context.call_args.args[1:]==(f.c,["fixture-selected.txt"],cfg["context"])
        assert len(grants)==1 and grants[0].scope=="case"
        chat.assert_called_once()
        assert maker.call_count==2 and connection.close.call_count==2
        assert len(seen)==1 and seen[0][0]=="fixture answer" and seen[0][3]
        f.result.setPlainText.assert_called_once_with("fixture answer")
        assert "Готово" in f.info.text() and f.go.isEnabled()
    finally:
        jobs.resume(token)


def test_gate_rejection_after_local_context_does_not_send(fixture):
    _,jobs,_,f,context,question,maker,connection,chat,seen=fixture
    tokens=[]
    def context_then_pause(*_):
        tokens.append(jobs.begin())
        return "fixture context",[],[]
    context.side_effect=context_then_pause
    try:
        U.AIDialog.run(f)
        question.assert_called_once()
        assert maker.call_count==1 and connection.close.call_count==1
        chat.assert_not_called()
        assert len(tokens)==1 and jobs.drained(tokens[0]) and not seen
        assert f.go.isEnabled() and "не отправлены" in f.info.text()
    finally:
        for t in tokens: jobs.resume(t)


def test_changed_provider_blocks_runner_before_external_chat(fixture,monkeypatch):
    app,jobs,cfg,f,context,question,maker,connection,chat,seen=fixture
    original=f.db
    changed=dict(cfg,model="changed-after-confirmation")
    monkeypatch.setattr(U.ai,"settings",lambda d:dict(cfg if d is original else changed))
    U.AIDialog.run(f)
    pump(app,lambda:not jobs.busy())
    chat.assert_not_called()
    assert maker.call_count==2 and connection.close.call_count==2
    assert len(seen)==1 and seen[0][0]=="" and seen[0][1] and seen[0][3]
    assert f.go.isEnabled() and "Ошибка:" in f.info.text()


def test_runner_error_closes_connection_and_does_not_replace_result(fixture):
    app,jobs,_,f,_,_,maker,connection,chat,seen=fixture
    chat.side_effect=ValueError("fixture failure")
    U.AIDialog.run(f)
    pump(app,lambda:not jobs.busy())
    assert len(seen)==1 and seen[0][0]=="" and seen[0][1]=="fixture failure" and seen[0][3]
    assert maker.call_count==2 and connection.close.call_count==2
    f.result.setPlainText.assert_not_called()
    assert f.go.isEnabled()
