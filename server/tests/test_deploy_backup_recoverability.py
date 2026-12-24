"""Full synthetic licensing server restore preserves payment/seat boundaries.

All accounts, payment observations and tokens are local test fixtures.
No payment-provider requests, production data or live service.
"""
import hashlib
import os
from pathlib import Path
import uuid

import pytest

from admincenter import create_app
from deploy_backup_fixture import SOURCE, SNAPSHOT, RESTORED, snapshot_fixture, rehearse_restore
from test_desktop_sessions import _register, _login, _lease, _release, EMAIL, PC_A, PC_B


def _app(db, clock, sent):
    return create_app(db, account_mailer=lambda *a: sent.append(a),
                      account_clock=lambda: clock[0])


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "development")
    monkeypatch.delenv("LICENSE_PRIVATE_KEY", raising=False)
    root = (tmp_path / "synthetic-vps-backup-full-recovery").resolve()
    root.mkdir(mode=0o700)
    src = root / SOURCE
    fd = os.open(src, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    clock, sent = [1800000000], []
    app = _app(src, clock, sent)
    c, store = app.test_client(), app.config["STORE"]
    _register(c, sent, EMAIL)
    firm = store.conn.execute("SELECT firm_id FROM personal_accounts WHERE email=?", (EMAIL,)).fetchone()[0]
    oid = str(uuid.uuid4())
    store.create_payment_order(oid, firm, "synthetic-shop", "2000.00", 30)
    payment = {
        "id": "synthetic-payment-"+oid,
        "recipient": {"account_id": "synthetic-shop"},
        "metadata": {"order_id": oid, "firm_id": str(firm)},
        "amount": {"value": "2000.00", "currency": "RUB"},
        "status": "succeeded", "paid": True, "payment_method": {"type": "sbp"},
    }
    # This is local storage's verified-observation boundary: no provider called.
    store.apply_order_payment(oid, "synthetic-shop", payment, credit=True)
    paid = store.firm(firm)["paid_until"]
    assert store.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    desktop = _login(c, PC_A)
    assert desktop["state"] == "active"
    store.conn.execute("CREATE TABLE _courtmon_synthetic_backup_marker(kind TEXT NOT NULL)")
    store.conn.execute("INSERT INTO _courtmon_synthetic_backup_marker VALUES (?)",
                       ("courtmonitor-synthetic-licensing-v1",))
    store.conn.commit()
    yield root, store, clock, sent, firm, oid, payment, paid, desktop["token"]
    # Existing app/store use same source; only fixture connection is closed.
    store.conn.close()


def _restore(root, store, clock, sent):
    store.conn.close()
    original = _hash(root / SOURCE)
    info = snapshot_fixture(root)
    assert _hash(root / SOURCE) == original
    rehearse_restore(root, info)
    assert _hash(root / SOURCE) == original
    assert _hash(root / SNAPSHOT) == info.sha256
    app = _app(root / RESTORED, clock, sent)
    return app.test_client(), app.config["STORE"], original


def test_restored_credit_replays_once_and_previous_desktop_still_owns_seat(recovery):
    root, store, clock, sent, firm, oid, payment, paid, desktop = recovery
    c, restored, original = _restore(root, store, clock, sent)
    try:
        assert restored.firm(firm)["paid_until"] == paid
        for _ in range(2):
            assert restored.apply_order_payment(oid, "synthetic-shop", payment, credit=True)["credited_until"] is not None
        assert restored.firm(firm)["paid_until"] == paid
        assert restored.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
        assert _lease(c, desktop, PC_A).json["state"] == "active"
        new = _login(c, PC_B, transfer=True)
        assert new["state"] == "waiting_for_previous" and "license" not in new
        assert _release(c, desktop, PC_A).status_code == 200
        assert _lease(c, new["token"], PC_B).json["state"] == "active"
        assert _lease(c, desktop, PC_A).status_code == 403
        assert _hash(root / SOURCE) == original
    finally:
        restored.conn.close()


def test_refund_review_hold_survives_restore_and_cannot_recredit(recovery):
    root, store, clock, sent, firm, oid, payment, paid, desktop = recovery
    payment["refunded_amount"] = {"value": "100.00", "currency": "RUB"}
    store.observe_order_payment(oid, "synthetic-shop", payment)
    assert store.payment_review_pending(firm)
    c, restored, original = _restore(root, store, clock, sent)
    try:
        assert restored.payment_review_pending(firm)
        assert restored.firm(firm)["paid_until"] == paid
        assert _lease(c, desktop, PC_A).json["state"] == "subscription_inactive"
        restored.observe_order_payment(oid, "synthetic-shop", payment)
        assert restored.payment_review_pending(firm)
        assert restored.firm(firm)["paid_until"] == paid
        assert restored.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
        assert _hash(root / SOURCE) == original
    finally:
        restored.conn.close()