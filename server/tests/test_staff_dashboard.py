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
    return c.post(path,base_url=BASE,json=body,headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf(c)})


def setup(tmp_path):
    sent=[]
    time=[1800000000]
    app=create_app(tmp_path/"test.db",public_base_url=BASE,account_mailer=lambda *a:sent.append(a),
                   account_clock=lambda:time[0])
    c=app.test_client()
    svc=app.config["ACCOUNTS"]
    from registration_policy_fixture import enable
    enable(svc)  # fictional fixture only, before ordinary test account seed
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

def _staff_order(store,firm,order_id,created,*,status=None,refund=None):
    """Synthetic provider GET observation; no network or credentials."""
    from datetime import datetime
    store.create_payment_order(order_id,firm,"private-shop-test","999.00",30,
                               now=datetime.fromisoformat(created))
    if status is not None:
        payment={"id":"private-provider-id-"+order_id,"metadata":{"order_id":order_id,"firm_id":firm},
                 "recipient":{"account_id":"private-shop-test"},
                 "amount":{"value":"999.00","currency":"RUB"},
                 "status":status,"paid":status=="succeeded",
                 "payment_method":{"type":"sbp","id":"private-method-test","saved":False}}
        if refund:
            payment["refunded_amount"]={"value":refund,"currency":"RUB"}
        store.observe_order_payment(order_id,"private-shop-test",payment)
    return store.payment_order(order_id)


def test_owner_recent_payments_access_and_query_validation(tmp_path):
    app,c,staff,token,_=setup(tmp_path)
    path="/api/staff/payments"
    assert c.get(path,base_url=BASE,headers=_auth(token)).status_code==401
    assert login(c,SUPPORT).status_code==200
    assert c.get(path,base_url=BASE).status_code==403
    assert 'id="recent-payments-panel"' not in c.get("/staff",base_url=BASE).text
    assert login(c,OWNER).status_code==200
    assert 'id="recent-payments-panel"' in c.get("/staff",base_url=BASE).text
    response=c.get(path,base_url=BASE)
    assert response.status_code==200 and response.json=={"payments":[],"next":None}
    assert response.headers["Cache-Control"]=="no-store"
    for query in ("limit=0","limit=101","limit=1.5","limit=2&limit=3",
                  "before_seq=1","before_at=2026-12-01",
                  "before_at=2026-13-01+00:00:00&before_seq=1",
                  "before_at=2026-12-01+00:00:00&before_seq=-1","other=1"):
        assert c.get(path+"?"+query,base_url=BASE).status_code==400,query
    app.config["STAFF_DASHBOARD_ENABLED"]=False
    assert c.get(path,base_url=BASE).status_code==404


