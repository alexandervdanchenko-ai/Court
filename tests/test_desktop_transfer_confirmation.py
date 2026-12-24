"""Explicit UI confirmation; no actual account, credentials, or network."""
from types import SimpleNamespace
from unittest.mock import Mock,call
from courtmon import ui_license as U, license as LIC


def fixture(monkeypatch, response, choice):
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(U,"_wait_cursor",lambda fn:fn())
    login=Mock(side_effect=response)
    question=Mock(return_value=choice)
    monkeypatch.setattr(LIC,"desktop_login",login)
    monkeypatch.setattr(U.QMessageBox,"question",question)
    form=SimpleNamespace(db=object(),email=Mock(),key=Mock(),result=Mock(),_done=Mock())
    form.email.text.return_value="synthetic@example.invalid"
    form.key.text.return_value="synthetic fixture"
    return form,login,question


def test_transfer_cancel_no_retry(monkeypatch):
    msg=LIC.DesktopTransferRequiredMessage("synthetic transfer")
    f,login,q=fixture(monkeypatch,[(False,msg)],U.QMessageBox.No)
    U.ActivationForm.activate(f)
    login.assert_called_once_with(f.db,"synthetic@example.invalid","synthetic fixture")
    f.key.clear.assert_called_once()
    q.assert_called_once()
    assert q.call_args.args[-1] == U.QMessageBox.No
    f._done.assert_called_once_with(False,msg)


def test_confirm_transfer_only_after_explicit_yes(monkeypatch):
    msg=LIC.DesktopTransferRequiredMessage("synthetic transfer")
    f,login,q=fixture(monkeypatch,[(False,msg),(False,"waiting")],U.QMessageBox.Yes)
    U.ActivationForm.activate(f)
    assert login.call_args_list==[call(f.db,"synthetic@example.invalid","synthetic fixture"),
                                 call(f.db,"synthetic@example.invalid","synthetic fixture",transfer=True)]
    q.assert_called_once()
    f._done.assert_called_once_with(False,"waiting")


def test_ordinary_failure_or_success_never_requests_transfer(monkeypatch):
    for result in ((False,"ordinary error"),(True,"normal login")):
        f,login,q=fixture(monkeypatch,[result],U.QMessageBox.Yes)
        U.ActivationForm.activate(f)
        login.assert_called_once()
        q.assert_not_called()
        f._done.assert_called_once_with(*result)
