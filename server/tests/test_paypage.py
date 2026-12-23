"""Публичная страница оплаты: ссылка фирмы, создание платежа ЮKassa и отсутствие самостоятельного продления."""
import sqlite3
import sys
import uuid
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import admin_tool  # noqa: E402
from admincenter import create_app  # noqa: E402
from admincenter.storage import Storage  # noqa: E402
from admincenter.yookassa import create_payment  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "paypage.db"
    st = Storage(db)
    firm_id = st.create_firm("ООО Ромашка", seats=3, days=10, period_days=45, price="1990.00")
    token = st.firm(firm_id)["pay_token"]
    calls = []

    def fake_create(payment_data, shop_id, secret_key, idempotence_key):
        calls.append({
            "payment_data": payment_data,
            "shop_id": shop_id,
            "secret_key": secret_key,
            "idempotence_key": idempotence_key,
        })
        return {"id": "pay-created-" + str(len(calls)), "confirmation": {"confirmation_url": "https://yookassa.test/confirm"},
                "amount": payment_data["amount"], "metadata": payment_data["metadata"],
                "recipient": {"account_id": shop_id}, "status": "pending", "paid": False}

    app = create_app(db, yookassa_create=fake_create, public_base_url="https://license.example.test/")
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "shop-1")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "secret-1")
    return app.test_client(), st, firm_id, token, calls


def _payments(st):
    return [dict(r) for r in st.conn.execute("SELECT * FROM payments ORDER BY id").fetchall()]


