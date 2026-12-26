"""Authenticated hosted checkout; provider is synthetic, never real money."""
import copy
import uuid
from datetime import datetime, timedelta, timezone

from test_personal_accounts import _register, _login, _auth, EMAIL, PASSWORD
from admincenter import create_app


def test_personal_checkout_idempotence_and_provider_credit(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-secret")
    calls, sent, provider = [], [], {}
    def create(data, shop, secret, key):
        calls.append((copy.deepcopy(data), key))
        assert shop == "synthetic-shop" and secret == "synthetic-secret"
        return provider.setdefault(key, {"id": "p-" + key, "recipient": {"account_id": shop},
            "metadata": data["metadata"], "amount": data["amount"], "status": "pending", "paid": False, "payment_method": {"type":"sbp"},
            "confirmation": {"confirmation_url": "https://yookassa.ru/checkout/test"}})
    def fetch(pid, shop, secret):
        return next(v for v in provider.values() if v["id"] == pid)
    app = create_app(tmp_path / "test.db", account_mailer=lambda *args: sent.append(args),
                     yookassa_create=create, yookassa_fetch=fetch, public_base_url="https://license.example.invalid")
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c, svc, sent, None))
    _register((c, svc, sent, None), "other@example.invalid")
    token = _login(c).get_json()["token"]
    other = _login(c, "other@example.invalid").get_json()["token"]
    desktop = c.post("/api/account/desktop/login", json={"email": EMAIL, "password": PASSWORD,
                      "install_id": "test-desktop-12345678"}).get_json()["token"]
    order_id = str(uuid.uuid4())
    path = "/api/account/checkout"
    body = {"order_id": order_id}
    assert c.post(path, json=body).status_code == 401
    assert c.post(path, json=body, headers=_auth(desktop)).status_code == 401
    assert c.post(path, json={**body, "amount": "1"}, headers=_auth(token)).status_code == 400
    assert not calls
    profile_before = c.get("/api/account/me", headers=_auth(token)).get_json()
    r = c.post(path, json=body, headers=_auth(token))
    assert r.status_code == 200 and r.get_json()["state"] == "pending"
    assert r.get_json()["confirmation_url"].startswith("https://yookassa.ru/")
    assert calls[0][0]["amount"] == {"value": "2000.00", "currency": "RUB"}
    assert calls[0][0]["confirmation"]["return_url"] == "https://license.example.invalid/account/payment-return"
    assert calls[0][0]["payment_method_data"]=={"type":"sbp"}
    assert "save_payment_method" not in calls[0][0]
    assert c.post(path, json=body, headers=_auth(token)).status_code == 200
    assert calls[0] == calls[1]
    assert c.post(path, json=body, headers=_auth(other)).status_code == 409
    assert c.get(path + "/" + order_id, headers=_auth(other)).status_code == 404
    assert c.post(path, json={**body, "save_payment_method": True}, headers=_auth(token)).status_code == 409
    assert c.get("/account/payment-return").status_code == 200
    assert c.get("/api/account/me", headers=_auth(token)).get_json() == profile_before
    note = {"event": "payment.succeeded", "object": {"id": "p-" + order_id}}
    assert c.post("/api/webhook/yookassa", json=note).status_code == 200
    assert c.get(path + "/" + order_id, headers=_auth(token)).get_json()["state"] == "pending"
    payment = provider[order_id]
    payment.update(status="succeeded", paid=True, amount={"value":"1.00","currency":"RUB"})
    assert c.post("/api/webhook/yookassa", json=note).status_code == 400
    payment["amount"]["value"] = "2000.00"
    payment["payment_method"]={"type":"bank_card","id":"synthetic-card","saved":True}
    assert c.post("/api/webhook/yookassa",json=note).status_code==400
    assert c.get("/api/account/me",headers=_auth(token)).get_json()==profile_before
    payment["payment_method"]={"type":"sbp"}
    assert c.post("/api/webhook/yookassa", json=note).status_code == 200
    assert c.post("/api/webhook/yookassa", json=note).status_code == 200
    paid = c.get("/api/account/me", headers=_auth(token)).get_json()["paid_until"]
    [(received,)] = svc.db.execute("SELECT received_at FROM payments").fetchall()
    credited_at = datetime.fromisoformat(received).replace(tzinfo=timezone.utc)
    assert credited_at < datetime.fromisoformat(profile_before["paid_until"])
    assert datetime.fromisoformat(paid) == credited_at + timedelta(days=30)
    assert c.get(path + "/" + order_id, headers=_auth(token)).get_json()["state"] == "credited"
    assert c.post(path, json=body, headers=_auth(token)).get_json()["state"] == "credited"
    assert len(calls) == 2

    # A previously issued 999-RUB order is immutable even when the current
    # tariff is changed for a future subscription. Credit the old exact amount
    # without changing or charging the new price.
    legacy_firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?",
                                 ("other@example.invalid",)).fetchone()[0]
    tariff = {"blocks": [], "seats": 1, "period_days": 30, "price": "999.00"}
    import json
    svc.db.execute("UPDATE firms SET tariff=? WHERE id=?", (json.dumps(tariff), legacy_firm))
    svc.db.commit()
    legacy_order = str(uuid.uuid4())
    assert c.post(path, json={"order_id": legacy_order}, headers=_auth(other)).status_code == 200
    assert calls[-1][0]["amount"]["value"] == "999.00"
    tariff["price"] = "2000.00"
    svc.db.execute("UPDATE firms SET tariff=? WHERE id=?", (json.dumps(tariff), legacy_firm))
    svc.db.commit()
    assert c.get("/api/account/me", headers=_auth(other)).get_json()["price_rub"] == "2000.00"
    legacy_payment = provider[legacy_order]
    legacy_payment.update(status="succeeded", paid=True)
    legacy_note = {"event": "payment.succeeded", "object": {"id": "p-" + legacy_order}}
    assert c.post("/api/webhook/yookassa", json=legacy_note).status_code == 200
    assert svc.st.payment_order(legacy_order)["amount"] == "999.00"
    assert svc.st.payment_order(legacy_order)["credited_until"] is not None


