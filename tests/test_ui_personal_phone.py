"""Offscreen consent and secret-minimal personal phone controls."""
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMessageBox
import pytest

from courtmon import personal_mobile as P
from courtmon.ui_personal_phone import PersonalPhonePanel


class Service(QObject):
    personal_mobile_result=Signal(str,object,str)
    def __init__(self):
        super().__init__()
        self.calls=[]
    def personal_mobile_action(self,action,request_id,consent=False):
        self.calls.append((action,request_id,consent))
        return True


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_default_build_shows_no_pairing_controls(app,monkeypatch):
    monkeypatch.setattr(P,"experiment_enabled",lambda:False)
    service=Service()
    panel=PersonalPhonePanel(object(),service)
    assert panel.pair_button.isHidden() and panel.revoke_button.isHidden()
    panel._start("pair")
    assert not service.calls
    panel.close()


def test_explicit_consent_then_one_local_qr_only(app,monkeypatch):
    monkeypatch.setattr(P,"experiment_enabled",lambda:True)
    monkeypatch.setattr(P,"status",lambda db:{"configured":False})
    service=Service()
    panel=PersonalPhonePanel(object(),service)
    monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.No)
    panel._start("pair")
    assert not service.calls
    monkeypatch.setattr(QMessageBox,"question",lambda *a,**k:QMessageBox.Yes)
    shown=[]
    monkeypatch.setattr(panel,"_show_qr",lambda result:shown.append(result))
    panel._start("pair")
    assert len(service.calls)==1 and service.calls[0][2] is True
    assert not panel.pair_button.isEnabled()
    panel._start("pair")
    assert len(service.calls)==1
    secret=P.Pairing("synthetic-secret",1800000000)
    service.personal_mobile_result.emit("other",secret,"")
    assert not shown
    monkeypatch.setattr(P,"status",lambda db:{"configured":True})
    service.personal_mobile_result.emit(service.calls[0][1],secret,"")
    assert shown==[secret] and "synthetic-secret" not in repr(secret)
    assert "synthetic-secret" not in panel.label.text()
    panel.close()


def test_service_serialized_pair_request_and_sanitized_failure(tmp_path,monkeypatch):
    from courtmon.db import Database
    from courtmon.service import Service as RealService
    from types import SimpleNamespace
    db=Database(tmp_path/"personal.db")
    signals=[]
    statuses=[]
    submitted=[]
    fake=SimpleNamespace(db=db,personal_mobile_result=SimpleNamespace(emit=lambda *x:signals.append(x)),
                         status=SimpleNamespace(emit=lambda *x:statuses.append(x)))
    def submit(key,fn,name=None,kind=None):
        submitted.append((key,kind))
        fn()
        return True
    fake._submit=submit
    monkeypatch.setattr(P,"experiment_enabled",lambda:False)
    assert not RealService.personal_mobile_action(fake,"pair","r",True)
    monkeypatch.setattr(P,"experiment_enabled",lambda:True)
    assert not RealService.personal_mobile_action(fake,"pair","r",False)
    monkeypatch.setattr(P,"pair",lambda db,consent: P.Pairing("synthetic-secret",1800000000))
    assert RealService.personal_mobile_action(fake,"pair","r",True)
    assert submitted==[("personal_mobile","personal_mobile_pair")]
    assert signals[0][0]=="r" and signals[0][2]==""
    assert isinstance(signals[0][1],P.Pairing)
    assert fake._personal_mobile_suppressed is False
    def fail(_db): raise RuntimeError("SECRET_NEVER_LOG")
    monkeypatch.setattr(P,"disconnect",fail)
    assert RealService.personal_mobile_action(fake,"revoke","x")
    assert submitted[-1]==("personal_mobile","personal_mobile_revoke")
    assert fake._personal_mobile_suppressed is True
    assert not RealService.personal_mobile_action(fake,"publish","after-revoke")
    assert "SECRET_NEVER_LOG" not in repr(signals+statuses)
    assert signals[-1][2]
    db.conn.close()