def test_pay_page_shows_firm_tariff_and_paid_until_without_private_data(env):
    client, st, firm_id, token, _ = env
    activation_key = st.issue_key(firm_id)
    st.bind_installation("private-install", firm_id, activation_key, "PRIVATE-PC")
    firm = st.firm(firm_id)

    r = client.get(f"/pay/{token}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "ООО Ромашка" in html
    assert "45 дн." in html and "1990.00 ₽" in html and "Рабочих мест" in html
    assert firm["paid_until"] in html and "Оплатить" in html
    assert activation_key not in html and "private-install" not in html and "PRIVATE-PC" not in html
    normalized = " ".join(html.split())
    assert "Если оплата прошла, а срок не изменился — подождите минуту и обновите страницу." in normalized


def test_pay_page_escapes_firm_name(env):
    client, st, _, _, _ = env
    firm_id = st.create_firm("<script>alert('x')</script>", price="100.00")
    token = st.firm(firm_id)["pay_token"]
    html = client.get(f"/pay/{token}").get_data(as_text=True)
    assert "<script>alert('x')</script>" not in html
    assert "&lt;script&gt;alert(&#39;x&#39;)&lt;/script&gt;" in html


def test_pay_page_invalid_token_is_404(env):
    client, _, _, _, calls = env
    assert client.get("/pay/not-a-real-token").status_code == 404
    assert client.post("/pay/not-a-real-token/create").status_code == 404
    assert calls == []


def test_pay_page_without_price_has_contact_text_and_no_button(env):
    client, st, _, _, _ = env
    firm_id = st.create_firm("Фирма без цены", period_days=30)
    token = st.firm(firm_id)["pay_token"]
    r = client.get(f"/pay/{token}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Свяжитесь с разработчиком" in html
    assert "<button" not in html and "<form" not in html


def test_create_uses_tariff_and_redirects_to_yookassa(env):
    client, st, firm_id, token, calls = env
    before = st.firm(firm_id)["paid_until"]

    # Данные формы не участвуют в сумме, периоде или привязке платежа.
    r = client.post(f"/pay/{token}/create", data={"price": "0.01", "period_days": "1", "firm_id": "999"})
    assert r.status_code == 302
    assert r.headers["Location"] == "https://yookassa.test/confirm"
    assert len(calls) == 1
    call = calls[0]
    assert call["shop_id"] == "shop-1" and call["secret_key"] == "secret-1"
    assert call["payment_data"] == {
        "amount": {"value": "1990.00", "currency": "RUB"},
        "confirmation": {
            "type": "redirect",
            "return_url": f"https://license.example.test/pay/{token}",
        },
        "capture": True,
        "description": "CourtMonitor: подписка ООО Ромашка (45 дн.)",
        "metadata": {"firm_id": str(firm_id), "order_id": call["idempotence_key"]},
    }
    assert uuid.UUID(call["idempotence_key"]).version == 4
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []


def test_create_api_error_shows_page_without_extension(env):
    client, st, firm_id, token, _ = env

    def failing_create(*_args):
        raise requests.ConnectionError("network down")

    client.application.config["YOOKASSA_CREATE"] = failing_create
    before = st.firm(firm_id)["paid_until"]
    r = client.post(f"/pay/{token}/create")
    assert r.status_code == 200
    assert "Не удалось создать платёж в ЮKassa" in r.get_data(as_text=True)
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []


def test_repeated_create_does_not_extend_and_uses_new_idempotence_key(env):
    client, st, firm_id, token, calls = env
    before = st.firm(firm_id)["paid_until"]
    assert client.post(f"/pay/{token}/create").status_code == 302
    assert client.post(f"/pay/{token}/create").status_code == 302
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []
    assert len(calls) == 2
    assert calls[0]["idempotence_key"] != calls[1]["idempotence_key"]


def test_create_payment_adapter_uses_basic_auth_timeout_and_idempotence(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "pay-1", "test": True, "confirmation": {"confirmation_url": "https://yookassa.test/pay"}}

    def fake_post(session, method, url, json, auth, headers, timeout, allow_redirects):
        assert method == "POST" and session.trust_env is False and allow_redirects is False
        calls.append((url, json, auth, headers, timeout))
        return Response()

    monkeypatch.setattr("admincenter.yookassa.requests.Session.request", fake_post)
    payload = {"amount": {"value": "1990.00", "currency": "RUB"}}
    result = create_payment(payload, "shop-1", "test_synthetic", "idem-1")
    assert result["id"] == "pay-1"
    assert calls == [(
        "https://api.yookassa.ru/v3/payments",
        payload,
        ("shop-1", "test_synthetic"),
        {"Idempotence-Key": "idem-1"},
        12,
    )]


def test_pay_token_migration_preserves_existing_token(tmp_path):
    db = tmp_path / "old-paypage.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE firms (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                 "tariff TEXT NOT NULL DEFAULT '{}', paid_until TEXT, status TEXT NOT NULL DEFAULT 'active', "
                 "created_at TEXT NOT NULL)")
    conn.execute("INSERT INTO firms(name, tariff, paid_until, status, created_at) "
                 "VALUES ('Старая фирма', '{}', '2026-01-01 00:00:00', 'active', '2025-12-01 00:00:00')")
    conn.commit()
    conn.close()

    st = Storage(db)
    token = st.firm(1)["pay_token"]
    assert token and len(token) >= 32
    st.conn.close()
    st = Storage(db)
    assert st.firm(1)["pay_token"] == token
    assert st.ensure_pay_token(1) == token


def test_admin_tool_prints_paylink_but_firms_does_not_disclose_token(tmp_path, monkeypatch, capsys):
    db = tmp_path / "admin-tool-paylink.db"
    monkeypatch.setattr(admin_tool, "DB_PATH", str(db))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://license.example.test/")
    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "new-firm", "ООО Ромашка", "--price", "1990.00"])
    admin_tool.main()
    new_firm_output = capsys.readouterr().out

    st = Storage(db)
    token = st.firm(1)["pay_token"]
    expected = f"https://license.example.test/pay/{token}"
    assert expected in new_firm_output

    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "firms"])
    admin_tool.main()
    firms_output = capsys.readouterr().out
    assert "paylink 1" in firms_output and token not in firms_output

    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "paylink", "1"])
    admin_tool.main()
    assert capsys.readouterr().out.strip() == expected


