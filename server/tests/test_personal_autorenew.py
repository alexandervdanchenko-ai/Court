"""Manual-only commercial individual renewal policy, synthetic historical rows."""
import hashlib
import json
import uuid
from datetime import datetime, timedelta

import pytest

from test_personal_accounts import _register, _login, _auth, EMAIL
from admincenter import create_app
from admincenter.renew import run_auto_renew
from admincenter.storage import ManualRenewalOnly


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID","shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY","synthetic-secret")
    sent = []
    def never(*args,**kwargs): pytest.fail("No provider network or creation")
    app = create_app(tmp_path/"test.db",account_mailer=lambda *a: sent.append(a),
                     yookassa_create=never,yookassa_fetch=never,public_base_url="https://license.example.invalid")
    c,svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    _register((c,svc,sent,None),"other@example.invalid")
    owner = _auth(_login(c).get_json()["token"])
    other = _auth(_login(c,"other@example.invalid").get_json()["token"])
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",(EMAIL,)).fetchone()[0]
    return c,svc,owner,other,firm


def iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def seed_legacy_consent(svc,firm,method="synthetic-pm",amount="2000.00",*,flag=True,row=True):
    """Populate pre-policy historical rows; never use current enable/save APIs."""
    fingerprint=hashlib.sha256(method.encode()).hexdigest()
    svc.db.execute("UPDATE firms SET auto_renew=?,saved_payment_method_id=?,saved_payment_method_type='sbp' WHERE id=?",
                   (int(flag),method,firm))
    if row:
        svc.db.execute("INSERT INTO personal_renew_consents(firm_id,amount,period_days,method_fingerprint,agreed_at) VALUES(?,?,?,?,?)",
                       (firm,amount,30,fingerprint,iso(datetime.now())))
    svc.db.commit()
    return fingerprint


def seed_legacy_order(svc,firm,*,mode="manual",save_method=True,fingerprint="",amount="2000.00"):
    oid=str(uuid.uuid4())
    svc.db.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,"
                   "save_method,method_fingerprint,created_at) VALUES(?,?,'yookassa','shop',?,'RUB',30,?,?,?,?)",
                   (oid,firm,amount,mode,int(save_method),fingerprint,iso(datetime.now())))
    svc.db.commit()
    return oid


def quote(c,owner):
    p = c.get("/api/account/me",headers=owner).get_json()
    return {"enabled":True,"amount":p["price_rub"],"period_days":p["period_days"],"paid_until":p["paid_until"]}


def history(svc):
    return [tuple(x) for x in svc.db.execute("SELECT * FROM personal_renew_consents ORDER BY id")]


def confirmed(svc,oid,method="synthetic-pm"):
    o=svc.st.payment_order(oid)
    return {"id":"pay-"+oid,"recipient":{"account_id":"shop"},"amount":{"value":o["amount"],"currency":"RUB"},
            "metadata":{"firm_id":str(o["firm_id"]),"order_id":oid},"status":"succeeded","paid":True,
            "payment_method":{"type":"sbp","id":method,"saved":True}}


def assert_manual_profile(c,owner,legacy):
    p=c.get("/api/account/me",headers=owner).get_json()
    assert p["auto_renew"] is False
    assert p["auto_renew_allowed"] is False
    assert p["next_charge_at"] is None
    assert p["legacy_auto_renew_consent"] is legacy


def test_new_enable_denied_even_with_matching_historical_consent(env):
    c,svc,owner,other,firm=env
    path="/api/account/autorenew"
    assert c.post(path,json={"enabled":False}).status_code==401
    assert_manual_profile(c,owner,False)
    assert c.post(path,headers=owner,json=quote(c,owner)).status_code==409
    seed_legacy_consent(svc,firm)
    assert_manual_profile(c,owner,True)
    prior=svc.st.firm(firm);rows=history(svc)
    assert c.post(path,headers=owner,json=quote(c,owner)).status_code==409
    assert c.post(path,headers=other,json=quote(c,owner)).status_code==409
    assert c.post(path,headers=owner,json={**quote(c,owner),"firm_id":firm}).status_code==400
    with pytest.raises(ManualRenewalOnly):svc.st.set_personal_auto_renew(firm,True)
    with pytest.raises(ManualRenewalOnly):svc.st.set_auto_renew(firm,True)
    assert svc.st.firm(firm)==prior and history(svc)==rows
    assert c.post(path,headers=other,json={"enabled":False}).status_code==200
    assert history(svc)==rows
    assert c.post(path,headers=owner,json={"enabled":False}).status_code==200
    assert_manual_profile(c,owner,False)
    assert svc.st.firm(firm)["paid_until"]==prior["paid_until"]
    assert svc.st.firm(firm)["saved_payment_method_id"]==prior["saved_payment_method_id"]
    assert len(history(svc))==1 and svc.db.execute("SELECT revoked_at FROM personal_renew_consents").fetchone()[0]
    assert c.post(path,headers=owner,json={"enabled":False}).status_code==200
    assert len(history(svc))==1


