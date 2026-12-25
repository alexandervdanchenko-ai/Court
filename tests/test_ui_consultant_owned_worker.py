"""Consultant GUI worker ownership, fake search/browser/DB only."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication,QLabel,QPushButton

from courtmon import db, ui_consultant as U
from courtmon.ui_jobs import application_jobs


@pytest.fixture
def fixture(monkeypatch):
    app=QApplication.instance() or QApplication([])
    jobs=application_jobs()
    assert jobs.accepting() and not jobs.busy()
    conn=Mock()
    source_db=SimpleNamespace(conn=conn)
    maker=Mock(return_value=source_db)
    monkeypatch.setattr(db,"Database",maker)
    search=Mock(return_value=([SimpleNamespace(raw={"fixture":True})],"online"))
    monkeypatch.setattr(U.C,"search_any",search)
    from courtmon import kplus_local,kplus_online
    local=Mock()
    local.open_result.return_value={"title":"fixture local","text":"fixture"}
    online=Mock()
    online.document.return_value={"text":"fixture online","truncated":True}
    local_ctor=Mock(return_value=local)
    online_ctor=Mock(return_value=online)
    monkeypatch.setattr(kplus_local,"KPlus",local_ctor)
    monkeypatch.setattr(kplus_online,"Online",online_ctor)
    external=Mock(return_value=True)
    monkeypatch.setattr(U.QDesktopServices,"openUrl",external)
    form=SimpleNamespace(db=SimpleNamespace(path=Path("fixture.db")),btn=QPushButton(),
                         state=QLabel(),query=Mock(),limit=Mock(),section=Mock(),source=Mock(),bridge=U._Bridge())
    form.query.text.return_value="fixture query"
    form.limit.value.return_value=5
    form.section.currentData.return_value="law"
    form.source.currentData.return_value="online"
    results=[]
    def terminal(data,error):
        results.append(("search",data,error,jobs.busy()))
        form.btn.setEnabled(True)
    form.bridge.done.connect(terminal)
    form.bridge.opened.connect(lambda data,error:results.append(("open",data,error,jobs.busy())))
    yield app,jobs,form,source_db,conn,maker,search,local,online,local_ctor,online_ctor,external,results
    assert jobs.accepting() and not jobs.busy()


def pump(app,predicate):
    end=time.monotonic()+3
    while not predicate() and time.monotonic()<end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_denied_search_no_db_or_connector_and_restores_button(fixture):
    _,jobs,f,_,_,maker,search,*_,out=fixture
    token=jobs.begin()
    try:
        U.ConsultantWindow.run(f)
        maker.assert_not_called();search.assert_not_called()
        assert f.btn.isEnabled() and "недоступен" in f.state.text()
        assert jobs.drained(token) and out==[]
    finally:
        jobs.resume(token)


def test_unknown_search_start_no_fallback_or_fake_success(fixture,monkeypatch):
    _,jobs,f,_,_,maker,search,*_,out=fixture
    monkeypatch.setattr(jobs,"start",Mock(side_effect=RuntimeError("fixture start unknown")))
    U.ConsultantWindow.run(f)
    maker.assert_not_called();search.assert_not_called()
    assert "не подтверждён" in f.state.text() and f.btn.isEnabled() and not out


def test_search_owned_terminal_preserves_explicit_source_and_closes_db(fixture):
    app,jobs,f,source_db,conn,maker,search,*_,out=fixture
    U.ConsultantWindow.run(f)
    token=jobs.begin()
    try:
        assert not jobs.drained(token)
        pump(app,lambda:jobs.drained(token))
        maker.assert_called_once_with(Path("fixture.db"))
        search.assert_called_once_with(source_db,"fixture query",section="law",limit=5,source="online")
        conn.close.assert_called_once()
        assert len(out)==1 and out[0][0]=="search" and out[0][2]=="" and out[0][3]
        assert out[0][1][0].raw=={"fixture":True,"_source":"online"}
        assert f.btn.isEnabled()
    finally:
        jobs.resume(token)


def test_search_error_closes_database_without_second_call(fixture):
    app,jobs,f,_,conn,maker,search,*_,out=fixture
    search.side_effect=U.C.ConsultantError("fixture error")
    U.ConsultantWindow.run(f)
    pump(app,lambda:not jobs.busy())
    maker.assert_called_once();search.assert_called_once();conn.close.assert_called_once()
    assert out==[("search",[],"fixture error",True)]


def test_no_database_mode_retains_previous_search_contract(fixture):
    app,jobs,f,_,conn,maker,search,*_,out=fixture
    f.db=None
    U.ConsultantWindow.run(f)
    pump(app,lambda:not jobs.busy())
    maker.assert_not_called();conn.close.assert_not_called()
    search.assert_called_once_with(None,"fixture query",section="law",limit=5,source="online")
    assert out[0][2]=="" and out[0][3]


def test_online_open_denial_or_unknown_never_calls_browser(fixture,monkeypatch):
    _,jobs,f,_,_,maker,search,local,online,local_ctor,online_ctor,external,out=fixture
    f.current=lambda:SimpleNamespace(origin="online",bank="fixture bank",num=1,label="fixture label",name="fixture name")
    token=jobs.begin()
    try:
        U.ConsultantWindow.open_doc(f)
        online_ctor.assert_not_called();online.document.assert_not_called();external.assert_not_called()
        assert "недоступно" in f.state.text() and jobs.drained(token)
    finally:
        jobs.resume(token)
    monkeypatch.setattr(jobs,"start",Mock(side_effect=RuntimeError("fixture start unknown")))
    U.ConsultantWindow.open_doc(f)
    online_ctor.assert_not_called();local_ctor.assert_not_called();external.assert_not_called()
    assert "не подтверждён" in f.state.text() and out==[]


def test_online_open_result_and_warning_stay_owned(fixture):
    app,jobs,f,_,_,maker,_,_,online,_,online_ctor,_,out=fixture
    f.current=lambda:SimpleNamespace(origin="online",bank="fixture bank",num=1,label="fixture label",name="fixture name")
    U.ConsultantWindow.open_doc(f)
    token=jobs.begin()
    try:
        pump(app,lambda:jobs.drained(token))
        online_ctor.assert_called_once();online.document.assert_called_once_with("fixture bank",1,"fixture label")
        maker.assert_not_called()
        assert out==[("open",{"title":"fixture name","text":"fixture online","warning":"загружено начало большого документа"},"",True)]
    finally:
        jobs.resume(token)


def test_local_open_error_closes_database_and_has_no_fallback(fixture):
    app,jobs,f,source_db,conn,maker,_,local,online,local_ctor,online_ctor,external,out=fixture
    f.current=lambda:SimpleNamespace(origin="local",index=3,name="fixture local")
    local.open_result.side_effect=U.C.ConsultantError("fixture local error")
    U.ConsultantWindow.open_doc(f)
    pump(app,lambda:not jobs.busy())
    maker.assert_called_once_with(Path("fixture.db"))
    local_ctor.assert_called_once_with(source_db);local.open_result.assert_called_once_with(3,expect="fixture local")
    conn.close.assert_called_once()
    online_ctor.assert_not_called();external.assert_not_called()
    assert out==[("open",None,"fixture local error",True)]


def test_external_link_respects_current_admission_without_process(fixture):
    _,jobs,f,_,_,maker,_,_,_,_,_,external,out=fixture
    f.current=lambda:SimpleNamespace(origin="api",link="https://example.invalid/fixture")
    token=jobs.begin()
    try:
        U.ConsultantWindow.open_doc(f)
        external.assert_not_called();maker.assert_not_called()
        assert jobs.drained(token)
    finally:
        jobs.resume(token)
    U.ConsultantWindow.open_doc(f)
    external.assert_called_once()
    assert out==[]
