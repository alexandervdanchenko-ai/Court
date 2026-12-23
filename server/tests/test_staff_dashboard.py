"""Owner/support separation, no personal bearer reuse, audited license changes."""
import re
import base64
import pytest
from cryptography.fernet import Fernet
from test_personal_accounts import _register,_login,_auth,EMAIL,PASSWORD
from test_support_reports import report
from admincenter import create_app
from admincenter.staff_mfa import totp_for
from admincenter.staff import COOKIE

BASE="https://license.example.invalid"
OWNER="owner@example.invalid"
SUPPORT="support@example.invalid"


@pytest.fixture(autouse=True)
def encryption_key(monkeypatch):
    monkeypatch.setenv("STAFF_MFA_FERNET_KEY",Fernet.generate_key().decode("ascii"))


def otp(c,email):
    seed=c.application.config["TEST_STAFF_SEEDS"].get(email)
    if not seed:
        return "123456"
    return totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),c.application.config["TEST_STAFF_TIME"][0]//30)


def login(c,email,password=PASSWORD,code=None):
    return c.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},
                  json={"email":email,"password":password,"otp":otp(c,email) if code is None else code})


def csrf(c):
    page=c.get("/staff",base_url=BASE)
    return re.search(r'name="court-staff-csrf" content="([a-f0-9]{64})"',page.text).group(1)


def post(c,path,body):
    return c.post(path,base_url=BASE,json=body,headers={"X-Court-Staff-CSRF":csrf(c)})


def setup(tmp_path):
    sent=[]
    time=[1800000000]
    app=create_app(tmp_path/"test.db",public_base_url=BASE,account_mailer=lambda *a:sent.append(a),
                   account_clock=lambda:time[0])
    c=app.test_client()
    svc=app.config["ACCOUNTS"]
    _register((c,svc,sent,time))
    token=_login(c).json["token"]
    r=c.post("/api/account/support/reports",json=report(),headers=_auth(token)).json
    staff=app.config["STAFF"]
    app.config["TEST_STAFF_SEEDS"]={OWNER:staff.create_staff(OWNER,PASSWORD,"owner"),
                                     SUPPORT:staff.create_staff(SUPPORT,PASSWORD,"support")}
    app.config["TEST_STAFF_TIME"]=time
    assert c.get("/staff",base_url=BASE).status_code==404
    app.config["STAFF_DASHBOARD_ENABLED"]=True
    return app,c,staff,token,r


def test_support_role_no_billing_permissions_and_audit(tmp_path):
    app,c,staff,token,r=setup(tmp_path)
    assert c.get("/api/staff/accounts",base_url=BASE,headers=_auth(token)).status_code==401
    assert login(c,EMAIL).status_code==401
    assert c.post("/api/staff/login",base_url=BASE,json={"email":SUPPORT,"password":PASSWORD}).status_code==403
    response=login(c,SUPPORT)
    assert response.status_code==200 and response.json=={"ok":True}
    cookie=response.headers["Set-Cookie"]
    assert COOKIE in cookie and all(x in cookie for x in ("HttpOnly","Secure","SameSite=Lax","Path=/"))
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    assert raw not in c.get("/staff",base_url=BASE).text
    assert app.config["ACCOUNTS"].session(raw) is None
    assert c.get("/api/staff/accounts?email=other@example.invalid",base_url=BASE).json["accounts"]==[]
    account=c.get("/api/staff/accounts",base_url=BASE).json["accounts"][0]
    account_id=account["id"]
    details=c.get(f"/api/staff/accounts/{account_id}",base_url=BASE).json
    assert details["email"]==EMAIL and details["reports"][0]["report_id"]==r["report_id"]
    assert all(x not in str(details) for x in ("password_hash","token_hash","pay_token","provider_payment_id","install_id"))
    path=f"/api/staff/accounts/{account_id}/license"
    action={"action":"extend","days":30,"reason":"pilot_extension","expected_paid_until":details["paid_until"]}
    assert post(c,path,action).status_code==403
    assert c.get("/api/staff/audit",base_url=BASE).status_code==403
    report_path="/api/staff/reports/"+r["report_id"]+"/status"
    assert c.post(report_path,base_url=BASE,json={"status":"reviewing"}).status_code==401
    assert post(c,report_path,{"status":"reviewing"}).status_code==200
    assert c.get("/api/account/support/reports",headers=_auth(token)).json["reports"][0]["status"]=="reviewing"
    assert login(c,OWNER).status_code==200 and staff.session(raw) is None
    assert c.get("/api/staff/audit",base_url=BASE).json["audit"][0]["action"]=="report_status"
    assert post(c,path,action).status_code==200
    assert post(c,path,action).status_code==409 # stale/replayed extension
    new=c.get(f"/api/staff/accounts/{account_id}",base_url=BASE).json
    assert new["paid_until"]>details["paid_until"] and new["orders"]==details["orders"]==[]
    assert post(c,path,{"action":"block","reason":"security_review","expected_status":"active"}).status_code==200
    assert c.get("/api/account/me",headers=_auth(token)).json["active"] is False
    assert post(c,path,{"action":"unblock","reason":"owner_decision","expected_status":"blocked"}).status_code==200
    assert c.get("/api/account/me",headers=_auth(token)).json["active"] is True
    assert len(c.get("/api/staff/audit",base_url=BASE).json["audit"])==4
    staff.disable_staff(OWNER)
    assert c.get("/api/staff/accounts",base_url=BASE).status_code==401