@pytest.mark.parametrize("flag,row", [(True,False),(False,True),(True,True)])
def test_legacy_marker_supports_revoke_without_current_authority(env,flag,row):
    c,svc,owner,other,firm=env
    seed_legacy_consent(svc,firm,flag=flag,row=row)
    assert_manual_profile(c,owner,True)
    assert not svc.st.personal_renew_authorized(svc.st.firm(firm),*svc.st._renew_terms(svc.st.firm(firm)))
    assert c.post("/api/account/autorenew",headers=owner,json={"enabled":False}).status_code==200
    assert_manual_profile(c,owner,False)
    assert svc.db.execute("SELECT COUNT(*) FROM personal_renew_consents WHERE revoked_at IS NULL").fetchone()[0]==0


@pytest.mark.parametrize("prior_status",[None,"creating","pending","failed","succeeded"])
def test_scheduler_never_reserves_or_retries_commercial_history(env,monkeypatch,prior_status):
    c,svc,owner,other,firm=env
    fingerprint=seed_legacy_consent(svc,firm)
    before=svc.st.firm(firm);paid=before["paid_until"]
    now=datetime.fromisoformat(paid)+timedelta(seconds=1)
    if prior_status:
        oid=seed_legacy_order(svc,firm,mode="renew",save_method=False,fingerprint=fingerprint)
        svc.db.execute("INSERT INTO renew_payments VALUES(?,?,?,?,?,?,?)",
                       (firm,paid,"historic-"+oid,oid,prior_status,iso(now),iso(now)))
        svc.db.commit()
    terms=svc.st._renew_terms(before)
    assert not svc.st.renew_admission_valid(firm,paid,*terms,now)
    assert not svc.st.begin_renew_payment(firm,paid,"synthetic-new-attempt",now,terms=terms)
    before_rows=[tuple(r) for r in svc.db.execute("SELECT * FROM renew_payments")]
    before_orders=[tuple(r) for r in svc.db.execute("SELECT * FROM payment_orders")]
    monkeypatch.setattr(svc.st,"begin_renew_payment",lambda *a,**k:pytest.fail("commercial reservation"))
    monkeypatch.setattr(svc.st,"create_payment_order",lambda *a,**k:pytest.fail("commercial order"))
    result=run_auto_renew(svc.st,lambda *a:pytest.fail("commercial provider"),now=now)
    assert result==[{"firm_id":firm,"status":"manual_renewal_required","skipped":True}]
    assert svc.st.firm(firm)==before
    assert [tuple(r) for r in svc.db.execute("SELECT * FROM renew_payments")]==before_rows
    assert [tuple(r) for r in svc.db.execute("SELECT * FROM payment_orders")]==before_orders
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0


def test_direct_commercial_order_and_saved_method_writes_denied(env):
    c,svc,owner,other,firm=env
    for changes in ({"save_method":True},{"mode":"renew"},{"method_fingerprint":"old-fingerprint"}):
        with pytest.raises(ManualRenewalOnly):
            svc.st.create_payment_order(str(uuid.uuid4()),firm,"shop","2000.00",30,**changes)
    with pytest.raises(ManualRenewalOnly):
        svc.st.payment_succeeded(firm,"synthetic-method")
    assert svc.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0]==0
    assert svc.st.firm(firm)["saved_payment_method_id"] is None
    new=svc.st.create_payment_order(str(uuid.uuid4()),firm,"shop","2000.00",30)
    assert new["mode"]=="manual" and new["save_method"]==0 and new["method_fingerprint"]==""
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0


