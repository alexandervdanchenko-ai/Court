"""Owner/support separation, no personal bearer reuse, audited license changes."""
import re
from test_personal_accounts import _register,_login,_auth,EMAIL,PASSWORD
from test_support_reports import report
from admincenter import create_app
from admincenter.staff import COOKIE

BASE="https://license.example.invalid"
OWNER="owner@example.invalid"
SUPPORT="support@example.invalid"


def login(c,email):
    return c.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},json={"email":email,"password":PASSWORD})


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
    staff.create_staff(OWNER,PASSWORD,"owner")
    staff.create_staff(SUPPORT,PASSWORD,"support")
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
    assert c.post("/api/staff/login",base_url=BASE,headers={"Origin":BASE},
                  json={"email":SUPPORT,"password":"new secure test password"}).status_code==200
    assert post(c,"/api/staff/logout",{}).status_code==200
    assert c.get("/api/staff/me",base_url=BASE).status_code==401
