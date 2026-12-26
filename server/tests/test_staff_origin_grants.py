"""Existing staff owner writes: no synthetic invoice authority and strict origin."""
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest

from admincenter.staff import COOKIE,csrf_for
from admincenter.storage import _iso
from test_staff_dashboard import setup,login,BASE,OWNER,SUPPORT,encryption_key

def setup_owner(tmp_path):
    app,c,staff,_,report=setup(tmp_path)
    assert login(c,OWNER).status_code==200
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    aid,firm=staff.db.execute("SELECT id,firm_id FROM personal_accounts").fetchone()
    detail=staff.account_detail(aid)
    payload={"action":"extend","reason":"courtesy_extension","days":30,
             "expected_paid_until":detail["paid_until"],"operation_id":str(uuid4())}
    return app,c,staff,raw,aid,firm,payload,report["report_id"]

@pytest.mark.parametrize("origin",[None,"null","https://evil.example.invalid","https://license.example.invalid:444"])
@pytest.mark.parametrize("operation",["license","report","logout"])
def test_origin_denial_no_staff_mutation(tmp_path,origin,operation):
    app,c,staff,raw,aid,firm,payload,report_id=setup_owner(tmp_path)
    path={"license":f"/api/staff/accounts/{aid}/license","report":f"/api/staff/reports/{report_id}/status",
          "logout":"/api/staff/logout"}[operation]
    data={"license":payload,"report":{"status":"resolved"},"logout":{}}[operation]
    headers={"X-Court-Staff-CSRF":csrf_for(raw)}
    if origin is not None: headers["Origin"]=origin
    # An untrusted forwarding header never overrides the configured origin.
    if origin=="https://evil.example.invalid": headers["X-Forwarded-Host"]="evil.example.invalid"
    expiry_before=staff.db.execute("SELECT paid_until FROM firms WHERE id=?",(firm,)).fetchone()[0]
    state_before=staff.db.execute("SELECT status FROM support_reports WHERE id=?",(report_id,)).fetchone()[0]
    audit_before=staff.db.execute("SELECT COUNT(*) FROM staff_audit").fetchone()[0]
    response=c.post(path,base_url=BASE,headers=headers,json=data)
    assert response.status_code==403
    assert staff.db.execute("SELECT paid_until FROM firms WHERE id=?",(firm,)).fetchone()[0]==expiry_before
    assert staff.db.execute("SELECT status FROM support_reports WHERE id=?",(report_id,)).fetchone()[0]==state_before
    assert staff.db.execute("SELECT COUNT(*) FROM staff_audit").fetchone()[0]==audit_before
    assert staff.session(raw)

def test_owner_courtesy_grant_and_replay_are_not_payment(tmp_path):
    app,c,staff,raw,aid,firm,payload,_=setup_owner(tmp_path)
    path=f"/api/staff/accounts/{aid}/license"
    headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf_for(raw)}
    assert c.post(path,base_url=BASE,headers={"Origin":BASE},json=payload).status_code==401
    assert login(c,SUPPORT).status_code==200
    sr=c.get_cookie(COOKIE,domain="license.example.invalid").value
    assert c.post(path,base_url=BASE,headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf_for(sr)},json=payload).status_code==403
    app.config["TEST_STAFF_TIME"][0]+=30
    assert login(c,OWNER).status_code==200
    raw=c.get_cookie(COOKIE,domain="license.example.invalid").value
    headers={"Origin":BASE,"X-Court-Staff-CSRF":csrf_for(raw)}
    old=staff.account_detail(aid)["entitlement"]
    assert old["subscription_kind"]=="trial"
    first=c.post(path,base_url=BASE,headers=headers,json=payload)
    assert first.status_code==200
    assert c.post(path,base_url=BASE,headers=headers,json=payload).json==first.json
    assert c.post(path,base_url=BASE,headers=headers,json={**payload,"days":31}).status_code==409
    assert staff.db.execute("SELECT COUNT(*) FROM staff_license_operations").fetchone()[0]==1
    assert staff.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0
    assert staff.account_detail(aid)["entitlement"]==old
    actor={"role":"owner"}
    due=staff.dashboard_summary(actor)
    assert due["trial"]==1 and due["active_subscription"]==due["confirmed_unrefunded_rub"]==0
    # After an actual synthetically verified payment, an owner extension may
    # alter the entitlement deadline but never create another payment.
    now=staff.now()
    moment=datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None)
    store=app.config["STORE"]
    order="fixture-verified-payment"
    store.create_payment_order(order,firm,"fixture-shop","2000.00",30,now=moment)
    with patch("admincenter.storage._utcnow",return_value=moment):
        store.observe_order_payment(order,"fixture-shop",{
          "id":"fixture-pid-"+order,"status":"succeeded","paid":True,
          "metadata":{"order_id":order,"firm_id":str(firm)},
          "recipient":{"account_id":"fixture-shop"},"amount":{"value":"2000.00","currency":"RUB"},
          "payment_method":{"type":"sbp"}})
    paid=staff.account_detail(aid)
    assert paid["entitlement"]["subscription_kind"]=="paid"
    assert paid["entitlement"]["trial_status"]=="replaced"
    assert paid["entitlement"]["effective_until"]==paid["paid_until"]
    grant={**payload,"expected_paid_until":paid["paid_until"],"operation_id":str(uuid4())}
    assert c.post(path,base_url=BASE,headers=headers,json=grant).status_code==200
    assert staff.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==1
    after=staff.dashboard_summary(actor)
    assert after["confirmed_unrefunded_payments"]==1
    assert after["confirmed_unrefunded_rub"]==2000
    assert after["active_subscription"]==1 and after["trial"]==0
    assert staff.account_detail(aid)["orders"][0]["receipt_state"]=="unverified"
