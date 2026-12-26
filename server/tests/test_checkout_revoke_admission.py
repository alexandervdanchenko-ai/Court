"""Isolated exact a4b8 customer checkout admission reproduction, no provider."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4

import pytest
from flask import Flask
from admincenter.storage import Storage
from admincenter.accounts import register_accounts
from admincenter.personal_checkout import register_personal_checkout
from admincenter.web_auth import SESSION_COOKIE,csrf_for

BASE="https://court.example.invalid"
EMAIL="lawyer@example.invalid"
PW="synthetic-password-123"

@pytest.mark.parametrize("reason",["logout","password_reset"])
def test_revoked_browser_cannot_leave_unbound_pending_order(monkeypatch,reason):
    monkeypatch.setenv("COURTMON_LICENSE_MODE","development")
    monkeypatch.setenv("YOOKASSA_SHOP_ID","fixture-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY","fixture-secret")
    now=int(datetime.now(timezone.utc).timestamp())
    app=Flask(__name__);app.config["PUBLIC_BASE_URL"]=BASE
    sent=[];calls=[];password=PW
    store=Storage(":memory:")
    def provider(data,shop,secret,key):
        calls.append(key)
        return {"id":"fixture-pid-"+key,"recipient":{"account_id":shop},"metadata":data["metadata"],
                "amount":data["amount"],"status":"pending","paid":False,"payment_method":{"type":"sbp"},
                "confirmation":{"confirmation_url":"https://yookassa.ru/checkout/fixture"}}
    def no_fetch(*args): raise AssertionError("unexpected provider GET")
    app.config["YOOKASSA_CREATE"]=provider;app.config["YOOKASSA_FETCH"]=no_fetch
    register_accounts(app,store,lambda *a:sent.append(a),lambda:now)
    svc=app.config["ACCOUNTS"]
    register_personal_checkout(app,svc,lambda firm:{"payment_available":True,"price":"2000.00","period_days":30})
    c=app.test_client()
    def login():
        r=c.post("/api/account/browser/login",base_url=BASE,headers={"Origin":BASE},json={"email":EMAIL,"password":password})
        assert r.status_code==200
        return c.get_cookie(SESSION_COOKIE,domain="court.example.invalid").value
    try:
        assert c.post("/api/account/register",base_url=BASE,json={"email":EMAIL}).status_code==202
        assert c.post("/api/account/verify",base_url=BASE,json={"token":sent[-1][2],"password":PW}).status_code==200
        raw=login()
        order_id=str(uuid4())
        original=store.create_payment_order
        def interposed(*args,**kwargs):
            # Revocation commits after initial auth and before the order's
            # write transaction begins. This models another worker's logout.
            nonlocal password
            if reason=="logout": svc.logout(raw)
            else:
                email,reset=svc.challenge(EMAIL,"reset","fixture-reset")
                password=PW+"-new"
                svc.complete_challenge(reset,password,"reset","fixture-reset")
            return original(*args,**kwargs)
        monkeypatch.setattr(store,"create_payment_order",interposed)
        r=c.post("/api/account/checkout",base_url=BASE,headers={"Origin":BASE,"X-Court-CSRF":csrf_for(raw)},json={"order_id":order_id})
        assert r.status_code==401
        assert calls==[]
        orphan=store.payment_order(order_id)
        # Expected security invariant: revoked session should not create order.
        # If it exists, inspect recovery paths without ever dispatching provider.
        if orphan:
            assert orphan["provider_payment_id"] is None
            raw=login()
            monkeypatch.setattr(store,"create_payment_order",original)
            headers={"Origin":BASE,"X-Court-CSRF":csrf_for(raw)}
            new=c.post("/api/account/checkout",base_url=BASE,headers=headers,json={"order_id":str(uuid4())})
            assert new.status_code==409
            reconciliation=c.post("/api/account/checkout/"+order_id+"/reconcile",base_url=BASE,headers=headers,json={})
            assert reconciliation.status_code==502
            # After the safe provider idempotency window, retry also needs
            # manual reconciliation; never issue a speculative provider order.
            prior=(datetime.now(timezone.utc)-timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            store.conn.execute("UPDATE payment_orders SET created_at=? WHERE order_id=?",(prior,order_id));store.conn.commit()
            retry=c.post("/api/account/checkout",base_url=BASE,headers=headers,json={"order_id":order_id})
            assert retry.status_code==409
            assert calls==[]
            print("REPRODUCED: revoked request 401, unbound pending order; new 409; reconcile502; aged retry409; provider calls0")
        assert orphan is None
        # The reauthenticated customer may reuse the same idempotency ID:
        # only one pending order exists and both observations use identical ID.
        monkeypatch.setattr(store,"create_payment_order",original)
        raw=login()
        headers={"Origin":BASE,"X-Court-CSRF":csrf_for(raw)}
        for _ in range(2):
            legitimate=c.post("/api/account/checkout",base_url=BASE,headers=headers,json={"order_id":order_id})
            assert legitimate.status_code==200 and legitimate.json["state"]=="pending"
        assert calls==[order_id,order_id]
        assert store.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0]==1
        assert store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0
    finally:
        store.close_current()
