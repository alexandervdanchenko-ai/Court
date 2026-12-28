"""End-to-end desktop SBP status check: synthetic provider and signed lease."""
import base64
import copy
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

EMAIL = "lawyer@example.invalid"
OTHER = "other@example.invalid"
PASSWORD = "synthetic payment password"
ENDPOINT = "/api/account/desktop/payment-check"


def _auth(token):
    return {"Authorization": "Bearer " + token}


def _register(client, sent, email):
    assert client.post("/api/account/register", json={"email": email}).status_code == 202
    assert client.post("/api/account/verify", json={"token": sent[-1][2], "password": PASSWORD}).status_code == 200


def _web_login(client, email=EMAIL):
    return client.post("/api/account/login", json={"email": email, "password": PASSWORD}).get_json()["token"]


def _desktop_login(client, pc, email=EMAIL, *, transfer=False):
    response = client.post("/api/account/desktop/login",
                           json={"email": email, "password": PASSWORD, "install_id": pc, "transfer": transfer})
    assert response.status_code == 200
    return response.get_json()["token"]


@pytest.fixture
def env(monkeypatch, tmp_path):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from admincenter import create_app, keys
    from courtmon import license as lic, secretstore
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(keys, "load_private", lambda: key)
    monkeypatch.setenv("YOOKASSA_SHOP_ID", "synthetic-shop")
    monkeypatch.setenv("YOOKASSA_SECRET_KEY", "synthetic-secret")
    created, fetched, provider, sent = [], [], {}, []
    clock = [int(time.time())]

    def create(data, shop, secret, order_id):
        created.append(order_id)
        assert data["payment_method_data"] == {"type": "sbp"}
        payment = {"id": "p-" + order_id, "recipient": {"account_id": shop},
                   "metadata": copy.deepcopy(data["metadata"]), "amount": copy.deepcopy(data["amount"]),
                   "status": "pending", "paid": False, "payment_method": {"type": "sbp"},
                   "confirmation": {"confirmation_url": "https://yookassa.ru/checkout/test"}}
        provider[order_id] = payment
        return payment

    def fetch(pid, shop, secret):
        fetched.append(pid)
        return next(v for v in provider.values() if v["id"] == pid)

    app = create_app(tmp_path / "server.db", account_mailer=lambda *a: sent.append(a),
                     yookassa_create=create, yookassa_fetch=fetch,
                     public_base_url="https://license.example.invalid", account_clock=lambda: clock[0])
    c, svc = app.test_client(), app.config["ACCOUNTS"]
    _register(c, sent, EMAIL)
    _register(c, sent, OTHER)
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "DEFAULT_SERVER", "https://license.example.invalid")
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", keys.public_pem())
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda op, data: b"test:" + data if op == "CryptProtectData" else data[5:])

    def transport(db, endpoint, body, token=None):
        response = c.post(endpoint, json=body, headers=_auth(token) if token else {})
        return response.status_code, response.get_json()

    monkeypatch.setattr(lic, "_account_post", transport)
    return c, svc, clock, created, fetched, provider


