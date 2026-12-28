"""Offscreen UI tests; no real network or actual desktop account is used."""
import json
import os
import time
import uuid

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from courtmon import license as lic, personal_diagnostics as diag
from courtmon.db import Database
from courtmon.ui_personal_diagnostics import SupportReportDialog
from courtmon.ui_license import LicensePanel, LockDialog


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    result=Database(tmp_path/"court_monitor.db")
    yield result
    result.conn.close()


@pytest.fixture
def env(monkeypatch, app, db):
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "_secure_account_token", lambda _: "a"*43)
    monkeypatch.setattr(lic, "install_id", lambda _: "synthetic1234")
    calls=[]
    def post(db_arg, endpoint, body, token):
        assert db_arg is not db
        calls.append((endpoint, body, token))
        if endpoint.endswith("/mail-ticket"):
            return 200, {"ticket":"t"*43,"report":body["report"]}
        return 200, {"report_id":str(uuid.uuid4()),"report":body["report"]}
    monkeypatch.setattr(lic, "_account_post", post)
    return app,db,calls


def wait_done(app, dlg):
    stop=time.monotonic()+10
    while dlg.worker is not None and time.monotonic()<stop:
        app.processEvents()
        time.sleep(.005)
    assert dlg.worker is None


def test_preview_confirmation_retry_and_invalidation(env):
    app,db,calls=env
    dlg=SupportReportDialog(db)
    assert not dlg.send_button.isEnabled() and not dlg.mail_button.isEnabled()
    dlg.prepare_report()
    assert dlg.preview is not None and dlg.payload.isReadOnly()
    assert "a"*43 not in dlg.payload.toPlainText()
    assert not dlg.send_button.isEnabled() and not calls
    dlg._start(False)
    assert not calls
    dlg.consent.setChecked(True)
    assert dlg.send_button.isEnabled()
    dlg._start(False)
    wait_done(app,dlg)
    assert "Отчёт принят" in dlg.status.text()
    dlg._start(False)
    wait_done(app,dlg)
    assert calls[0][1]==calls[1][1]
    dlg.count.setValue(2)
    assert not dlg.consent.isChecked() and dlg.preview is None and not dlg.send_button.isEnabled()
    dlg.close()


