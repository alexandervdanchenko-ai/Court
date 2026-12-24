"""Synthetic account-bound reports and mail fallback."""
import copy
import uuid

from test_personal_accounts import _register, _login, _auth, EMAIL, PASSWORD
from admincenter import create_app
from admincenter.support_reports import RETENTION, TICKET_TTL

BASE = "https://license.example.invalid"


def report():
    return {"client_report_id":str(uuid.uuid4()),"app_version":"0.69.3","build":211,
            "os":"windows","os_build":"10.0.26100","consent":True,
            "events":[{"component":"kad","code":"parse_error","count":1}]}


def setup(tmp_path):
    sent = []
    time = [1800000000]
    app = create_app(tmp_path / "test.db", public_base_url=BASE, account_mailer=lambda *a:sent.append(a),
                     account_clock=lambda:time[0])
    c,svc = app.test_client(),app.config["ACCOUNTS"]
    _register((c,svc,sent,time))
    _register((c,svc,sent,time),"other@example.invalid")
    a,b = _login(c).json["token"],_login(c,"other@example.invalid").json["token"]
    return c,app.config["SUPPORT_REPORTS"],time,a,b


def test_reports_auth_privacy_and_dedupe(tmp_path):
    c,rs,t,a,b = setup(tmp_path)
    path = "/api/account/support/reports"
    data = report()
    assert c.post(path,json=data).status_code == 401
    assert c.post(path,json={**data,"email":"other@example.invalid"},headers=_auth(a)).status_code == 400
    assert c.post(path,json={**data,"consent":False},headers=_auth(a)).status_code == 400
    bad = copy.deepcopy(data)
    bad["events"][0]["message"] = "case personal data or token"
    assert c.post(path,json=bad,headers=_auth(a)).status_code == 400
    bad = copy.deepcopy(data)
    bad["events"][0]["component"] = "C:/Users/client"
    assert c.post(path,json=bad,headers=_auth(a)).status_code == 400
    first = c.post(path,json=data,headers=_auth(a))
    assert first.status_code == 200 and first.json["report"] == data
    assert c.post(path,json=data,headers=_auth(a)).json == first.json
    changed = copy.deepcopy(data)
    changed["events"][0]["count"] = 2
    assert c.post(path,json=changed,headers=_auth(a)).status_code == 400
    assert c.get(path,headers=_auth(a)).json["reports"] == [first.json]
    assert c.get(path,headers=_auth(b)).json["reports"] == []
    # Subscription expiry does not remove access to support.
    t[0] += 8*86400
    a = _login(c).json["token"]
    assert c.get(path,headers=_auth(a)).status_code == 200
    assert c.post(path,json=report(),headers=_auth(a)).status_code == 200


def test_mail_ticket_bound_payload_and_replay(tmp_path):
    c,rs,t,a,b = setup(tmp_path)
    data = report()
    path = "/api/account/support/mail-ticket"
    issued = c.post(path,json=data,headers=_auth(a)).json
    ticket = issued["ticket"]
    assert ticket and issued["report"] == data and issued["expires_at"] == t[0] + TICKET_TTL
    changed = copy.deepcopy(data)
    changed["events"][0]["count"] = 2
    import pytest
    with pytest.raises(ValueError):
        rs.import_mail(ticket,changed)
    with pytest.raises(ValueError):
        rs.import_mail("x"*43,data)
    result = rs.import_mail(ticket,data)
    assert result["channel"] == "email"
    with pytest.raises(ValueError):
        rs.import_mail(ticket,data)
    assert c.get("/api/account/support/reports",headers=_auth(a)).json["reports"] == [result]
    assert c.get("/api/account/support/reports",headers=_auth(b)).json["reports"] == []
    other = report()
    expired = c.post(path,json=other,headers=_auth(b)).json["ticket"]
    t[0] += TICKET_TTL
    with pytest.raises(ValueError):
        rs.import_mail(expired,other)
    t[0] += RETENTION
    assert rs.prune() == {"reports":1,"tickets":2}


def test_desktop_report_install_binding_revocation_and_expiry(tmp_path):
    c,rs,t,a,b = setup(tmp_path)
    login_path = "/api/account/desktop/login"
    first_id = "device-test-1234567"
    second_id = "device-test-2345678"
    first = c.post(login_path,json={"email":EMAIL,"password":PASSWORD,"install_id":first_id}).json["token"]
    endpoint = "/api/account/desktop/support/reports"
    data = {"install_id":first_id,"report":report()}
    assert c.post(endpoint,json=data,headers=_auth(a)).status_code == 401
    assert c.post(endpoint,json={**data,"install_id":second_id},headers=_auth(first)).status_code == 401
    assert c.post(endpoint,json=data,headers=_auth(first)).status_code == 200
    assert c.get("/api/account/support/reports",headers=_auth(a)).json["reports"][0]["report"] == data["report"]
    second = c.post(login_path,json={"email":EMAIL,"password":PASSWORD,"install_id":second_id,"transfer":True}).json["token"]
    assert c.post(endpoint,json=data,headers=_auth(first)).status_code == 401
    assert c.post(endpoint,json={"install_id":second_id,"report":report()},headers=_auth(second)).status_code == 200
    assert c.post("/api/account/desktop/support/mail-ticket",json={"install_id":second_id,"report":report()},
                  headers=_auth(second)).status_code == 200
    assert c.get("/api/account/support/reports",headers=_auth(b)).json["reports"] == []


def test_support_browser_cookie_requires_csrf(tmp_path):
    c,rs,t,a,b = setup(tmp_path)
    from test_browser_cabinet import browser_login,csrf
    assert browser_login(c).status_code == 200
    path = "/api/account/support/reports"
    data = report()
    assert c.post(path,base_url=BASE,json=data).status_code == 401
    assert c.post(path,base_url=BASE,json=data,headers={"X-Court-CSRF":csrf(c)}).status_code == 200
    assert c.get(path,base_url=BASE).json["reports"][0]["report"] == data
    assert 'id="support-reports"' in c.get("/account",base_url=BASE).text
    assert browser_login(c,"other@example.invalid").status_code == 200
    assert c.get(path,base_url=BASE).json == {"reports":[]}