def test_autorenew_enable_requires_saved_method_and_disable_is_electronic(env):
    client, st, firm_id, token, _ = env
    html = client.get(f"/pay/{token}").get_data(as_text=True)
    assert "Автопродление отключено" in html and "Сначала оплатите с сохранением способа оплаты" in html
    assert "Включить автопродление" not in html

    r = client.post(f"/pay/{token}/autorenew/on")
    assert r.status_code == 200 and st.firm(firm_id)["auto_renew"] == 0
    assert "Сначала оплатите с сохранением способа оплаты" in r.get_data(as_text=True)

    st.payment_succeeded(firm_id, "pm-saved")
    html = client.get(f"/pay/{token}").get_data(as_text=True)
    assert "Включить автопродление" in html and "Отключить автопродление можно в любой момент" in html
    assert "pm-saved" not in html
    assert client.post(f"/pay/{token}/autorenew/on").status_code == 302
    assert st.firm(firm_id)["auto_renew"] == 1

    html = client.get(f"/pay/{token}").get_data(as_text=True)
    assert "Автопродление включено, следующее списание" in html
    assert st.firm(firm_id)["paid_until"][:10] in html and "Отключить автопродление" in html
    assert client.post(f"/pay/{token}/autorenew/off").status_code == 302
    firm = st.firm(firm_id)
    assert firm["auto_renew"] == 0 and firm["auto_renew_disabled_at"] is not None


def test_autorenew_off_works_even_without_saved_method(env):
    client, st, firm_id, token, _ = env
    st.set_auto_renew(firm_id, True)
    assert st.firm(firm_id)["saved_payment_method_id"] is None
    r = client.post(f"/pay/{token}/autorenew/off")
    assert r.status_code == 302
    firm = st.firm(firm_id)
    assert firm["auto_renew"] == 0 and firm["auto_renew_disabled_at"] is not None


def test_create_saves_payment_method_only_with_explicit_checkbox_or_consent(env):
    client, st, firm_id, token, calls = env
    assert client.post(f"/pay/{token}/create").status_code == 302
    assert "save_payment_method" not in calls[-1]["payment_data"]

    assert client.post(f"/pay/{token}/create", data={"save_payment_method": "1"}).status_code == 302
    assert calls[-1]["payment_data"]["save_payment_method"] is True
    assert "payment_method_data" not in calls[-1]["payment_data"]
    assert st.firm(firm_id)["auto_renew"] == 0       # привязка сама по себе не включает списания

    st.set_auto_renew(firm_id, True)
    assert client.post(f"/pay/{token}/create").status_code == 302
    assert calls[-1]["payment_data"]["save_payment_method"] is True


def test_same_checkout_nonce_reuses_order_and_idempotence_key(env):
    client, st, firm_id, token, calls = env
    # Provider returns the same object for the same idempotency key.
    def fake_create(data, shop, secret, key):
        calls.append(key)
        return {"id": "same-provider-payment", "status": "pending", "paid": False,
                "amount": data["amount"], "recipient": {"account_id": shop},
                "metadata": data["metadata"], "confirmation": {"confirmation_url": "https://yookassa.test/confirm"}}
    client.application.config["YOOKASSA_CREATE"] = fake_create
    nonce = str(uuid.uuid4())
    assert client.post(f"/pay/{token}/create", data={"checkout_nonce": nonce}).status_code == 302
    assert client.post(f"/pay/{token}/create", data={"checkout_nonce": nonce, "price": "0.01"}).status_code == 302
    assert calls == [nonce, nonce]
    assert st.payment_order(nonce)["amount"] == "1990.00"
    assert st.payment_order(nonce)["provider_payment_id"] == "same-provider-payment"
    assert not _payments(st)


def test_checkout_refuses_insecure_confirmation_url(env):
    client, st, _, token, _ = env

    def fake_create(data, shop, secret, key):
        return {"id": "p", "amount": data["amount"], "recipient": {"account_id": shop},
                "metadata": data["metadata"], "confirmation": {"confirmation_url": "http://example.test/checkout"}}
    client.application.config["YOOKASSA_CREATE"] = fake_create
    r = client.post(f"/pay/{token}/create")
    assert r.status_code == 200 and "Location" not in r.headers and not _payments(st)
