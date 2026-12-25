"""GAS GUI ownership, synthetic only: no court, network, real DB or documents."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication,QMessageBox

from courtmon import db, ui_gas as U
from courtmon.ui_jobs import application_jobs


@pytest.fixture
def fixture(monkeypatch):
    app=QApplication.instance() or QApplication([])
    jobs=application_jobs()
    assert jobs.accepting() and not jobs.busy()
    calls={}
    for name,value in {
        "port_of":12345, "login_config":{"method":"fixture","password":""},
        "open_site":"вход выполнен", "fill_letter":["Поле"], "send_letter":{"message":"fixture confirmed"},
        "letter_length":3, "letter_docx":Path("fixture-made.docx"),
        "files_dir":Path("fixture-only"),"letter_short_text":"fixture short"}.items():
        mock=Mock(return_value=value)
        monkeypatch.setattr(U.gas,name,mock)
        calls[name]=mock
    local=SimpleNamespace(set_setting=Mock(),conn=Mock())
    maker=Mock(return_value=local)
    monkeypatch.setattr(db,"Database",maker)
    question=Mock(return_value=QMessageBox.Yes)
    monkeypatch.setattr(U.QMessageBox,"question",question)
    yield app,jobs,calls,local,maker,question
    assert jobs.accepting() and not jobs.busy()


def pump(app,predicate):
    end=time.monotonic()+3
    while not predicate() and time.monotonic()<end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def field(value,method):
    obj=Mock()
    getattr(obj,method).return_value=value
    return obj


def letter():
    f=SimpleNamespace(db=SimpleNamespace(path=Path("fixture.db"),set_setting=Mock()),
        court=field("fixture court","currentText"),subject=field("fixture subject","text"),
        text=field("fixture text","toPlainText"),files=field(0,"count"),
        region=field("fixture region","currentText"),r_email=field(True,"isChecked"),
        addr_actual=field(True,"isChecked"),auto_send=field(False,"isChecked"),
        go=Mock(),result=field("fixture","text"),_sigs=[],_auto_subject=Mock())
    f._confirm_send=lambda data,todo: U.LetterDialog._confirm_send(f,data,todo)
    return f


def test_run_denial_distinct_from_ordinary_worker_failure(fixture):
    app,jobs,*_=fixture
    fn=Mock(side_effect=ValueError("fixture failure"))
    done=Mock()
    rejected=Mock()
    token=jobs.begin()
    try:
        U._run(fn,done,rejected=rejected)
        rejected.assert_called_once_with(True)
        fn.assert_not_called();done.assert_not_called()
        assert jobs.drained(token)
    finally:
        jobs.resume(token)
    rejected.reset_mock()
    U._run(fn,done,rejected=rejected)
    pump(app,lambda:not jobs.busy())
    fn.assert_called_once()
    done.assert_called_once_with(None,"fixture failure")
    rejected.assert_not_called()


def test_link_denial_does_not_trigger_browser_fallback(fixture,monkeypatch):
    app,jobs,*_=fixture
    from courtmon import browser
    fallback=Mock()
    monkeypatch.setattr(browser,"open_url",fallback)
    open_gas=Mock(side_effect=ValueError("fixture"))
    monkeypatch.setattr(U,"_open_in_gas",open_gas)
    f=SimpleNamespace(db=object(),_sigs=[],_status=Mock())
    url=field(U.gas.EJ+"/fixture","toString")
    token=jobs.begin()
    try:
        U.GasTab._link(f,url)
        open_gas.assert_not_called();fallback.assert_not_called()
        assert jobs.drained(token)
    finally:
        jobs.resume(token)
    U.GasTab._link(f,url)
    pump(app,lambda:not jobs.busy())
    open_gas.assert_called_once()
    fallback.assert_called_once()


def test_fill_initial_denial_does_not_write_settings_files_or_form(fixture):
    _,jobs,calls,local,maker,question=fixture
    f=letter()
    token=jobs.begin()
    try:
        U.LetterDialog.fill(f)
        f.db.set_setting.assert_not_called()
        maker.assert_not_called();local.set_setting.assert_not_called()
        calls["letter_docx"].assert_not_called()
        calls["fill_letter"].assert_not_called();calls["send_letter"].assert_not_called()
        question.assert_not_called()
        assert jobs.drained(token)
    finally:
        jobs.resume(token)


def test_fill_long_text_modal_recheck_before_any_write(fixture):
    _,jobs,calls,local,maker,question=fixture
    f=letter()
    calls["letter_length"].return_value=U.gas.LETTER_MAX+1
    tokens=[]
    def confirm(*_):
        tokens.append(jobs.begin())
        return QMessageBox.Yes
    question.side_effect=confirm
    try:
        U.LetterDialog.fill(f)
        assert len(tokens)==1 and jobs.drained(tokens[0])
        assert f.go.setEnabled.call_args.args==(True,)
        f.db.set_setting.assert_not_called()
        maker.assert_not_called();local.set_setting.assert_not_called()
        calls["letter_docx"].assert_not_called();calls["fill_letter"].assert_not_called()
        calls["send_letter"].assert_not_called()
    finally:
        for t in tokens: jobs.resume(t)


def test_fill_admitted_writes_only_worker_connection_and_prepared_file(fixture):
    app,jobs,calls,local,maker,question=fixture
    f=letter()
    calls["letter_length"].return_value=U.gas.LETTER_MAX+1
    U.LetterDialog.fill(f)
    pump(app,lambda:not jobs.busy())
    question.assert_called_once()
    f.db.set_setting.assert_not_called()
    maker.assert_called_once_with(Path("fixture.db"))
    assert [c.args for c in local.set_setting.call_args_list]==[
        ("letter_address","addressActual"),("letter_auto_send","0")]
    local.conn.close.assert_called_once()
    calls["letter_docx"].assert_called_once()
    data=calls["fill_letter"].call_args.args[1]
    assert data["text"]=="fixture short" and data["files"]==["fixture-made.docx"]
    calls["send_letter"].assert_not_called()
    assert f.go.setEnabled.call_args.args==(True,)


def test_incomplete_or_declined_send_never_starts(fixture):
    _,jobs,calls,_,_,question=fixture
    f=letter()
    data={"court":"fixture","subject":"fixture","text":"fixture","response":"email","files":[]}
    U.LetterDialog._confirm_send(f,data,["fixture missing"])
    question.assert_not_called();calls["send_letter"].assert_not_called()
    question.return_value=QMessageBox.No
    U.LetterDialog._confirm_send(f,data,[])
    question.assert_called_once();calls["send_letter"].assert_not_called()
    assert not jobs.busy()


def test_send_modal_rechecks_fresh_gate_and_no_retry(fixture):
    _,jobs,calls,_,_,question=fixture
    f=letter()
    data={"court":"fixture","subject":"fixture","text":"fixture","response":"email","files":[]}
    tokens=[]
    def confirm(*_):
        tokens.append(jobs.begin())
        return QMessageBox.Yes
    question.side_effect=confirm
    try:
        U.LetterDialog._confirm_send(f,data,[])
        question.assert_called_once();calls["send_letter"].assert_not_called()
        assert "не начата" in f.result.setText.call_args.args[0]
        assert len(tokens)==1 and jobs.drained(tokens[0])
    finally:
        for t in tokens: jobs.resume(t)


def test_confirmed_synthetic_send_is_one_worker_and_result(fixture):
    app,jobs,calls,_,_,question=fixture
    f=letter()
    data={"court":"fixture","subject":"fixture","text":"fixture","response":"email","files":[]}
    U.LetterDialog._confirm_send(f,data,[])
    pump(app,lambda:not jobs.busy())
    question.assert_called_once();calls["send_letter"].assert_called_once_with(12345)
    assert "Обращение отправлено" in f.result.setText.call_args.args[0]


def test_open_site_completion_cannot_start_followon_while_gate_closed(fixture):
    app,jobs,calls,_,_,question=fixture
    f=SimpleNamespace(db=object(),open_btn=Mock(),_status=Mock(),_sigs=[],
        svc=SimpleNamespace(gas_status=SimpleNamespace(emit=Mock())),refresh_site=Mock())
    U.GasTab.open_site(f)
    token=jobs.begin()
    try:
        pump(app,lambda:jobs.drained(token))
        calls["open_site"].assert_called_once()
        f.refresh_site.assert_not_called()
        assert f.open_btn.setEnabled.call_args.args==(True,)
    finally:
        jobs.resume(token)


def test_partial_fill_keeps_manual_only_even_if_auto_send_selected(fixture):
    app,jobs,calls,_,_,question=fixture
    f=letter()
    f.auto_send.isChecked.return_value=True
    calls["fill_letter"].return_value=["!fixture missing"]
    U.LetterDialog.fill(f)
    pump(app,lambda:not jobs.busy())
    question.assert_not_called();calls["send_letter"].assert_not_called()
    assert "не выполнена" in f.result.setText.call_args.args[0]


def test_send_error_is_not_reported_as_success_or_retried(fixture):
    app,jobs,calls,_,_,question=fixture
    f=letter()
    calls["send_letter"].side_effect=ValueError("fixture confirmation missing")
    data={"court":"fixture","subject":"fixture","text":"fixture","response":"email","files":[]}
    U.LetterDialog._confirm_send(f,data,[])
    pump(app,lambda:not jobs.busy())
    question.assert_called_once();calls["send_letter"].assert_called_once()
    assert "Отправка не подтверждена" in f.result.setText.call_args.args[0]
    assert "Обращение отправлено" not in f.result.setText.call_args.args[0]


def test_link_worker_failure_while_draining_never_starts_fallback(fixture,monkeypatch):
    app,jobs,*_=fixture
    from courtmon import browser
    fallback=Mock()
    monkeypatch.setattr(browser,"open_url",fallback)
    open_gas=Mock(side_effect=ValueError("fixture"))
    monkeypatch.setattr(U,"_open_in_gas",open_gas)
    f=SimpleNamespace(db=object(),_sigs=[],_status=Mock())
    url=field(U.gas.EJ+"/fixture","toString")
    U.GasTab._link(f,url)
    token=jobs.begin()
    try:
        pump(app,lambda:jobs.drained(token))
        open_gas.assert_called_once();fallback.assert_not_called()
        assert "отложено" in f._status.call_args.args[0]
    finally:
        jobs.resume(token)


def test_unknown_start_is_not_normal_failure_or_proven_refusal(fixture,monkeypatch):
    _,jobs,*_=fixture
    monkeypatch.setattr(jobs,"start",Mock(side_effect=RuntimeError("fixture unknown start")))
    fn=Mock();done=Mock();rejected=Mock()
    U._run(fn,done,rejected=rejected)
    rejected.assert_called_once_with(False)
    fn.assert_not_called();done.assert_not_called()
