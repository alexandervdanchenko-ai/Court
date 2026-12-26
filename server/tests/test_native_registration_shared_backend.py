"""Native Windows registration + shared synthetic Flask backend, no external I/O."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from unittest.mock import patch
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QApplication,QDialog
from PySide6.QtGui import QDesktopServices
from courtmon import account_registration as ACC, license as LIC, paths, build_config, secretstore, ui_jobs
from courtmon.db import Database
from courtmon.ui_license import ActivationForm
from courtmon.ui_account_registration import EmailChallengeDialog
from admincenter import create_app, keys

BASE="https://license.example.invalid"
EMAIL="native-fixture@example.invalid"
PASSWORD="fixture password for testing"

@pytest.fixture
def environment(tmp_path,monkeypatch):
    assert secretstore.available()
    qt=QApplication.instance() or QApplication([])
    signer=Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys,"load_private",lambda:signer)
    monkeypatch.setattr(LIC,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(LIC,"DEFAULT_SERVER",BASE)
    monkeypatch.setattr(LIC,"SERVER_PUBLIC_KEY_PEM",signer.public_key().public_bytes(
        serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"local"))
    monkeypatch.setenv("COURTMON_COMMERCIAL_HOME",str(tmp_path/"profile"))
    monkeypatch.delenv("COURTMON_HOME",raising=False)
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"docs")
    monkeypatch.setattr(ui_jobs,"start",lambda fn,**kw:fn())
    monkeypatch.setattr(QDesktopServices,"openUrl",lambda *_:pytest.fail("Unexpected browser navigation"))
    clock=[int(datetime.now(timezone.utc).timestamp())]
    monkeypatch.setattr(LIC,"_utcnow",lambda:datetime.fromtimestamp(clock[0],timezone.utc).replace(tzinfo=None))
    mail=[]
    app=create_app(tmp_path/"server.sqlite",public_base_url=BASE,account_clock=lambda:clock[0],
                   account_mailer=lambda *args:mail.append(args))
    native=app.test_client()
    browser=app.test_client()
    db=Database(paths.db_path())
    calls=[]
    class Session:
        trust_env=True
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def post(self,url,**kw):
            assert urlsplit(url).netloc=="license.example.invalid"
            assert urlsplit(url).scheme=="https" and not urlsplit(url).query
            assert kw["allow_redirects"] is False and self.trust_env is False
            path=urlsplit(url).path; calls.append(path)
            response=native.post(path,base_url=BASE,json=kw["json"],headers=kw["headers"])
            class Reply:
                status_code=response.status_code
                def json(self):return response.get_json()
            return Reply()
    monkeypatch.setattr("requests.Session",Session)
    yield qt,app,browser,db,mail,clock,calls
    db.conn.close();app.config["STORE"].close_current()

def test_native_register_confirm_login_shared_trial(environment):
    qt,app,browser,db,mail,clock,calls=environment
    service=app.config["ACCOUNTS"]
    assert LIC.is_blocked(db)
    assert ACC.fetch_registration_policy() is None
    assert ACC.request_challenge(EMAIL,"owner_register")[0]  # generic response must not reveal admission
    assert not mail
    calls.clear()
    from registration_policy_fixture import enable, ACCEPTANCE
    enable(service)
    dlg=EmailChallengeDialog(db,"register",EMAIL)
    try:
        assert not dlg.b_send.isEnabled()
        dlg.load_policy();qt.processEvents()
        assert not dlg.policy_checks["offer"].isChecked() and not dlg.policy_checks["consent"].isChecked()
        dlg.policy_checks["offer"].setChecked(True);dlg.policy_checks["consent"].setChecked(True)
        dlg.send()
        for _ in range(6):qt.processEvents()
        assert not dlg.policy_checks["offer"].isChecked() and not dlg.policy_checks["consent"].isChecked()
        dlg.policy_checks["offer"].setChecked(True);dlg.policy_checks["consent"].setChecked(True)
        assert len(mail)==1 and mail[0][:2]==(EMAIL,"register")
        assert service.db.execute("select count(*) from personal_accounts").fetchone()[0]==0
        assert LIC.is_blocked(db) and not LIC._secure_account_token(db)
        clock[0]+=300 # delay before actual email confirmation
        confirmed=clock[0]
        dlg.token.setText(mail[0][2]);dlg.password.setText(PASSWORD);dlg.repeat.setText(PASSWORD)
        dlg.confirm();qt.processEvents()
        assert dlg.result()==QDialog.DialogCode.Accepted
        assert not dlg.token.text() and not dlg.password.text() and not dlg.repeat.text()
        account=service._account(EMAIL)
        assert account is not None
        assert account["created_at"]==confirmed
        assert account["trial_until"]==confirmed+7*86400
        evidence=service.db.execute("SELECT * FROM registration_acceptance").fetchone()
        assert evidence["account_id"]==account["id"] and evidence["accepted_at"]==confirmed
        assert evidence["offer_sha256"]==ACCEPTANCE["offer"]["sha256"]
        assert evidence["consent_sha256"]==ACCEPTANCE["consent"]["sha256"]
        assert not LIC._secure_account_token(db) and LIC.is_blocked(db)
        assert db.conn.execute("select count(*) from license_state").fetchone()[0]==0
        # The same API used by the optional browser cannot replay confirmation
        # or re-register the same email to reset trial.
        before=account["trial_until"]
        assert browser.post("/api/account/verify",base_url=BASE,json={"token":mail[0][2],"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code==400
        assert browser.post("/api/account/register",base_url=BASE,json={"email":EMAIL,"acceptance":ACCEPTANCE}).status_code==202
        assert len(mail)==1 and service._account(EMAIL)["trial_until"]==before
        assert service.db.execute("select count(*) from personal_accounts").fetchone()[0]==1
        assert service.db.execute("select count(*) from firms").fetchone()[0]==1
        form=ActivationForm(db)
        try:
            form.email.setText(EMAIL);form.key.setText(PASSWORD);form.activate()
            assert not form.key.text() and not LIC.is_blocked(db)
            assert bool(LIC._secure_account_token(db))
            assert LIC.verify_blob(LIC._load_state(db)["blob"])["account_kind"]=="personal"
            row=db.conn.execute("select value from settings where key=?",(LIC.SETTING_ACCOUNT_TOKEN,)).fetchone()
            assert row[0].startswith(secretstore.PREFIX)
        finally:form.close()
        # Browser is an OPTIONAL parallel session, not a second account/PC.
        result=browser.post("/api/account/browser/login",base_url=BASE,headers={"Origin":BASE},
                            json={"email":EMAIL,"password":PASSWORD})
        assert result.status_code==200
        assert browser.get("/api/account/me",base_url=BASE).status_code==200
        assert service._account(EMAIL)["trial_until"]==before
        assert service.db.execute("select count(*) from desktop_permits").fetchone()[0]==1
        assert service.db.execute("select count(*) from payments").fetchone()[0]==0
        assert calls==["/api/account/register","/api/account/register","/api/account/register",
                       "/api/account/register","/api/account/verify","/api/account/desktop/login"]
        # Existing signed lease is short-lived; verify trial expiry and no reset.
        clock[0]=confirmed+7*86400
        ok,_=LIC.desktop_refresh(db)
        assert not ok and LIC.is_blocked(db)
        assert service._account(EMAIL)["trial_until"]==before
    finally:dlg.close()

def test_closed_stage_refuses_ordinary_registration(environment,monkeypatch):
    import sys,importlib,deploy_commercial_preflight as gate
    from pathlib import Path
    qt,app,browser,db,mail,clock,calls=environment
    # Fresh fixture app only, no request yet. Production machine preflight and
    # constructor are substituted, never the invitation gate.
    with patch.object(gate,"commercial_is_ready",return_value=True), \
         patch("admincenter.create_app",return_value=app), \
         patch.dict(os.environ,{"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"0","STAFF_DASHBOARD_ENABLED":"0"},clear=True):
        directory=Path(__file__).resolve().parents[1]
        sys.path.insert(0,str(directory))
        try:
            sys.modules.pop("run_commercial",None)
            wrapper=importlib.import_module("run_commercial")
            assert Path(wrapper.__file__).resolve()==directory/"run_commercial.py"
        finally:
            sys.path.remove(str(directory))
    assert wrapper.app is app
    assert ACC.fetch_registration_policy() is None
    assert not ACC.request_challenge(EMAIL,"register")[0]
    assert not ACC.request_challenge(EMAIL,"owner_register")[0]
    assert not mail
    assert app.config["ACCOUNTS"].db.execute("select count(*) from personal_accounts").fetchone()[0]==0
    assert LIC.is_blocked(db)

def test_native_explicit_owner_invitation_without_invented_acceptance(environment):
    from admincenter import owner_complimentary as Owner
    qt,app,browser,db,mail,clock,calls=environment
    service=app.config["ACCOUNTS"]
    fingerprint=lambda email:Owner.fingerprint(email,b"fixture-only-secret-no-production-use")
    service.db.execute("BEGIN IMMEDIATE")
    Owner.install_schema(service.db)
    Owner.authorize_locked(service.db,email_fingerprint=fingerprint(EMAIL),
                           authorization_ref="fixture-approval",now=clock[0])
    service.db.commit()
    service.configure_owner_enrollment(fingerprint)
    assert ACC.fetch_registration_policy() is None
    dlg=EmailChallengeDialog(db,"register",EMAIL)
    try:
        assert not dlg.b_send.isEnabled()
        dlg.owner_invite.setChecked(True)
        dlg.send();qt.processEvents()
        assert len(mail)==1
        dlg.token.setText(mail[0][2]);dlg.password.setText(PASSWORD);dlg.repeat.setText(PASSWORD)
        dlg.confirm();qt.processEvents()
        assert dlg.result()==QDialog.DialogCode.Accepted
        account=service._account(EMAIL)
        assert Owner.grant_state(service.db,account["firm_id"])=="active"
        exists=service.db.execute("SELECT 1 FROM sqlite_master WHERE name='registration_acceptance'").fetchone()
        if exists:
            assert service.db.execute("SELECT count(*) FROM registration_acceptance").fetchone()[0]==0
        assert LIC.is_blocked(db) and not LIC._secure_account_token(db)
        form=ActivationForm(db)
        try:
            form.email.setText(EMAIL);form.key.setText(PASSWORD);form.activate()
            assert not LIC.is_blocked(db) and bool(LIC._secure_account_token(db))
        finally:form.close()
    finally:dlg.close()
