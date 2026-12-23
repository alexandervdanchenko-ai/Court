"""Explicit paid-user recurring consent and cancellation race, synthetic provider only."""
import json
import uuid
from datetime import datetime, timedelta

import pytest

from test_personal_accounts import _register, _login, _auth, EMAIL, PASSWORD
from admincenter import create_app
from admincenter.renew import run_auto_renew
from admincenter.storage import Storage


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID","shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY","synthetic-secret")
    sent = []
    app = create_app(tmp_path/"test.db",account_mailer=lambda *a: sent.append(a))
    c,svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    _register((c,svc,sent,None),"other@example.invalid")
    owner = _auth(_login(c).get_json()["token"])
    other = _auth(_login(c,"other@example.invalid").get_json()["token"])
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",(EMAIL,)).fetchone()[0]
    return c,svc,owner,other,firm


def saved_payment(svc,firm,method="synthetic-pm",amount="2000.00"):
    oid = str(uuid.uuid4())
    order = svc.st.create_payment_order(oid,firm,"shop",amount,30,save_method=True)
    return svc.st.apply_order_payment(oid,"shop",{"id":"pay-"+oid,
        "recipient":{"account_id":"shop"},"amount":{"value":amount,"currency":"RUB"},
        "metadata":{"firm_id":str(firm),"order_id":oid},"status":"succeeded","paid":True,
        "payment_method":{"type":"sbp","id":method,"saved":True}},credit=True)


def quote(c,owner):
    p = c.get("/api/account/me",headers=owner).get_json()
    return {"enabled":True,"amount":p["price_rub"],"period_days":p["period_days"],"paid_until":p["paid_until"]}


def enable(c,svc,owner,firm,amount="2000.00"):
    saved_payment(svc,firm,amount=amount)
    assert c.post("/api/account/autorenew",headers=owner,json=quote(c,owner)).status_code == 200
    return datetime.fromisoformat(svc.st.firm(firm)["paid_until"])


def response(data,shop,key):
    return {"id":"renew-"+key,"recipient":{"account_id":shop},"amount":data["amount"],
            "metadata":data["metadata"],"status":"succeeded","paid":True,"payment_method":{"type":"sbp","id":data["payment_method_id"]}}


def test_explicit_consent_quote_and_due(env):
    c,svc,owner,other,firm = env
    path = "/api/account/autorenew"
    assert c.post(path,json={"enabled":False}).status_code == 401
    assert c.post(path,headers=owner,json=quote(c,owner)).status_code == 409
    saved_payment(svc,firm)
    assert c.get("/api/account/me",headers=owner).get_json()["auto_renew"] is False
    assert c.post(path,headers=other,json=quote(c,owner)).status_code == 409
    assert c.post(path,headers=owner,json={**quote(c,owner),"amount":"1.00"}).status_code == 409
    assert c.post(path,headers=owner,json={**quote(c,owner),"firm_id":firm}).status_code == 400
    assert c.post(path,headers=owner,json=quote(c,owner)).get_json()["auto_renew"] is True
    assert c.post(path,headers=owner,json=quote(c,owner)).status_code == 200
    assert svc.db.execute("SELECT COUNT(*) FROM personal_renew_consents").fetchone()[0] == 1
    paid = datetime.fromisoformat(svc.st.firm(firm)["paid_until"])
    calls = []
    def create(data,shop,secret,key):
        calls.append(data)
        return response(data,shop,key)
    assert run_auto_renew(svc.st,create,now=paid-timedelta(seconds=1)) == []
    assert not calls
    assert run_auto_renew(svc.st,create,now=paid)[0]["status"] == "succeeded"
    assert len(calls) == 1 and calls[0]["amount"]["value"] == "2000.00"
    assert run_auto_renew(svc.st,create,now=paid) == []
    assert len(calls) == 1
    assert c.post(path,headers=owner,json={"enabled":False}).get_json()["auto_renew"] is False
    assert svc.db.execute("SELECT revoked_at FROM personal_renew_consents").fetchone()[0]
    with pytest.raises(ValueError):
        svc.st.set_auto_renew(firm,True)


