"""Commercial manual KAD search UI, synthetic read-only/admission fixtures."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from courtmon import kad_search as KS, license as LIC, maintenance, ui_jobs
from courtmon import ui_case_dialog as UI

URL="https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"
NUMBER="А50-5568/2008"
MATCH=KS.CaseSearchResult("match",(KS.CaseSearchMatch(NUMBER,URL),),1)


class FakeDB:
    def courts(self):return []
    def get_setting(self,key,default=None):return default
    def court_by_host(self,*args):raise AssertionError("no court guessing")
    def save_case(self,*args):raise AssertionError("no automatic saving")
    def ensure_court(self,*args):raise AssertionError("no automatic court creation")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(app,monkeypatch):
    state={"allowed":True,"maintenance":False,"jobs":[],"requests":[]}
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"background_allowed",lambda db:state["allowed"])
    monkeypatch.setattr(maintenance,"pending",lambda db:state["maintenance"])
    def start(target,**kwargs):
        assert kwargs["paid"] is True
        state["jobs"].append((target,kwargs))
    monkeypatch.setattr(ui_jobs,"start",start)
    def search(ticket):
        state["requests"].append(ticket)
        return MATCH
    monkeypatch.setattr(UI,"run_owned_search",search)
    dlg=UI.CaseDialog(FakeDB())
    monkeypatch.setattr(dlg.fetcher,"run",lambda *_:pytest.fail("unexpected fetch"))
    dlg.show();app.processEvents()
    try:yield dlg,state
    finally:
        dlg.close();app.processEvents()


def test_kad_input_only_explicit_search_paid_gate_and_confirmation(dialog,monkeypatch):
    dlg,s=dialog
    dlg.smart.setText("А50-5568/2008")
    assert dlg.number.text()==NUMBER and dlg.url.text()==""
    assert not s["jobs"] and not s["requests"]
    s["allowed"]=False;dlg._kad_find()
    assert not s["jobs"]
    s["allowed"]=True;s["maintenance"]=True;dlg._kad_find()
    assert not s["jobs"]
    s["maintenance"]=False
    dlg._kad_find()
    assert len(s["jobs"])==1 and not dlg.kad_search_btn.isEnabled()
    dlg._kad_find()
    assert len(s["jobs"])==1
    monkeypatch.setattr(QMessageBox,"question",lambda *_:QMessageBox.Yes)
    s["jobs"][0][0]()
    assert len(s["requests"])==1 and dlg.url.text()==URL and dlg.number.text()==NUMBER
    assert dlg.court.currentData() is None and not hasattr(dlg,"result_data")
    assert dlg.kad_search_btn.isEnabled()


def test_revoke_during_confirmation_never_applies(dialog,monkeypatch):
    dlg,s=dialog
    dlg.number.setText(NUMBER);dlg._kad_find()
    def lose_access(*_):
        s["allowed"]=False
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox,"question",lose_access)
    s["jobs"][0][0]()
    assert dlg.url.text()=="" and not hasattr(dlg,"result_data")
    assert not dlg._kad_timer.isActive()


def test_hide_cancels_worker_before_any_browser_call(dialog,monkeypatch):
    dlg,s=dialog
    dlg.number.setText(NUMBER);dlg._kad_find()
    ticket=dlg._kad_ticket
    dlg.hide()
    assert ticket.cancel.is_set() and not dlg._kad_timer.isActive()
    monkeypatch.setattr(QMessageBox,"question",lambda *_:pytest.fail("no confirmation"))
    s["jobs"][0][0]()
    assert not s["requests"] and dlg.url.text()==""


def test_changed_form_and_ambiguous_never_applied(dialog,monkeypatch):
    dlg,s=dialog
    dlg.number.setText(NUMBER);dlg._kad_find()
    dlg.uid.setText("changed")
    dlg._kad_recheck()
    assert dlg._kad_ticket.cancel.is_set()
    monkeypatch.setattr(QMessageBox,"question",lambda *_:pytest.fail("no confirmation"))
    s["jobs"][0][0]()
    assert not s["requests"] and dlg.url.text()==""
    dlg.uid.clear()
    monkeypatch.setattr(UI,"run_owned_search",lambda _:KS.CaseSearchResult("ambiguous",(),2))
    dlg._kad_find();s["jobs"][-1][0]()
    assert dlg.url.text()=="" and "Несколько" in dlg.hint.text()


def test_manual_required_and_admission_denial_no_retries(dialog,monkeypatch):
    dlg,s=dialog
    dlg.number.setText(NUMBER)
    monkeypatch.setattr(UI,"run_owned_search",lambda _:KS.CaseSearchResult("manual_required"))
    monkeypatch.setattr(QMessageBox,"question",lambda *_:pytest.fail("no confirmation"))
    dlg._kad_find();s["jobs"][-1][0]()
    assert len(s["jobs"])==1 and dlg.url.text()=="" and "действий пользователя" in dlg.hint.text()
    dlg._kad_find()
    s["jobs"][-1][1]["denied"]()
    assert len(s["jobs"])==2 and dlg.url.text()=="" and dlg.kad_search_btn.isEnabled()