def test_mail_unavailable_even_with_consent(env, tmp_path, monkeypatch):
    from unittest.mock import Mock
    from courtmon import ui_personal_diagnostics as ui

    app,db,calls=env
    dlg=SupportReportDialog(db)
    dlg.prepare_report()
    assert isinstance(dlg.preview, diag.Preview)
    preview=dlg.preview
    target=tmp_path/"report.json"
    worker, save, mail, submit = Mock(), Mock(), Mock(), Mock()
    choose = Mock(return_value=(str(target), "JSON"))
    monkeypatch.setattr(ui, "_ReportWorker", worker)
    monkeypatch.setattr(ui.QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(ui, "QSaveFile", save)
    monkeypatch.setattr(diag, "email_envelope", mail)
    monkeypatch.setattr(diag, "submit", submit)
    try:
        dlg.consent.setChecked(True)
        assert dlg.send_button.isEnabled() and not dlg.mail_button.isEnabled()
        assert "недоступ" in dlg.mail_button.text()
        dlg.mail_button.click()
        dlg._start(True)
        app.processEvents()
        assert dlg.worker is None and not calls and not target.exists()
        for operation in (worker, choose, save, mail, submit):
            operation.assert_not_called()
        assert dlg.preview is preview and dlg.send_button.isEnabled()
        assert "не отправлено" in dlg.status.text()
    finally:
        dlg.close()


def test_unauthenticated_preview_and_commercial_entry_points(env,monkeypatch):
    app,db,calls=env
    monkeypatch.setattr(lic,"_secure_account_token",lambda _: "")
    dlg=SupportReportDialog(db)
    dlg.prepare_report()
    assert isinstance(dlg.preview, diag.LocalPreview) and not calls and not dlg.send_button.isEnabled()
    assert dlg.save_local_button.isEnabled() and not dlg.mail_button.isEnabled()
    dlg.close()
    # Both active settings and lock must expose the support entry point and cabinet.
    policy=LicensePanel(db)
    lock=LockDialog(db)
    # This test calls _account_tick explicitly and closes the DB at teardown.
    lock._account_timer.stop()
    lock._account_poll_timer.stop()
    assert policy.b_support and lock.b_support and policy.form.b_cabinet and lock.form.b_cabinet
    monkeypatch.setattr(lic,"hard_locked",lambda _: False)
    lock._support_open=True
    lock._account_tick()
    assert lock.result()!=lock.DialogCode.Accepted
    lock._support_open=False
    lock._account_tick()
    assert lock.result()==lock.DialogCode.Accepted
    policy.close()
    lock.close()


def test_noncommercial_has_no_support_or_cabinet_entry(app,db,monkeypatch):
    monkeypatch.setattr(lic,"COMMERCIAL_BUILD",False)
    policy=LicensePanel(db)
    lock=LockDialog(db)
    assert not hasattr(policy,"b_support") and not hasattr(lock,"b_support")
    assert not hasattr(policy.form,"b_cabinet")
    policy.close()
    lock.close()

def test_cabinet_opens_only_fixed_public_url(env,monkeypatch):
    app,db,calls=env
    opened=[]
    monkeypatch.setattr(lic,"server_url",lambda _: "https://license.example.invalid")
    monkeypatch.setattr("courtmon.ui_license.QDesktopServices.openUrl",lambda url: opened.append(url.toString()))
    panel=LicensePanel(db)
    panel.form.b_cabinet.click()
    assert opened==["https://license.example.invalid/account"]
    assert not calls
    panel.close()


@pytest.mark.parametrize("status,expected",[(401,"войдите"),(403,"недоступна"),(404,"недоступна"),
                                              (405,"недоступна"),(429,"попыток"),(500,"не подтвердил")])
def test_support_failure_message_retry_same_id(env,monkeypatch,status,expected):
    app,db,calls=env
    def reply(db_arg, endpoint, body, token):
        calls.append(body)
        return status,{"error":"private URL secret marker"}
    monkeypatch.setattr(lic,"_account_post",reply)
    dlg=SupportReportDialog(db)
    dlg.prepare_report(); dlg.consent.setChecked(True)
    initial=dlg.preview.text
    for _ in range(2):
        dlg._start(False); wait_done(app,dlg)
        assert expected in dlg.status.text().lower()
        assert "прежний номер отчёта" in dlg.status.text()
        assert "secret marker" not in dlg.status.text()
        assert dlg.preview.text==initial and dlg.send_button.isEnabled()
    assert calls[0]==calls[1] and calls[0]["report"]["client_report_id"]==json.loads(initial)["client_report_id"]
    dlg.close()


def test_support_http_status_without_reading_proxy_body(monkeypatch):
    import requests
    class Response:
        status_code=404
        def json(self): raise ValueError("private proxy body")
    class Session:
        trust_env=True
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def post(self,url,**kwargs):
            assert self.trust_env is False and kwargs["allow_redirects"] is False
            return Response()
    monkeypatch.setattr(requests,"Session",Session)
    monkeypatch.setattr(lic,"server_url",lambda _:"https://support-fixture.invalid")
    for code in (401,403,404,405,429):
        Response.status_code=code
        assert lic._account_post(None,"/api/account/desktop/support/reports",{},"a"*43)==(code,{})
        assert lic._account_post(None,"/api/account/desktop/support/mail-ticket",{},"a"*43)==(code,{})
    Response.status_code=404
    with pytest.raises(ValueError):
        lic._account_post(None,"/api/account/desktop/login",{})
    Response.status_code=302
    with pytest.raises(ValueError):
        lic._account_post(None,"/api/account/desktop/support/reports",{},"a"*43)