def test_saved_method_checkout_new_and_old_retry_denied_but_history_readable(env):
    c,svc,owner,other,firm=env
    path="/api/account/checkout"
    assert c.post(path,headers=owner,json={"order_id":str(uuid.uuid4()),"save_payment_method":True}).status_code==409
    assert svc.db.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0]==0
    oid=seed_legacy_order(svc,firm)
    assert c.post(path,headers=owner,json={"order_id":oid,"save_payment_method":False}).status_code==409
    assert c.post(path,headers=owner,json={"order_id":oid,"save_payment_method":True}).status_code==409
    status=c.get(path+"/"+oid,headers=owner).get_json()
    assert status["save_payment_method"] is True and status["retry_available"] is False and status["state"]=="pending"
    assert c.get(path+"/"+oid,headers=other).status_code==404
    assert c.get("/api/account/orders",headers=owner).get_json()["orders"][0]["order_id"]==oid
    with pytest.raises(ManualRenewalOnly):
        svc.st.create_payment_order(oid,firm,"shop","2000.00",30,save_method=True)
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0


def test_historical_manual_order_credits_once_without_saving_new_method(env):
    c,svc,owner,other,firm=env
    seed_legacy_consent(svc,firm,method="old-synthetic-method")
    oid=seed_legacy_order(svc,firm,amount="999.00")
    before=svc.st.firm(firm);rows=history(svc)
    p=confirmed(svc,oid,method="new-synthetic-method")
    first=svc.st.observe_order_payment(oid,"shop",p)
    assert first["credited_until"]
    assert svc.st.observe_order_payment(oid,"shop",p)["credited_until"]==first["credited_until"]
    after=svc.st.firm(firm)
    assert after["saved_payment_method_id"]==before["saved_payment_method_id"]
    assert after["saved_payment_method_type"]==before["saved_payment_method_type"]
    [(received,)] = svc.db.execute("SELECT received_at FROM payments WHERE firm_id=?", (firm,)).fetchall()
    assert datetime.fromisoformat(received) < datetime.fromisoformat(before["paid_until"])
    assert after["paid_until"] == iso(datetime.fromisoformat(received) + timedelta(days=30))
    assert history(svc)==rows
    assert svc.db.execute("SELECT amount FROM payments").fetchone()[0]=="999.00"
    assert_manual_profile(c,owner,True)


def test_historical_renew_wrong_method_denied_but_prior_submitted_payment_can_settle_after_revoke(env):
    c,svc,owner,other,firm=env
    fingerprint=seed_legacy_consent(svc,firm)
    oid=seed_legacy_order(svc,firm,mode="renew",save_method=False,fingerprint=fingerprint)
    prior=svc.st.firm(firm)["paid_until"]
    assert c.post("/api/account/autorenew",headers=owner,json={"enabled":False}).status_code==200
    with pytest.raises(ValueError):svc.st.observe_order_payment(oid,"shop",confirmed(svc,oid,"other-method"))
    assert svc.st.firm(firm)["paid_until"]==prior
    assert svc.st.observe_order_payment(oid,"shop",confirmed(svc,oid))["credited_until"]
    assert svc.st.firm(firm)["saved_payment_method_id"]=="synthetic-pm"
    assert_manual_profile(c,owner,False)
    assert run_auto_renew(svc.st,lambda *a:pytest.fail("no auto"),now=datetime.fromisoformat(prior)+timedelta(days=31))==[]


def test_legacy_nonpersonal_scope_not_changed_or_exposed_to_commercial_token(env):
    c,svc,owner,other,firm=env
    assert svc.st.firm_by_pay_token(svc.st.firm(firm)["pay_token"]) is None
    legacy=svc.st.create_firm("Legacy synthetic firm",price="999.00")
    svc.st.payment_succeeded(legacy,"legacy-method")
    svc.st.set_auto_renew(legacy,True)
    f=svc.st.firm(legacy)
    assert not svc.st.is_personal_firm(legacy)
    assert f["auto_renew"] and f["saved_payment_method_id"]=="legacy-method"
    assert svc.st.renew_admission_valid(legacy,f["paid_until"],*svc.st._renew_terms(f),datetime.now())
    assert svc.st.firm_by_pay_token(f["pay_token"])["id"]==legacy
    assert c.get("/api/account/orders",headers=owner).get_json()["orders"]==[]