def test_checkout_requires_configured_https_and_rejects_foreign_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-secret")
    calls, sent = [], []
    def create(data, shop, secret, key):
        calls.append(data)
        return {"id": "p-" + key, "recipient": {"account_id": shop}, "metadata": data["metadata"],
                "amount": data["amount"], "status": "pending", "paid": False, "payment_method": {"type":"sbp"},
                "confirmation": {"confirmation_url": "https://yookassa.ru.evil.invalid/"}}
    app = create_app(tmp_path / "test.db", account_mailer=lambda *args: sent.append(args),
                     yookassa_create=create)
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c, svc, sent, None))
    auth = _auth(_login(c).get_json()["token"])
    body = {"order_id": str(uuid.uuid4()), "save_payment_method": False}
    assert c.post("/api/account/checkout", json=body, headers=auth).status_code == 503
    assert not calls
    app.config["PUBLIC_BASE_URL"] = "https://license.example.invalid"
    assert c.post("/api/account/checkout", json={**body,"save_payment_method":True}, headers=auth).status_code == 409
    assert not calls
    response = c.post("/api/account/checkout", json=body, headers=auth)
    assert response.status_code == 502 and "evil.invalid" not in response.get_data(as_text=True)
    assert "save_payment_method" not in calls[0]


def test_checkout_caps_new_orders_and_provider_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic")
    calls, sent = [], []
    def create(data, shop, secret, key):
        calls.append(key)
        return {"id":"p-"+key, "recipient":{"account_id":shop}, "metadata":data["metadata"],
                "amount":data["amount"], "status":"pending", "paid":False,"payment_method":{"type":"sbp"},
                "confirmation":{"confirmation_url":"https://yookassa.ru/checkout/test"}}
    app = create_app(tmp_path/"test.db", account_mailer=lambda *args: sent.append(args),
                     yookassa_create=create, public_base_url="https://license.example.invalid")
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    _register((c,svc,sent,None), "other@example.invalid")
    auth = _auth(_login(c).get_json()["token"])
    other = _auth(_login(c,"other@example.invalid").get_json()["token"])
    path = "/api/account/checkout"
    ids = [str(uuid.uuid4()) for _ in range(6)]
    for key in ids[:5]:
        assert c.post(path,json={"order_id":key},headers=auth).status_code == 200
    assert c.post(path,json={"order_id":ids[5]},headers=auth).status_code == 429
    for _ in range(7):
        assert c.post(path,json={"order_id":ids[0]},headers=auth).status_code == 200
    assert c.post(path,json={"order_id":ids[0]},headers=auth).status_code == 429
    assert len(calls) == 12
    assert c.post(path,json={"order_id":ids[5]},headers=other).status_code == 200


def test_new_order_limit_serialized_between_workers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from admincenter.storage import Storage, CheckoutRateLimit
    sent = []
    app = create_app(tmp_path/"test.db",account_mailer=lambda *a: sent.append(a))
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    for _ in range(4):
        svc.st.create_payment_order(str(uuid.uuid4()),firm,"shop","2000.00",30,personal_limit=True)
    barrier = Barrier(2)
    def create():
        st = Storage(tmp_path/"test.db")
        try:
            barrier.wait(timeout=10)
            try:
                st.create_payment_order(str(uuid.uuid4()),firm,"shop","2000.00",30,personal_limit=True)
                return "created"
            except CheckoutRateLimit:
                return "limited"
        finally:
            st.conn.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b = pool.submit(create),pool.submit(create)
        assert sorted([a.result(timeout=15),b.result(timeout=15)]) == ["created","limited"]
