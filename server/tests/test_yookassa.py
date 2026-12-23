"""Проверки webhook ЮKassa: подлинность платежа подтверждается отдельным запросом к API."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from admincenter import create_app  # noqa: E402
from admincenter.storage import Storage  # noqa: E402
from admincenter.yookassa import fetch_payment  # noqa: E402


@pytest.fixture()
def api_payment():
    return {
        "id": "pay-1",
        "status": "succeeded", "paid": True,
        "recipient": {"account_id": "shop-1"},
        "amount": {"value": "1990.00", "currency": "RUB"},
        "metadata": {"firm_id": "1", "order_id": "order-1"},
    }


@pytest.fixture()
def env(tmp_path, monkeypatch, api_payment):
    db = tmp_path / "yookassa.db"
    st = Storage(db)
    firm_id = st.create_firm("ООО Ромашка", days=10, period_days=45, price="1990.00")
    st.create_payment_order("order-1", firm_id, "shop-1", "1990.00", 45, save_method=True)
    calls = []

    def fake_fetch(payment_id, shop_id, secret_key):
        calls.append((payment_id, shop_id, secret_key))
        return api_payment

    app = create_app(db, yookassa_fetch=fake_fetch)
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "shop-1")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "secret-1")
    return app.test_client(), st, firm_id, calls


def _notification(event="payment.succeeded"):
    return {
        "type": "notification",
        "event": event,
        "object": {
            "id": "pay-1",
            "status": "canceled",
            "amount": {"value": "0.01", "currency": "RUB"},
            "metadata": {"firm_id": "999"},
        },
    }


def _payments(st):
    return [dict(r) for r in st.conn.execute("SELECT * FROM payments ORDER BY id").fetchall()]


def test_yookassa_success_uses_verified_api_payment(env):
    client, st, firm_id, calls = env
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 200
    expected = (datetime.strptime(before, "%Y-%m-%d %H:%M:%S") + timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
    assert r.get_json()["paid_until"] == expected
    assert calls == [("pay-1", "shop-1", "secret-1")]
    payments = _payments(st)
    assert len(payments) == 1
    assert payments[0]["provider"] == "yookassa" and payments[0]["ext_id"] == "pay-1"
    assert payments[0]["firm_id"] == firm_id and payments[0]["period_days"] == 45
    assert payments[0]["amount"] == "1990.00"       # сумма и фирма взяты из API, не из тела webhook


def test_yookassa_ignores_other_events_without_api_request(env):
    client, st, firm_id, calls = env
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification("payment.canceled"))
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert r.get_json()["ignored"] == "payment.canceled"
    assert calls == [] and st.firm(firm_id)["paid_until"] == before
    assert _payments(st) == []


def test_yookassa_ignores_not_succeeded_api_status(env, api_payment):
    client, st, firm_id, _ = env
    api_payment["status"] = "canceled"
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 200 and "ignored" in r.get_json()
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []


def test_yookassa_requires_secrets(env, monkeypatch):
    client, st, firm_id, calls = env
    monkeypatch.delenv("YOOKASSA_SHOP_ID")
    monkeypatch.delenv("YOOKASSA_SECRET_KEY")
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 503
    assert calls == [] and st.firm(firm_id)["paid_until"] == before
    assert _payments(st) == []


def test_yookassa_wrong_amount_rejected_without_extension(env, api_payment):
    client, st, firm_id, _ = env
    api_payment["amount"]["value"] = "1990.01"
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 400
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []


def test_yookassa_repeat_is_idempotent(env):
    client, st, firm_id, calls = env
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    after_first = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 200 and r.get_json()["paid_until"] == after_first
    assert st.firm(firm_id)["paid_until"] == after_first
    assert len(calls) == 2                         # каждое уведомление снова проверяется через API
    assert len(_payments(st)) == 1


def test_yookassa_network_error_returns_502_without_extension(env):
    client, st, firm_id, _ = env

    def failing_fetch(*_args):
        raise requests.ConnectionError("network down")

    client.application.config["YOOKASSA_FETCH"] = failing_fetch
    before = st.firm(firm_id)["paid_until"]
    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 502
    assert st.firm(firm_id)["paid_until"] == before and _payments(st) == []


def test_yookassa_default_fetch_uses_basic_auth_and_timeout(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"id": "pay/1", "status": "succeeded"}

    def fake_get(session, method, url, auth, timeout, allow_redirects):
        assert method == "GET" and session.trust_env is False and allow_redirects is False
        calls.append((url, auth, timeout))
        return Response()

    monkeypatch.setattr("admincenter.yookassa.requests.Session.request", fake_get)
    assert fetch_payment("pay/1", "shop-1", "secret-1")["id"] == "pay/1"
    assert calls == [("https://api.yookassa.ru/v3/payments/pay%2F1", ("shop-1", "secret-1"), 12)]


def test_yookassa_saves_verified_payment_method_and_resets_renew_errors(env, api_payment):
    client, st, firm_id, _ = env
    st.set_auto_renew(firm_id, True)
    st.record_renew_failure(firm_id, "card declined")
    last_attempt = st.firm(firm_id)["last_renew_attempt"]
    api_payment["payment_method"] = {"id": "pm-verified", "saved": True, "type": "bank_card"}

    r = client.post("/api/webhook/yookassa", json=_notification())
    assert r.status_code == 200
    firm = st.firm(firm_id)
    assert firm["saved_payment_method_id"] == "pm-verified"
    assert firm["auto_renew"] == 1
    assert firm["renew_fail_count"] == 0
    assert firm["last_renew_error"] is None and firm["last_renew_attempt"] == last_attempt


def test_yookassa_does_not_save_unsaved_payment_method(env, api_payment):
    client, st, firm_id, _ = env
    st.payment_succeeded(firm_id, "pm-old")
    api_payment["payment_method"] = {"id": "pm-new", "saved": False, "type": "bank_card"}
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    assert st.firm(firm_id)["saved_payment_method_id"] == "pm-old"


@pytest.mark.parametrize("field,value", [
    ("amount", {"value": "1990.00", "currency": "USD"}),
    ("amount", {"value": "1990.00"}),
    ("amount", {"value": "1990.001", "currency": "RUB"}),
    ("amount", {"currency": "RUB"}),
    ("id", "not-the-requested-payment"),
])
def test_yookassa_rejects_bad_verified_identity_or_amount(env, api_payment, field, value):
    client, st, firm_id, _ = env
    before = st.firm(firm_id)["paid_until"]
    api_payment[field] = value
    response = client.post("/api/webhook/yookassa", json=_notification())
    assert response.status_code in (400, 502)
    assert st.firm(firm_id)["paid_until"] == before and not _payments(st)


def test_yookassa_rejects_unpriced_tariff(env, api_payment):
    client, st, _, _ = env
    firm_id = st.create_firm("unpriced")
    api_payment["metadata"]["firm_id"] = str(firm_id)
    before = st.firm(firm_id)["paid_until"]
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 400
    assert st.firm(firm_id)["paid_until"] == before and not _payments(st)


@pytest.mark.parametrize("change", ["unknown_order", "other_shop", "other_firm", "not_paid", "refunded"])
def test_yookassa_requires_matching_local_order(env, api_payment, change):
    client, st, firm_id, _ = env
    before = st.firm(firm_id)["paid_until"]
    if change == "unknown_order":
        api_payment["metadata"]["order_id"] = "missing"
    elif change == "other_shop":
        api_payment["recipient"]["account_id"] = "someone-else"
    elif change == "other_firm":
        api_payment["metadata"]["firm_id"] = str(st.create_firm("other"))
    elif change == "not_paid":
        api_payment["paid"] = False
    else:
        api_payment["refunded_amount"] = {"currency": "RUB", "value": "1.00"}
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 400
    assert st.firm(firm_id)["paid_until"] == before and not _payments(st)
    order = st.payment_order("order-1")
    if change == "refunded":
        # Provider returned a matching already-refunded payment; record its
        # identity/refund but never credit it. A later stale event cannot grant access.
        assert order["provider_payment_id"] == "pay-1" and order["refunded_amount"] == "1.00"
    else:
        assert order["provider_payment_id"] is None


def test_yookassa_immutable_order_survives_tariff_change(env):
    client, st, firm_id, _ = env
    before = datetime.fromisoformat(st.firm(firm_id)["paid_until"])
    st.conn.execute("UPDATE firms SET tariff=? WHERE id=?",
                    ('{"price":"999.00","period_days":30}', firm_id))
    st.conn.commit()
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    assert datetime.fromisoformat(st.firm(firm_id)["paid_until"]) == before + timedelta(days=45)
    assert _payments(st)[0]["amount"] == "1990.00"


def test_yookassa_second_payment_id_for_same_order_is_rejected(env, api_payment):
    client, st, firm_id, _ = env
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    before = st.firm(firm_id)["paid_until"]
    api_payment["id"] = "pay-2"
    note = _notification()
    note["object"]["id"] = "pay-2"
    assert client.post("/api/webhook/yookassa", json=note).status_code == 400
    assert st.firm(firm_id)["paid_until"] == before and len(_payments(st)) == 1


def test_yookassa_replayed_event_does_not_replace_newer_payment_method(env, api_payment):
    client, st, firm_id, _ = env
    api_payment["payment_method"] = {"id": "old-method", "saved": True}
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    st.payment_succeeded(firm_id, "new-method")
    st.record_renew_failure(firm_id, "later error")
    assert client.post("/api/webhook/yookassa", json=_notification()).status_code == 200
    assert st.firm(firm_id)["saved_payment_method_id"] == "new-method"
    assert st.firm(firm_id)["renew_fail_count"] == 1


def test_provider_redirect_is_rejected_without_second_request(monkeypatch):
    from admincenter.yookassa import create_payment, fetch_payment, YooKassaFetchError
    calls = []
    class Redirect:
        status_code = 307
        def json(self):
            pytest.fail("redirect body must not be used")
    def fake(session,method,url,**kwargs):
        assert session.trust_env is False
        assert kwargs["allow_redirects"] is False
        calls.append((method,url))
        return Redirect()
    monkeypatch.setattr("admincenter.yookassa.requests.Session.request",fake)
    with pytest.raises(YooKassaFetchError):
        fetch_payment("synthetic","shop","secret")
    with pytest.raises(YooKassaFetchError):
        create_payment({},"shop","test_synthetic","key")
    assert len(calls) == 2