def test_locked_desktop_reconciles_real_order_and_accepts_signed_lease(env, monkeypatch, tmp_path):
    from courtmon import license as lic
    from courtmon.db import Database
    c, svc, clock, created, fetched, provider = env
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?", (EMAIL,)).fetchone()[0]
    expired = datetime.fromtimestamp(clock[0] - 60, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    svc.db.execute("UPDATE firms SET paid_until=? WHERE id=?", (expired, firm))
    svc.db.commit()
    db = Database(tmp_path / "client.db")
    try:
        assert not lic.desktop_login(db, EMAIL, PASSWORD)[0]
        assert lic.hard_locked(db)
        token = lic._secure_account_token(db)
        assert token
        order_id, web = str(uuid.uuid4()), _web_login(c)
        assert c.post("/api/account/checkout", json={"order_id": order_id}, headers=_auth(web)).status_code == 200

        # A browser return and a pending provider response cannot unlock.
        assert c.get("/account/payment-return").status_code == 200
        ok, msg = lic.desktop_payment_check(db)
        assert not ok and "не подтверждён" in msg and lic.hard_locked(db)

        # A wrong-currency/amount/non-SBP response may not extend the subscription.
        payment = provider[order_id]
        payment.update(status="succeeded", paid=True, amount={"value": "1.00", "currency": "RUB"})
        ok, msg = lic.desktop_payment_check(db)
        assert not ok and "Не удалось сверить" in msg and lic.hard_locked(db)
        payment["amount"]["value"] = "2000.00"
        payment["payment_method"] = {"type": "bank_card"}
        assert not lic.desktop_payment_check(db)[0] and lic.hard_locked(db)
        payment["payment_method"] = {"type": "sbp"}
        ok, msg = lic.desktop_payment_check(db)
        assert ok
        assert not lic.hard_locked(db)
        assert msg == (
            "Сервер сообщает о подтверждённом платеже; текущий доступ проверяется отдельно. "
            "Доступ активен по подписанному разрешению."
        )
        signed = db.conn.execute("SELECT blob FROM license_state WHERE id=1").fetchone()[0]
        payload = lic.verify_blob(signed)
        assert payload["install_id"] == lic.install_id(db)
        paid = svc.st.firm(firm)["paid_until"]
        assert datetime.fromisoformat(paid) > datetime.fromisoformat(expired) + timedelta(days=29)

        # Already credited order is never fetched, charged, or credited again.
        before = len(fetched)
        assert lic.desktop_payment_check(db)[0]
        assert len(fetched) == before and created == [order_id]
        assert svc.st.firm(firm)["paid_until"] == paid

        # Transport failure does not invalidate a still-valid signed lease.
        monkeypatch.setattr(lic, "_account_post", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        assert not lic.desktop_payment_check(db)[0]
        assert not lic.hard_locked(db)
    finally:
        db.conn.close()


def test_payment_check_scope_revocation_and_provider_limit(env):
    c, svc, clock, created, fetched, provider = env
    pc, other_pc = "a" * 32, "b" * 32
    token = _desktop_login(c, pc)
    other = _desktop_login(c, other_pc, OTHER)
    web = _web_login(c)
    order_id = str(uuid.uuid4())
    assert c.post("/api/account/checkout", json={"order_id": order_id}, headers=_auth(web)).status_code == 200
    for headers, body in (
        ({}, {"install_id": pc}),
        (_auth(web), {"install_id": pc}),
        (_auth(token), {"install_id": other_pc}),
        (_auth(other), {"install_id": pc}),
    ):
        assert c.post(ENDPOINT, json=body, headers=headers).status_code == 403
    assert c.post(ENDPOINT, json={"install_id": pc, "order_id": order_id}, headers=_auth(token)).status_code == 400
    assert not fetched
    # Another valid account never sees/reconciles the first owner's order.
    result = c.post(ENDPOINT, json={"install_id": other_pc}, headers=_auth(other))
    assert result.get_json()["payment_state"] == "none" and not fetched
    assert order_id not in result.get_data(as_text=True)
    for _ in range(6):
        result = c.post(ENDPOINT, json={"install_id": pc}, headers=_auth(token))
        assert result.status_code == 200 and result.get_json()["payment_state"] == "pending"
        assert order_id not in result.get_data(as_text=True)
    assert c.post(ENDPOINT, json={"install_id": pc}, headers=_auth(token)).get_json()["payment_state"] == "rate_limited"
    assert len(fetched) == 6 and created == [order_id]
    for _ in range(5):
        assert c.post(ENDPOINT, json={"install_id": pc}, headers=_auth(token)).get_json()["payment_state"] == "rate_limited"
    assert c.post(ENDPOINT, json={"install_id": pc}, headers=_auth(token)).status_code == 429
    assert len(fetched) == 6
    # Expired desktop session cannot check, even when subscription is active.
    svc.db.execute("UPDATE account_sessions SET expires_at=? WHERE kind='desktop' AND account_id=(SELECT id FROM personal_accounts WHERE email=?)", (clock[0], OTHER))
    svc.db.commit()
    expired = c.post(ENDPOINT, json={"install_id": other_pc}, headers=_auth(other))
    assert expired.status_code == 403 and expired.get_json()["state"] == "replaced"
    assert "license" not in expired.get_json() and len(fetched) == 6
    # New desktop revokes the old one before any provider I/O.
    _desktop_login(c, "c" * 32, transfer=True)
    result = c.post(ENDPOINT, json={"install_id": pc}, headers=_auth(token))
    assert result.status_code == 403 and result.get_json()["state"] == "replaced"
    assert "license" not in result.get_json() and len(fetched) == 6


def test_customer_payment_replay_preserves_complimentary_owner(env):
    """One fictional SBP credit, two final observations, separate owner."""
    from admincenter import owner_complimentary as grants
    from admincenter.accounts import Accounts, OFFLINE_LEASE
    from courtmon import license as lic

    c, svc, clock, created, fetched, provider = env
    db = svc.db
    owner = "owner-payment-regression@example.invalid"
    pc, owner_pc = "a" * 32, "c" * 32
    now = datetime.fromtimestamp(clock[0], timezone.utc).replace(tzinfo=None)

    # Only the ephemeral fixture database. Enroll a new verified account
    # through the restricted registration path, leaving svc unchanged.
    salt = os.urandom(32)

    def fingerprint(email):
        return grants.fingerprint(email, salt)

    enrollment = Accounts(svc.st, clock=svc.clock, owner_email_fingerprint=fingerprint,
                          owner_enrollment_restricted=True)
    with db:
        db.execute("BEGIN IMMEDIATE")
        grants.install_schema(db)
        grants.authorize_locked(db, email_fingerprint=fingerprint(owner),
                                authorization_ref="fixture-owner-only", now=clock[0])
    ip = "192.0.2.40"
    address, proof = enrollment.challenge(owner, "register", ip)
    assert address == owner
    enrollment.complete_challenge(proof, PASSWORD, "register", ip)

    def account(email):
        return tuple(svc.db.execute("SELECT id,firm_id FROM personal_accounts WHERE email=?",
                                (email,)).fetchone())

    customer_id, customer_firm = account(EMAIL)
    owner_id, owner_firm = account(owner)
    assert customer_id != owner_id and customer_firm != owner_firm
    owner_auth = _auth(_desktop_login(c, owner_pc, owner))
    customer_auth = _auth(_desktop_login(c, pc))

    def payments(firm):
        return [tuple(r) for r in svc.db.execute(
            "SELECT id,provider,ext_id,amount,period_days,received_at,new_paid_until "
            "FROM payments WHERE firm_id=? ORDER BY id", (firm,))]

    def owner_snapshot():
        rows = svc.db.execute("SELECT * FROM owner_complimentary_grant WHERE account_id=? AND firm_id=?",
                          (owner_id, owner_firm)).fetchall()
        assert len(rows) == 1 and rows[0]["revoked_at"] is None
        assert grants.grant_state(svc.db, owner_firm) == "active"
        rights = svc.st.personal_entitlement(owner_firm, now)
        assert rights["active"] and rights["subscription_kind"] == "complimentary"
        assert rights["effective_until"] is None
        assert not rights["trial_payment_allowed"]
        response = c.post("/api/account/desktop/lease", headers=owner_auth,
                          json={"install_id": owner_pc})
        assert response.status_code == 200 and response.json["state"] == "active"
        signed = lic.verify_blob(response.json["license"])
        assert signed["install_id"] == owner_pc and signed["status"] == "active"
        assert signed["lease_until"] == response.json["lease_until"]
        assert datetime.fromisoformat(signed["lease_until"]) == now + timedelta(seconds=OFFLINE_LEASE)
        assert payments(owner_firm) == []
        return tuple(rows[0]), rights, svc.st.firm(owner_firm)["paid_until"], signed["lease_until"]

    before = owner_snapshot()
    trial = svc.st.personal_entitlement(customer_firm, now)
    assert trial["active"] and trial["subscription_kind"] == "trial"
    assert trial["effective_until"] == now + timedelta(days=7)
    assert payments(customer_firm) == []
    order_id = str(uuid.uuid4())
    checkout = c.post("/api/account/checkout", json={"order_id": order_id},
                      headers=_auth(_web_login(c)))
    assert checkout.status_code == 200 and created == [order_id]
    order = svc.st.payment_order(order_id)
    assert order["firm_id"] == customer_firm and order["period_days"] == 30
    payment = provider[order_id]
    assert payment["amount"] == {"value": "2000.00", "currency": "RUB"}
    assert payment["status"] == "pending" and not payment["paid"]
    assert payments(customer_firm) == [] and owner_snapshot() == before

    def check_desktop():
        reply = c.post(ENDPOINT, headers=customer_auth, json={"install_id": pc})
        assert reply.status_code == 200 and reply.json["payment_state"] == "credited"
        assert reply.json["state"] == "active"
        signed = lic.verify_blob(reply.json["license"])
        assert signed["install_id"] == pc
        return signed["paid_until"]

    def credited_snapshot(signed_end):
        rows = payments(customer_firm)
        assert len(rows) == 1
        _, source, external, amount, days, received, end = rows[0]
        assert (source, external, amount, days) == ("yookassa", payment["id"], "2000.00", 30)
        expected = datetime.fromisoformat(received) + timedelta(days=30)
        assert end == signed_end and datetime.fromisoformat(end) == expected
        assert svc.st.payment_order(order_id)["credited_until"] == end
        assert svc.st.firm(customer_firm)["paid_until"] == end
        rights = svc.st.personal_entitlement(customer_firm, now)
        assert rights["active"] and rights["subscription_kind"] == "paid"
        assert rights["trial_status"] == "replaced" and rights["effective_until"] == expected
        assert owner_snapshot() == before
        return rows, rights

    payment.update(status="succeeded", paid=True)
    first_end = check_desktop()
    assert fetched == [payment["id"]]
    first = credited_snapshot(first_end)

    # Force a second observation through the existing in-process fake fetch.
    # A desktop recheck alone would use the already credited order.
    replay = c.post("/api/webhook/yookassa", json={
        "event": "payment.succeeded", "object": {"id": payment["id"]}})
    assert replay.status_code == 200 and replay.json == {"ok": True, "paid_until": first_end}
    assert fetched == [payment["id"]] * 2
    assert credited_snapshot(first_end) == first
    assert check_desktop() == first_end
    assert fetched == [payment["id"]] * 2 and created == [order_id]
    assert credited_snapshot(first_end) == first
