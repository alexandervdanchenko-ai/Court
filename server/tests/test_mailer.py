import ssl
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from admincenter import create_app
from admincenter.mailer import mailer_from_env,ConfigurationError


def config(mode="ssl"):
    return {"ACCOUNT_SMTP_HOST":"smtp.example.invalid","ACCOUNT_SMTP_TLS":mode,
            "ACCOUNT_SMTP_USER":"synthetic-user","ACCOUNT_SMTP_PASSWORD":"synthetic-password",
            "ACCOUNT_SMTP_FROM":"support@example.invalid","PUBLIC_BASE_URL":"https://license.example.invalid"}


@pytest.mark.parametrize("mode",["ssl","starttls"])
def test_tls_before_auth_and_fragment_link(monkeypatch,mode):
    calls=[]
    class SMTP:
        def __init__(self,host,port,timeout,context=None):
            calls.append(("open",host,port))
            if mode=="ssl":
                assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
                calls.append("tls")
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def ehlo(self): calls.append("hello")
        def starttls(self,context):
            assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
            calls.append("tls")
        def login(self,user,password):
            assert "tls" in calls and (user,password)==("synthetic-user","synthetic-password")
            calls.append("login")
        def send_message(self,msg):
            calls.append(msg)
    monkeypatch.setattr("admincenter.mailer.smtplib.SMTP_SSL",SMTP)
    monkeypatch.setattr("admincenter.mailer.smtplib.SMTP",SMTP)
    token="A"*43
    mailer_from_env(config(mode))("lawyer@example.invalid","register",token)
    msg=calls[-1]
    assert msg["To"]=="lawyer@example.invalid" and msg["From"]=="support@example.invalid"
    body=msg.get_content()
    assert "В установленной программе" in body
    assert "Код или ссылка" in body and "\n"+token+"\n" in body
    assert "Если вы предпочитаете личный кабинет на сайте" in body
    assert "https://license.example.invalid/account/verify#token="+token in body
    assert "Не передавайте код" in body
    assert "synthetic-password" not in msg.as_string()
    assert calls.index("tls")<calls.index("login")


def test_no_configuration_or_insecure_configuration():
    assert mailer_from_env({}) is None
    for extra in ({"ACCOUNT_SMTP_TLS":"plain"},{"ACCOUNT_SMTP_PORT":"25"},
                  {"PUBLIC_BASE_URL":"http://license.example.invalid"},{"PUBLIC_BASE_URL":"https://user:pw@license.example.invalid"},
                  {"ACCOUNT_SMTP_PASSWORD":""},{"ACCOUNT_SMTP_FROM":"bad\nBcc: other@example.invalid"}):
        with pytest.raises(ConfigurationError):
            mailer_from_env({**config(),**extra})


def test_challenge_pages_are_local_and_no_store(tmp_path):
    c=create_app(tmp_path/"test.db").test_client()
    for path in ("/account/verify","/account/reset"):
        r=c.get(path+"?token=synthetic-secret")
        assert r.status_code==200 and r.headers["Cache-Control"]=="no-store"
        assert r.headers["Referrer-Policy"]=="no-referrer" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        assert "synthetic-secret" not in r.get_data(as_text=True)
        assert "/static/account_challenge.js" in r.get_data(as_text=True)
    js=c.get("/static/account_challenge.js").get_data(as_text=True)
    assert "location.hash" in js and "history.replaceState" in js
    assert "localStorage" not in js and "textContent" in js
    assert c.get("/static/account.css").status_code==200


def test_starttls_failure_never_authenticates_or_sends(monkeypatch):
    class SMTP:
        def __init__(self,*args,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def ehlo(self): pass
        def starttls(self,context): raise ssl.SSLError("synthetic TLS failure")
        def login(self,*args): pytest.fail("No auth without TLS")
        def send_message(self,*args): pytest.fail("No mail without TLS")
    monkeypatch.setattr("admincenter.mailer.smtplib.SMTP",SMTP)
    with pytest.raises(ssl.SSLError):
        mailer_from_env(config("starttls"))("lawyer@example.invalid","reset","A"*43)
