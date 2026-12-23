"""Offline-only checks; synthetic identities, no provider calls."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import sys
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter import create_app
from admincenter.fiscal_contract import (ReceiptExpectation, ReceiptObservation,
    ReceiptPurpose, ReceiptStatus, new_payment_creation_allowed, receipt_confirmed)
from admincenter.reconciliation import reconcile_known_order
from admincenter.renew import run_auto_renew
from admincenter.storage import Storage
from admincenter.yookassa import create_payment, YooKassaFetchError
from test_personal_accounts import _register, _login, _auth


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "development")
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-key")
    monkeypatch.setattr("admincenter.yookassa.requests.Session.request", never_call)


def never_call(*args, **kwargs):
    pytest.fail("No network or payment creation is allowed in fiscal tests")


def expected():
    return ReceiptExpectation("synthetic", "merchant", "order", "payment", "operation",
                              ReceiptPurpose.SALE, 99900, "RUB", False, "policy-1")


def test_fiscal_status_not_inferred_from_successful_payment():
    e = expected()
    for status in (ReceiptStatus.PENDING, ReceiptStatus.UNKNOWN, ReceiptStatus.FAILED):
        assert not receipt_confirmed(e, ReceiptObservation(e, status))
    with pytest.raises(ValueError):
        ReceiptObservation(e, ReceiptStatus.REGISTERED)
    assert receipt_confirmed(e, ReceiptObservation(e, ReceiptStatus.REGISTERED, "receipt-1"))
    assert not receipt_confirmed(e, {"status": "succeeded", "paid": True})


@pytest.mark.parametrize("change", [
    {"provider": "wrong"}, {"merchant_id": "other"}, {"order_id": "other"},
    {"payment_id": "other"}, {"operation_id": "other"}, {"amount_minor": 99899},
    {"purpose": ReceiptPurpose.ADVANCE}, {"purpose": ReceiptPurpose.REFUND},
    {"purpose": ReceiptPurpose.SETTLEMENT}, {"test": True}, {"policy_id": "other"},
])
def test_receipt_identity_exact_match(change):
    e = expected()
    assert not receipt_confirmed(e, ReceiptObservation(replace(e, **change),
                                               ReceiptStatus.REGISTERED, "receipt-1"))


@pytest.mark.parametrize("change", [
    {"amount_minor": True}, {"amount_minor": 0}, {"currency": "USD"},
    {"purpose": "sale"}, {"test": 0}, {"operation_id": "x\ny"},
    {"policy_id": ""}, {"payment_id": "x" * 257},
])
def test_invalid_receipt_expectation(change):
    with pytest.raises(ValueError):
        replace(expected(), **change)


@pytest.mark.parametrize("mode", ["production", "PRODUCTION", "typo", ""])
def test_real_transport_blocked_even_if_test_key(mode, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", mode)
    assert not new_payment_creation_allowed()
    with pytest.raises(YooKassaFetchError):
        create_payment({}, "synthetic-shop", "test_synthetic", "key")


@pytest.mark.parametrize("secret", ["live_synthetic", "unknown", "test_", "", None])
def test_development_real_transport_refuses_live_or_unknown_secret(secret):
    assert new_payment_creation_allowed()
    with pytest.raises(YooKassaFetchError):
        create_payment({}, "synthetic-shop", secret, "key")


@pytest.mark.parametrize("reported_test", [False, None, "true", 1])
def test_sandbox_response_must_explicitly_be_test(reported_test, monkeypatch):
    monkeypatch.setattr("admincenter.yookassa._request",
                        lambda *a, **k: {"id": "p", "test": reported_test})
    with pytest.raises(YooKassaFetchError):
        create_payment({}, "synthetic-shop", "test_synthetic", "key")


def test_production_legacy_no_order_but_prior_reconcile_available(tmp_path, monkeypatch):
    st = Storage(tmp_path / "test.db")
    firm_id = st.create_firm("Synthetic", price="999.00")
    token = st.firm(firm_id)["pay_token"]
    app = create_app(tmp_path / "test.db", yookassa_create=never_call)
    c = app.test_client()
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    assert "/create" not in c.get(f"/pay/{token}").get_data(as_text=True)
    assert c.post(f"/pay/{token}/create").status_code == 503
    assert st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0] == 0
    # Existing verified payment/refund reconciliation remains independent of
    # the gate on new POSTs; this is only an authenticated-provider stand-in.
    order_id = "prior-order"
    st.create_payment_order(order_id, firm_id, "synthetic-shop", "999.00", 30)
    pending = {"id":"p","metadata":{"firm_id":str(firm_id),"order_id":order_id},
              "recipient":{"account_id":"synthetic-shop"},
              "amount":{"value":"999.00","currency":"RUB"}, "status":"pending","paid":False}
    st.observe_order_payment(order_id, "synthetic-shop", pending)
    paid = {**pending, "status":"succeeded","paid":True}
    observed = reconcile_known_order(st, st.payment_order(order_id), fetch=lambda *a: paid)
    assert observed["credited_until"]
    refunded = {**paid, "refunded_amount":{"currency":"RUB","value":"999.00"}}
    observed = reconcile_known_order(st, observed, fetch=lambda *a: refunded)
    assert observed["refunded_amount"] == "999.00"


def test_production_personal_checkout_no_new_order(tmp_path, monkeypatch):
    sent = []
    app = create_app(tmp_path / "test.db", account_mailer=lambda *a: sent.append(a),
                     yookassa_create=never_call, public_base_url="https://license.example.invalid")
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register((c,svc,sent,None))
    auth = _auth(_login(c).get_json()["token"])
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    order_id = str(uuid.uuid4())
    assert c.post("/api/account/checkout", json={"order_id":order_id}, headers=auth).status_code == 503
    assert svc.st.payment_order(order_id) is None


def test_production_autorenew_does_not_claim_or_mutate(tmp_path, monkeypatch):
    st = Storage(tmp_path / "test.db")
    firm = st.create_firm("Synthetic", price="999.00")
    now = datetime(2026, 12, 21, 12, 0)
    end = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    st.conn.execute("UPDATE firms SET paid_until=?,auto_renew=1,saved_payment_method_id='synthetic' WHERE id=?",
                    (end,firm))
    st.conn.commit()
    before = dict(st.firm(firm))
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    result = run_auto_renew(st, fetch=never_call, now=now)
    assert result == [{"firm_id":firm, "status":"fiscal_policy_required"}]
    assert dict(st.firm(firm)) == before
    assert st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0] == 0
    assert st.conn.execute("SELECT COUNT(*) FROM renew_payments").fetchone()[0] == 0