def test_owner_recent_payments_stable_credit_refund_order_and_scope(tmp_path):
    app,c,staff,token,_=setup(tmp_path)
    store=app.config["STORE"]
    db=store.conn
    firm=db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",(EMAIL,)).fetchone()[0]
    # Historical fixtures must predate their first order under trial admission.
    from datetime import datetime,timezone
    registered=int(datetime(2026,12,1,tzinfo=timezone.utc).timestamp())
    db.execute("UPDATE personal_accounts SET created_at=?,trial_until=? WHERE firm_id=?",(registered,registered+7*86400,firm));db.commit()
    # Two equal-date pending orders exercise the secondary numeric cursor.
    _staff_order(store,firm,"pending-a","2026-12-20 09:00:00")
    _staff_order(store,firm,"pending-b","2026-12-20 09:00:00")
    _staff_order(store,firm,"canceled-old","2026-12-19 09:00:00",status="canceled")
    _staff_order(store,firm,"paid-old","2026-12-10 09:00:00",status="succeeded")
    _staff_order(store,firm,"refund-before-credit","2026-12-11 09:00:00",status="succeeded",refund="100.00")
    _staff_order(store,firm,"refunded-after-credit","2026-12-09 09:00:00",status="succeeded")
    order=store.payment_order("refunded-after-credit")
    store.observe_order_payment(order["order_id"],"private-shop-test",{
        "id":order["provider_payment_id"],"metadata":{"order_id":order["order_id"],"firm_id":firm},
        "recipient":{"account_id":"private-shop-test"},"amount":{"value":"999.00","currency":"RUB"},
        "status":"succeeded","paid":True,"payment_method":{"type":"sbp"},
        "refunded_amount":{"value":"200.00","currency":"RUB"}})
    # Pin synthetic observed/ledger times: old paid order comes first by credit,
    # repeated later reconciliations must not move it above the latest refund.
    db.execute("UPDATE payments SET received_at='2026-12-22 11:00:00' WHERE ext_id=?",("private-provider-id-paid-old",))
    db.execute("UPDATE payment_orders SET observed_at='2027-01-01 09:00:00' WHERE order_id='paid-old'")
    db.execute("UPDATE payment_orders SET observed_at='2026-12-21 08:00:00' WHERE order_id='refund-before-credit'")
    db.execute("UPDATE payment_review_holds SET updated_at='2026-12-22 12:00:00' WHERE order_id='refunded-after-credit'")
    # A legacy corporate order is out of this owner personal-payment surface.
    foreign=store.create_firm("not-personal")
    _staff_order(store,foreign,"corporate-secret","2027-02-01 09:00:00")
    db.commit()

    assert login(c,OWNER).status_code==200
    from urllib.parse import urlencode
    path="/api/staff/payments"
    result=c.get(path+"?limit=2",base_url=BASE).json
    payments=[]
    while True:
        payments.extend(result["payments"])
        if result["next"] is None:
            break
        result=c.get(path+"?"+urlencode({"limit":2,**result["next"]}),base_url=BASE).json
        assert len(payments)<=6
    assert [r["payment_state"] for r in payments]==[
        "refunded","credited","refunded","pending","pending","canceled"]
    assert payments[0]["refunded_amount"]=="200.00" and payments[0]["event_at"]=="2026-12-22 12:00:00"
    assert payments[1]["credited_at"]=="2026-12-22 11:00:00" and payments[1]["credited_until"]
    assert payments[1]["event_at"]==payments[1]["credited_at"]
    assert payments[2]["credited_until"] is None and payments[2]["refunded_amount"]=="100.00"
    assert all(r["email"]==EMAIL and r["payment_review"] is True and r["lease_state"]=="review" for r in payments)
    expected={"event_at","account_id","email","amount","currency","period_days","mode","created_at",
              "credited_at","credited_until","refunded_amount","paid_until","payment_state",
              "payment_review","lease_state","lease_until"}
    assert all(set(r)==expected for r in payments)
    serialized=str(payments)
    for secret in ("private-provider-id","private-shop-test","private-method-test","corporate-secret",token,
                   "order_id","provider_payment_id","token_hash","install_id","pay_token","password_hash"):
        assert secret not in serialized
    # Reading the view does not change subscription or payment records.
    # Flask closes its per-request connection; reacquire after each HTTP call.
    db=store.conn
    snapshot=[tuple(row) for row in db.execute("SELECT * FROM payment_orders ORDER BY order_id")]
    paid_before=db.execute("SELECT paid_until FROM firms WHERE id=?",(firm,)).fetchone()[0]
    c.get(path,base_url=BASE)
    db=store.conn
    assert snapshot==[tuple(row) for row in db.execute("SELECT * FROM payment_orders ORDER BY order_id")]
    assert paid_before==db.execute("SELECT paid_until FROM firms WHERE id=?",(firm,)).fetchone()[0]


def test_owner_payment_view_distinguishes_credit_from_desktop_lease(tmp_path):
    app,c,staff,token,_=setup(tmp_path)
    db=staff.db
    store=app.config["STORE"]
    firm=db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",(EMAIL,)).fetchone()[0]
    # Historical fixtures must predate their first order under trial admission.
    from datetime import datetime,timezone
    registered=int(datetime(2026,12,1,tzinfo=timezone.utc).timestamp())
    db.execute("UPDATE personal_accounts SET created_at=?,trial_until=? WHERE firm_id=?",(registered,registered+7*86400,firm));db.commit()
    order=_staff_order(store,firm,"paid-auto","2026-12-22 09:00:00",status="succeeded")
    assert order["credited_until"]
    assert login(c,OWNER).status_code==200
    path="/api/staff/payments"
    def read():
        return c.get(path,base_url=BASE).json["payments"][0]
    item=read()
    assert item["payment_state"]=="credited" and item["lease_state"]=="awaiting_desktop"
    assert item["lease_until"] is None and item["paid_until"]==order["credited_until"]
    desktop=c.post("/api/account/desktop/login",json={"email":EMAIL,"password":PASSWORD,"install_id":"a"*32}).json
    assert desktop["state"]=="active" and desktop["license"]
    item=read()
    assert item["lease_state"]=="issued" and item["lease_until"]>app.config["TEST_STAFF_TIME"][0]
    assert desktop["token"] not in str(item) and desktop["license"] not in str(item) and "a"*32 not in str(item)
    second=c.post("/api/account/desktop/login",json={"email":EMAIL,"password":PASSWORD,"install_id":"b"*32,"transfer":True}).json
    assert second["state"]=="waiting_for_previous"
    assert read()["lease_state"]=="previous_session"
    db=store.conn
    db.execute("UPDATE firms SET status='blocked' WHERE id=?",(firm,))
    db.commit()
    assert read()["lease_state"]=="blocked" and read()["lease_until"] is not None
