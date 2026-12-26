"""Synthetic payment GET, missed webhook, refund hold, and operator resolution."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from test_personal_accounts import _register, _login, _auth, EMAIL, PASSWORD
from admincenter import create_app
from admincenter.reconciliation import reconcile_batch
from admincenter.renew import run_auto_renew


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-secret")
    sent, payments, fetches = [], {}, []
    def fetch(pid, shop, secret):
        fetches.append(pid)
        assert shop == "shop" and secret == "synthetic-secret"
        return payments[pid]
    app = create_app(tmp_path/"test.db", account_mailer=lambda *a: sent.append(a), yookassa_fetch=fetch)
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    _register((c,svc,sent,None),"other@example.invalid")
    owner = _auth(_login(c).get_json()["token"])
    other = _auth(_login(c,"other@example.invalid").get_json()["token"])
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",(EMAIL,)).fetchone()[0]
    oid = str(uuid.uuid4())
    order = svc.st.create_payment_order(oid,firm,"shop","999.00",30)
    pid = "payment-" + oid
    payments[pid] = {"id":pid,"recipient":{"account_id":"shop"},"amount":{"value":"999.00","currency":"RUB"},
                     "metadata":{"firm_id":str(firm),"order_id":oid},"status":"pending","paid":False,"payment_method":{"type":"sbp"}}
    svc.st.apply_order_payment(oid,"shop",payments[pid])
    return c,svc,owner,other,firm,oid,pid,payments,fetches


def _desktop(c):
    return c.post("/api/account/desktop/login",json={"email":EMAIL,"password":PASSWORD,
                     "install_id":"synthetic-computer-123"}).get_json()


def test_missed_webhook_reconcile_and_refund_hold(env):
    c,svc,owner,other,firm,oid,pid,payments,fetches = env
    before = svc.st.firm(firm)["paid_until"]
    path = "/api/account/checkout/" + oid + "/reconcile"
    assert c.post(path,headers=other).status_code == 404 and not fetches
    assert c.post(path).status_code == 401
    assert c.post(path,headers=owner).get_json()["state"] == "pending"
    payments[pid].update(status="succeeded",paid=True)
    assert c.post(path,headers=owner).get_json()["state"] == "credited"
    after = svc.st.firm(firm)["paid_until"]
    [(received,)] = svc.db.execute("SELECT received_at FROM payments WHERE firm_id=?", (firm,)).fetchall()
    assert datetime.fromisoformat(received) < datetime.fromisoformat(before)
    assert datetime.fromisoformat(after) == datetime.fromisoformat(received) + timedelta(days=30)
    assert c.post(path,headers=owner).get_json()["state"] == "credited"
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    d = _desktop(c)
    assert d["state"] == "active"
    # A webhook claims refund but provider shows zero: no hold.
    note = {"event":"refund.succeeded","object":{"payment_id":pid,"amount":{"value":"999.00","currency":"RUB"}}}
    assert c.post("/api/webhook/yookassa",json=note).status_code == 409
    assert not svc.st.payment_review_pending(firm)
    payments[pid]["refunded_amount"] = {"value":"100.00","currency":"RUB"}
    assert c.post("/api/webhook/yookassa",json=note).status_code == 200
    assert c.post("/api/webhook/yookassa",json=note).status_code == 200
    assert svc.st.payment_review_pending(firm)
    assert c.get("/api/account/me",headers=owner).get_json()["payment_review"] is True
    assert c.get("/api/account/me",headers=owner).get_json()["active"] is False
    result = c.post("/api/account/desktop/lease",headers=_auth(d["token"]),
                    json={"install_id":"synthetic-computer-123"})
    assert result.get_json()["state"] == "subscription_inactive"
    assert c.get("/api/account/checkout/"+oid,headers=owner).get_json()["state"] == "refunded"
    assert svc.st.firm(firm)["paid_until"] == after  # do not silently subtract arbitrary days
    svc.st.set_status(firm,"blocked")
    assert svc.st.resolve_payment_review(oid,"Проверена задолженность и остаток срока")
    assert not svc.st.payment_review_pending(firm)
    assert svc.st.firm(firm)["status"] == "blocked"
    assert c.post("/api/webhook/yookassa",json=note).status_code == 200
    assert not svc.st.payment_review_pending(firm)  # repeated event does not reopen resolved hold
    payments[pid]["refunded_amount"]["value"] = "999.00"
    assert c.post("/api/webhook/yookassa",json=note).status_code == 200
    assert svc.st.payment_review_pending(firm)  # larger refund does reopen


def test_pre_credit_refund_and_stale_observation_cannot_grant_subscription(env):
    c,svc,owner,other,firm,oid,pid,payments,fetches = env
    before = svc.st.firm(firm)["paid_until"]
    payments[pid].update(status="succeeded",paid=True,refunded_amount={"value":"999.00","currency":"RUB"})
    path = "/api/account/checkout/" + oid + "/reconcile"
    assert c.post(path,headers=owner).get_json()["state"] == "refunded"
    assert not svc.st.payment_review_pending(firm)  # nothing was credited
    payments[pid]["refunded_amount"]["value"] = "0.00"
    assert c.post(path,headers=owner).status_code == 502
    assert svc.st.firm(firm)["paid_until"] == before
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0


def test_batch_verifies_id_and_reserves_cooldown(env):
    c,svc,owner,other,firm,oid,pid,payments,fetches = env
    moment = datetime.now(timezone.utc).replace(tzinfo=None)
    def wrong(pid,shop,secret):
        fetches.append(pid)
        return {**payments[pid],"id":"wrong"}
    first = reconcile_batch(svc.st,wrong,now=moment)
    assert first["results"] == [{"order_id":oid,"error":"requires_reconciliation"}]
    assert not reconcile_batch(svc.st,wrong,now=moment)["results"]
    assert fetches == [pid]
    payments[pid].update(status="canceled")
    second = reconcile_batch(svc.st,lambda p,*_:payments[p],now=moment+timedelta(minutes=6))
    assert second["results"][0]["provider_status"] == "canceled"
    assert not reconcile_batch(svc.st,wrong,now=moment+timedelta(hours=1))["results"]