def test_staff_password_and_rate_limit(tmp_path):
    app,c,staff,token,_=setup(tmp_path)
    assert staff.db.execute("SELECT password_hash FROM staff_users WHERE email=?",(OWNER,)).fetchone()[0]!=PASSWORD
    for _ in range(5):
        assert c.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},
                      json={"email":OWNER,"password":"bad"}).status_code==401
    assert login(c,OWNER).status_code==429
    assert login(c,SUPPORT).status_code==200
    staff.reset_staff_password(SUPPORT,"new secure test password")
    assert c.get("/api/staff/me",base_url=BASE).status_code==401
    assert login(c,SUPPORT).status_code==401
    app.config["TEST_STAFF_TIME"][0]+=30
    assert login(c,SUPPORT,"new secure test password").status_code==200
    assert post(c,"/api/staff/logout",{}).status_code==200
    assert c.get("/api/staff/me",base_url=BASE).status_code==401



def test_staff_totp_required_replay_rotation_and_missing_key(tmp_path):
    app,c,staff,token,_=setup(tmp_path)
    assert c.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},
                  json={"email":OWNER,"password":PASSWORD}).status_code==401
    first_code=otp(c,OWNER)
    assert login(c,OWNER,code=first_code).status_code==200
    assert login(c,OWNER,code=first_code).status_code==401
    assert c.get("/api/staff/me",base_url=BASE).status_code==200
    stored=staff.db.execute("SELECT totp_secret,last_totp_step FROM staff_users WHERE email=?",(OWNER,)).fetchone()
    assert stored["totp_secret"]!=app.config["TEST_STAFF_SEEDS"][OWNER]
    assert stored["last_totp_step"]>=0
    app.config["TEST_STAFF_SEEDS"][OWNER]=staff.reset_staff_mfa(OWNER)
    assert c.get("/api/staff/me",base_url=BASE).status_code==401
    assert login(c,OWNER).status_code==200
    # Without the server-only encryption key the whole administrative surface fails closed.
    staff.mfa=None
    assert c.get("/staff",base_url=BASE).status_code==404
    assert c.get("/api/staff/accounts",base_url=BASE).status_code==404


def test_rfc_totp_fixed_vector():
    # RFC 6238 SHA1 vector at 59 seconds; six digits are the final six of 94287082.
    assert totp_for(b"12345678901234567890",1)=="287082"


def test_concurrent_totp_replay_single_session(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    app,c,staff,token,_=setup(tmp_path)
    code=otp(c,OWNER)
    ready=Barrier(2)
    def attempt(_):
        local=app.test_client()
        ready.wait(timeout=10)
        return login(local,OWNER,code=code).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,range(2)))
    assert sorted(results)==[200,401]