def test_method_change_and_tariff_change_require_new_consent(env):
    c,svc,owner,other,firm = env
    # An existing legacy 999-RUB consent must not authorize the new 2000-RUB price.
    tariff = json.loads(svc.st.firm(firm)["tariff"])
    tariff["price"] = "999.00"
    svc.db.execute("UPDATE firms SET tariff=? WHERE id=?",(json.dumps(tariff),firm))
    svc.db.commit()
    assert c.get("/api/account/me",headers=owner).get_json()["price_rub"] == "999.00"
    paid = enable(c,svc,owner,firm,amount="999.00")
    tariff["price"] = "2000.00"
    svc.db.execute("UPDATE firms SET tariff=? WHERE id=?",(json.dumps(tariff),firm))
    svc.db.commit()
    assert c.get("/api/account/me",headers=owner).get_json()["auto_renew"] is False
    assert run_auto_renew(svc.st,lambda *a:pytest.fail("unapproved tariff"),now=paid)[0]["status"] == "consent_required"
    tariff["price"]="999.00"
    svc.db.execute("UPDATE firms SET tariff=? WHERE id=?",(json.dumps(tariff),firm))
    svc.db.commit()
    saved_payment(svc,firm,"different-method")
    assert svc.st.firm(firm)["auto_renew"] == 0
    assert svc.db.execute("SELECT revoked_at FROM personal_renew_consents").fetchone()[0]


def test_opt_out_after_snapshot_before_claim_prevents_network(env, monkeypatch):
    c,svc,owner,other,firm = env
    paid = enable(c,svc,owner,firm)
    orig = svc.st.begin_renew_payment
    def race(*a,**k):
        other_connection = Storage(svc.st.path)
        try:
            other_connection.set_personal_auto_renew(firm,False)
        finally:
            other_connection.conn.close()
        return orig(*a,**k)
    monkeypatch.setattr(svc.st,"begin_renew_payment",race)
    result = run_auto_renew(svc.st,lambda *a:pytest.fail("revoked consent"),now=paid)
    assert result[0]["skipped"] and not svc.st.firm(firm)["auto_renew"]


def test_opt_out_after_claim_before_provider_prevents_network(env, monkeypatch):
    c,svc,owner,other,firm = env
    paid = enable(c,svc,owner,firm)
    orig = svc.st.create_payment_order
    def race(*a,**k):
        result = orig(*a,**k)
        svc.st.set_personal_auto_renew(firm,False)
        return result
    monkeypatch.setattr(svc.st,"create_payment_order",race)
    result = run_auto_renew(svc.st,lambda *a:pytest.fail("revoked consent"),now=paid)
    assert result[0]["status"] == "authorization_changed"


def test_already_submitted_attempt_can_settle_after_optout(env):
    c,svc,owner,other,firm = env
    paid = enable(c,svc,owner,firm)
    def create(data,shop,secret,key):
        svc.st.set_personal_auto_renew(firm,False)
        return response(data,shop,key)
    assert run_auto_renew(svc.st,create,now=paid)[0]["status"] == "succeeded"
    assert svc.st.firm(firm)["auto_renew"] == 0
    assert run_auto_renew(svc.st,lambda *a:pytest.fail("opted out"),now=paid+timedelta(days=31)) == []


def test_uncertain_manual_order_prevents_competing_autocharge(env):
    c,svc,owner,other,firm = env
    paid = enable(c,svc,owner,firm)
    svc.st.create_payment_order(str(uuid.uuid4()),firm,"shop","2000.00",30,now=paid-timedelta(minutes=1))
    result = run_auto_renew(svc.st,lambda *a:pytest.fail("uncertain manual order"),now=paid)
    assert result[0]["skipped"]

def test_unknown_saved_method_cannot_autorenew(env):
    c,svc,owner,other,firm=env
    paid=enable(c,svc,owner,firm)
    svc.db.execute("UPDATE firms SET saved_payment_method_type=NULL WHERE id=?",(firm,))
    svc.db.commit()
    assert c.get("/api/account/me",headers=owner).get_json()["saved_payment_method"] is False
    assert c.get("/api/account/me",headers=owner).get_json()["auto_renew"] is False
    assert c.post("/api/account/autorenew",headers=owner,json=quote(c,owner)).status_code==409
    calls=[]
    result=run_auto_renew(svc.st,lambda *a:calls.append(a),now=paid)
    assert result[0]["status"]=="consent_required" and not calls


def test_wrong_sbp_saved_method_cannot_credit_renewal(env):
    c,svc,owner,other,firm=env
    paid=enable(c,svc,owner,firm)
    before=svc.st.firm(firm)["paid_until"]
    def create(data,shop,secret,key):
        wrong=response(data,shop,key)
        wrong["payment_method"]={"type":"sbp","id":"other-synthetic-binding"}
        return wrong
    result=run_auto_renew(svc.st,create,now=paid)
    assert result[0]["status"]=="failed"
    assert svc.st.firm(firm)["paid_until"]==before


@pytest.mark.parametrize("method", [123, {"unexpected": "object"}, " " , "x"*257])
def test_invalid_saved_method_cannot_be_authorized(env, method):
    c,svc,owner,other,firm=env
    saved_payment(svc,firm,method)
    assert svc.st.firm(firm)["saved_payment_method_id"] is None
    assert c.get("/api/account/me",headers=owner).get_json()["saved_payment_method"] is False
    assert c.post("/api/account/autorenew",headers=owner,json=quote(c,owner)).status_code==409
