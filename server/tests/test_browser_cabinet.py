"""Browser cookies, CSRF, session rotation and account order isolation."""
import re
import uuid

from test_personal_accounts import _register, _login, EMAIL, PASSWORD
from admincenter import create_app
from admincenter.web_auth import SESSION_COOKIE

BASE = "https://license.example.invalid"


def browser_login(c, email=EMAIL):
    return c.post("/api/account/browser/login", base_url=BASE,
                  headers={"Origin": BASE}, json={"email": email, "password": PASSWORD})


def csrf(c):
    page = c.get("/account", base_url=BASE)
    return re.search(r'name="court-csrf" content="([a-f0-9]{64})"', page.text).group(1)


def test_browser_session_cookie_csrf_rotation(tmp_path):
    sent = []
    app = create_app(tmp_path / "test.db", public_base_url=BASE, account_mailer=lambda *a: sent.append(a))
    c = app.test_client()
    svc = app.config["ACCOUNTS"]
    from registration_policy_fixture import enable
    enable(svc)
    _register((c,svc,sent,None))
    assert c.post("/api/account/browser/login", base_url=BASE, json={"email":EMAIL,"password":PASSWORD}).status_code == 403
    assert c.post("/api/account/browser/login", base_url=BASE, headers={"Origin":"https://evil.invalid"}, json={"email":EMAIL,"password":PASSWORD}).status_code == 403
    desktop = c.post("/api/account/desktop/login", json={"email":EMAIL,"password":PASSWORD,"install_id":"desktop-test-12345"}).get_json()["token"]
    r = browser_login(c)
    assert r.status_code == 200 and r.json == {"ok":True}
    cookie = r.headers["Set-Cookie"]
    assert SESSION_COOKIE in cookie and all(s in cookie for s in ("Secure","HttpOnly","SameSite=Lax","Path=/"))
    assert "Domain=" not in cookie
    raw = c.get_cookie(SESSION_COOKIE, domain="license.example.invalid").value
    assert raw not in c.get("/account", base_url=BASE).text
    token = csrf(c)
    assert c.get("/api/account/me", base_url=BASE).json["email"] == EMAIL
    assert c.post("/api/account/autorenew", base_url=BASE, json={"enabled":False}).status_code == 401
    assert c.post("/api/account/logout", base_url=BASE, json={}, headers={"X-Court-CSRF":"é"}).status_code == 401
    assert c.post("/api/account/autorenew", base_url=BASE, json={"enabled":False}, headers={"X-Court-CSRF":token}).status_code == 200
    assert c.get("/api/account/me", base_url=BASE, headers={"Authorization":"Bearer wrong"}).status_code == 401
    assert browser_login(c).status_code == 200 and svc.session(raw) is None
    assert c.post("/api/account/logout", base_url=BASE, json={}, headers={"X-Court-CSRF":token}).status_code == 401
    assert c.post("/api/account/desktop/lease", json={"install_id":"desktop-test-12345"}, headers={"Authorization":"Bearer "+desktop}).status_code == 200
    assert c.post("/api/account/logout", base_url=BASE, json={}, headers={"X-Court-CSRF":csrf(c)}).status_code == 200
    assert c.get("/api/account/me", base_url=BASE).status_code == 401


def test_browser_order_history_and_hosted_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("YOOKASSA_SHOP_ID","synthetic")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY","synthetic-secret")
    sent = []
    def create(data, shop, secret, key):
        return {"id":"p-"+key, "recipient":{"account_id":shop}, "metadata":data["metadata"],
                "amount":data["amount"],"status":"pending","paid":False,"payment_method":{"type":"sbp"},
                "confirmation":{"confirmation_url":"https://yookassa.ru/checkout/test"}}
    app = create_app(tmp_path / "test.db", public_base_url=BASE, account_mailer=lambda *a:sent.append(a),
                     yookassa_create=create)
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    from registration_policy_fixture import enable
    enable(svc)
    _register((c,svc,sent,None))
    _register((c,svc,sent,None),"other@example.invalid")
    assert browser_login(c).status_code == 200
    order = {"order_id":str(uuid.uuid4()),"save_payment_method":True}
    assert c.post("/api/account/checkout", base_url=BASE, json=order).status_code == 401
    r = c.post("/api/account/checkout", base_url=BASE, json=order, headers={"X-Court-CSRF":csrf(c)})
    assert r.status_code == 409, r.json
    assert c.get("/api/account/orders", base_url=BASE).json == {"orders":[]}
    assert svc.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 0
    # Valid manual SBP still works; never save the payment method.
    order["save_payment_method"] = False
    r = c.post("/api/account/checkout", base_url=BASE, json=order, headers={"X-Court-CSRF":csrf(c)})
    assert r.status_code == 200, r.json
    assert c.post("/api/account/checkout", base_url=BASE,
                  json={"order_id":str(uuid.uuid4())},
                  headers={"X-Court-CSRF":csrf(c)}).status_code == 409
    assert c.post("/api/account/checkout", base_url=BASE, json=order,
                  headers={"X-Court-CSRF":csrf(c)}).status_code == 200
    orders = c.get("/api/account/orders", base_url=BASE).json["orders"]
    assert len(orders)==1 and orders[0]["order_id"]==order["order_id"] and orders[0]["state"]=="pending"
    assert orders[0]["save_payment_method"] is False and "provider_payment_id" not in orders[0]
    assert browser_login(c,"other@example.invalid").status_code == 200
    assert c.get("/api/account/orders", base_url=BASE).json == {"orders":[]}
    assert c.get("/api/account/checkout/"+order["order_id"],base_url=BASE).status_code==404
    assert browser_login(c).status_code == 200
    assert c.get("/api/account/orders", base_url=BASE).json["orders"][0]["order_id"]==order["order_id"]