def test_mfa_schema_upgrades_password_only_staff_without_authorizing(tmp_path):
    from admincenter.staff import Staff
    from admincenter.support_reports import Reports
    from admincenter.accounts import Accounts
    from admincenter.storage import Storage
    from werkzeug.security import generate_password_hash
    st=Storage(tmp_path/"legacy.db")
    svc=Accounts(st)
    st.conn.execute("CREATE TABLE staff_users(id INTEGER PRIMARY KEY AUTOINCREMENT,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,role TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1)")
    st.conn.execute("INSERT INTO staff_users(email,password_hash,role) VALUES(?,?,?)",(OWNER,generate_password_hash(PASSWORD,method="scrypt"),"owner"))
    st.conn.commit()
    staff=Staff(svc,Reports(svc))
    assert staff.login(OWNER,PASSWORD,"123456","test-ip")[0] is None
    seed=staff.reset_staff_mfa(OWNER)
    code=totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),staff.now()//30)
    assert staff.login(OWNER,PASSWORD,code,"test-ip")[0]


def test_staff_email_import_bound_to_ticket_and_audited(tmp_path):
    app,c,staff,personal,_=setup(tmp_path)
    data=report()
    ticket=c.post("/api/account/support/mail-ticket",json=data,headers=_auth(personal)).json["ticket"]
    env={"ticket":ticket,"report":data}
    path="/api/staff/reports/import-email"
    assert c.post(path,base_url=BASE,json=env,headers=_auth(personal)).status_code==401
    assert login(c,SUPPORT).status_code==200
    assert "mail-import" in c.get("/staff",base_url=BASE).text
    header={"X-Court-Staff-CSRF":csrf(c),"Origin":BASE}
    assert c.post(path,base_url=BASE,json=env,headers={"Origin":BASE}).status_code==401
    assert c.post(path,base_url=BASE,json=env,headers={**header,"Origin":"https://evil.invalid"}).status_code==403
    assert c.post(path,base_url=BASE,json={**env,"account_id":999},headers=header).status_code==400
    assert c.post(path,base_url=BASE,json={**env,"report":{**data,"build":123456}},headers=header).status_code==400
    response=c.post(path,base_url=BASE,json=env,headers=header)
    assert response.status_code==200 and set(response.json)=={"account_id","report_id"}
    r=response.json
    detail=c.get(f"/api/staff/accounts/{r['account_id']}",base_url=BASE).json
    assert detail["email"]==EMAIL
    assert any(x["report_id"]==r["report_id"] and x["channel"]=="email" for x in detail["reports"])
    assert c.post(path,base_url=BASE,json=env,headers=header).status_code==400
    assert ticket not in str(response.json)
    assert login(c,OWNER).status_code==200
    audit=c.get("/api/staff/audit",base_url=BASE).json["audit"]
    assert audit[0]["action"]=="report_email_import" and audit[0]["target"]==r["report_id"]
    assert ticket not in str(audit)
    reports=c.get("/api/account/support/reports",headers=_auth(personal)).json["reports"]
    assert any(x["report_id"]==r["report_id"] for x in reports)


def test_staff_email_import_atomic_audit_failure(tmp_path,monkeypatch):
    app,c,staff,personal,_=setup(tmp_path)
    data=report()
    ticket=c.post("/api/account/support/mail-ticket",json=data,headers=_auth(personal)).json["ticket"]
    assert login(c,SUPPORT).status_code==200
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    before=staff.db.execute("SELECT COUNT(*) FROM support_reports").fetchone()[0]
    saved=staff.audit
    def fail(*args):
        raise OSError("test")
    monkeypatch.setattr(staff,"audit",fail)
    with pytest.raises(OSError):
        staff.import_mail_report(raw,{"ticket":ticket,"report":data})
    assert staff.db.execute("SELECT COUNT(*) FROM support_reports").fetchone()[0]==before
    monkeypatch.setattr(staff,"audit",saved)
    assert staff.import_mail_report(raw,{"ticket":ticket,"report":data})["report_id"]
