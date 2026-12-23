"""Authenticated hosted checkout; provider is synthetic, never real money."""
import copy
import uuid
from datetime import datetime, timedelta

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
            "metadata": data["metadata"], "amount": data["amount"], "status": "pending", "paid": False,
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
    assert calls[0][0]["amount"] == {"value": "999.00", "currency": "RUB"}
    assert calls[0][0]["confirmation"]["return_url"] == "https://license.example.invalid/account/payment-return"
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
    payment["amount"]["value"] = "999.00"
    assert c.post("/api/webhook/yookassa", json=note).status_code == 200
    assert c.post("/api/webhook/yookassa", json=note).status_code == 200
    paid = c.get("/api/account/me", headers=_auth(token)).get_json()["paid_until"]
    assert datetime.fromisoformat(paid) == datetime.fromisoformat(profile_before["paid_until"]) + timedelta(days=30)
    assert c.get(path + "/" + order_id, headers=_auth(token)).get_json()["state"] == "credited"
    assert c.post(path, json=body, headers=_auth(token)).get_json()["state"] == "credited"
    assert len(calls) == 2


def test_checkout_requires_configured_https_and_rejects_foreign_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-secret")
    calls, sent = [], []
    def create(data, shop, secret, key):
        calls.append(data)
        return {"id": "p-" + key, "recipient": {"account_id": shop}, "metadata": data["metadata"],
                "amount": data["amount"], "status": "pending", "paid": False,
                "confirmation": {"confirmation_url": "https://yookassa.ru.evil.invalid/"}}
    app = create_app(tmp_path / "test.db", account_mailer=lambda *args: sent.append(args),
                     yookassa_create=create)
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c, svc, sent, None))
    auth = _auth(_login(c).get_json()["token"])
    body = {"order_id": str(uuid.uuid4()), "save_payment_method": True}
    assert c.post("/api/account/checkout", json=body, headers=auth).status_code == 503
    assert not calls
    app.config["PUBLIC_BASE_URL"] = "https://license.example.invalid"
    response = c.post("/api/account/checkout", json=body, headers=auth)
    assert response.status_code == 502 and "evil.invalid" not in response.get_data(as_text=True)
    assert calls[0]["save_payment_method"] is True
