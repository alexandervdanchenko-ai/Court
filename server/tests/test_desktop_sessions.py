"""Личный одно-компьютерный lease: синтетические устройства/время, без сети."""
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter import create_app
from admincenter.accounts import OFFLINE_LEASE

from registration_policy_fixture import enable, ACCEPTANCE

EMAIL = "lawyer@example.invalid"
PASSWORD = "sufficient test password"
PC_A = "a" * 32
PC_B = "b" * 32
PC_C = "c" * 32


@pytest.fixture
def env(tmp_path):
    sent, clock = [], [1800000000]
    app = create_app(tmp_path / "test.db", account_mailer=lambda *args: sent.append(args),
                     account_clock=lambda: clock[0])
    client, svc = app.test_client(), app.config["ACCOUNTS"]
    enable(svc)
    _register(client, sent, EMAIL)
    return client, svc, sent, clock


def _register(client, sent, email):
    assert client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": email}).status_code == 202
    raw = sent[-1][2]
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": raw, "password": PASSWORD}).status_code == 200


def _login(client, pc, email=EMAIL, *, transfer=False):
    r = client.post("/api/account/desktop/login", json={"email": email, "password": PASSWORD,
                                                        "install_id": pc, "transfer": transfer})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _lease(client, token, pc):
    return client.post("/api/account/desktop/lease", headers=_auth(token), json={"install_id": pc})


def _release(client, token, pc):
    return client.post("/api/account/desktop/release", headers=_auth(token), json={"install_id": pc})


def test_ordinary_second_pc_requires_confirmation_and_preserves_old(env):
    client, svc, _, clock = env
    a = _login(client, PC_A)
    before = [tuple(row) for row in svc.db.execute("SELECT * FROM desktop_permits")]
    req = {"email":EMAIL,"password":PASSWORD,"install_id":PC_B}
    r = client.post("/api/account/desktop/login",json=req)
    assert r.status_code == 409 and r.json["state"] == "transfer_required"
    assert "token" not in r.json and "license" not in r.json
    assert [tuple(row) for row in svc.db.execute("SELECT * FROM desktop_permits")] == before
    assert svc.db.execute("SELECT COUNT(*) FROM account_sessions WHERE kind='desktop' AND revoked_at IS NULL").fetchone()[0] == 1
    assert _lease(client,a["token"],PC_A).json["state"] == "active"
    # Invalid credentials must not reveal that the account owns an active PC.
    bad = client.post("/api/account/desktop/login",json={**req,"password":"wrong synthetic password"})
    assert bad.status_code == 401 and "state" not in bad.json
    for malformed in ("true",1,None,{}):
        r=client.post("/api/account/desktop/login",json={**req,"transfer":malformed})
        assert r.status_code==400 and "token" not in r.json
    assert _lease(client,a["token"],PC_A).json["state"] == "active"
    b = _login(client,PC_B,transfer=True)
    assert b["state"]=="waiting_for_previous" and "license" not in b
    assert datetime.fromisoformat(b["wait_until"]).replace(tzinfo=timezone.utc).timestamp() == clock[0]+OFFLINE_LEASE
    assert _lease(client,a["token"],PC_A).status_code==403
    assert _release(client,a["token"],PC_A).status_code==200
    assert _lease(client,b["token"],PC_B).json["state"]=="active"


def test_same_install_relogin_still_uses_prior_lease_barrier(env):
    c, _, _, _ = env
    a = _login(c,PC_A)
    again = _login(c,PC_A)  # not a second PC, no transfer confirmation
    assert again["state"]=="waiting_for_previous"
    assert _lease(c,a["token"],PC_A).status_code==403
    assert _release(c,a["token"],PC_A).status_code==200
    assert _lease(c,again["token"],PC_A).json["state"]=="active"



def test_new_pc_waits_and_old_session_revoked_until_ack(env):
    client, svc, _, clock = env
    a = _login(client, PC_A)
    assert a["state"] == "active"
    permit = json.loads(a["license"])["payload"]
    assert permit["account_kind"] == "personal" and permit["install_id"] == PC_A
    assert permit["session_tag"] != a["token"] and a["token"] not in a["license"]
    assert datetime.fromisoformat(permit["lease_until"]).replace(tzinfo=timezone.utc).timestamp() == clock[0] + OFFLINE_LEASE
    b = _login(client, PC_B, transfer=True)
    assert b["state"] == "waiting_for_previous" and "license" not in b
    old = _lease(client, a["token"], PC_A)
    assert old.status_code == 403 and old.get_json()["release_required"] is True
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "waiting_for_previous"
    # Browser session does not release or replace desktop session.
    web = client.post("/api/account/login", json={"email": EMAIL, "password": PASSWORD})
    assert web.status_code == 200
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "waiting_for_previous"
    assert _release(client, a["token"], PC_B).status_code == 403
    assert _release(client, a["token"], PC_A).status_code == 200
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "active"
    assert _lease(client, a["token"], PC_A).status_code == 403


def test_new_pc_becomes_active_only_after_old_offline_lease_expires(env):
    client, svc, _, clock = env
    a = _login(client, PC_A)
    b = _login(client, PC_B, transfer=True)
    clock[0] += OFFLINE_LEASE - 1
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "waiting_for_previous"
    clock[0] += 1
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "active"
    assert _lease(client, a["token"], PC_A).status_code == 403


def test_latest_pending_login_wins_but_cannot_shorten_previous_lease(env):
    client, svc, _, clock = env
    a = _login(client, PC_A)
    b = _login(client, PC_B, transfer=True)
    c = _login(client, PC_C, transfer=True)
    assert _lease(client, b["token"], PC_B).status_code == 403
    assert c["state"] == "waiting_for_previous"
    assert _release(client, b["token"], PC_B).status_code == 200
    assert _lease(client, c["token"], PC_C).get_json()["state"] == "waiting_for_previous"
    assert _release(client, a["token"], PC_A).status_code == 200
    assert _lease(client, c["token"], PC_C).get_json()["state"] == "active"


def test_reduced_paid_period_does_not_shorten_prior_offline_horizon(env):
    client, svc, _, clock = env
    a = _login(client, PC_A)
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    short = datetime.fromtimestamp(clock[0]+60, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    svc.db.execute("UPDATE firms SET paid_until=? WHERE id=?", (short, firm))
    svc.db.commit()
    assert _lease(client, a["token"], PC_A).get_json()["lease_until"] == short
    # Administrator restores subscription; old signed 72h permit might still exist.
    restored = datetime.fromtimestamp(clock[0]+7*86400, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    svc.db.execute("UPDATE firms SET paid_until=? WHERE id=?", (restored, firm))
    svc.db.commit()
    b = _login(client, PC_B, transfer=True)
    assert b["state"] == "waiting_for_previous"
    assert datetime.fromisoformat(b["wait_until"]).replace(tzinfo=timezone.utc).timestamp() == clock[0] + OFFLINE_LEASE


def test_blocked_expired_and_other_account_isolation(env):
    client, svc, sent, clock = env
    a = _login(client, PC_A)
    _register(client, sent, "second@example.invalid")
    other = _login(client, PC_B, "second@example.invalid")
    assert other["state"] == "active"
    assert _lease(client, a["token"], PC_B).status_code == 403
    assert _release(client, other["token"], PC_A).status_code == 403
    assert client.get("/api/account/me", headers=_auth(a["token"])).status_code == 401
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts WHERE email=?", (EMAIL,)).fetchone()[0]
    svc.st.set_status(firm, "blocked")
    assert _lease(client, a["token"], PC_A).get_json()["state"] == "subscription_inactive"
    svc.st.set_status(firm, "active")
    clock[0] += 8*86400
    assert _lease(client, a["token"], PC_A).get_json()["state"] == "subscription_inactive"


def test_personal_legacy_activation_and_payment_link_are_not_accessible(env):
    client, svc, _, _ = env
    firm = svc.db.execute("SELECT firm_id FROM personal_accounts").fetchone()[0]
    with pytest.raises(ValueError):
        svc.st.issue_key(firm)
    link = svc.st.firm(firm)["pay_token"]
    assert client.get("/pay/" + link).status_code == 404


def test_password_reset_revokes_desktop_but_does_not_release_offline_lease(env):
    client, svc, sent, clock = env
    a = _login(client, PC_A)
    assert client.post("/api/account/reset", json={"email": EMAIL}).status_code == 202
    assert client.post("/api/account/reset/complete", json={"token": sent[-1][2], "password": PASSWORD}).status_code == 200
    assert _lease(client, a["token"], PC_A).status_code == 403
    b = _login(client, PC_B)
    assert b["state"] == "waiting_for_previous"
    assert _release(client, a["token"], PC_A).status_code == 200
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "active"


def test_concurrent_desktop_login_never_issues_two_overlapping_leases(env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from admincenter.accounts import Accounts, DesktopTransferRequired
    from admincenter.storage import Storage
    client, svc, _, clock = env
    barrier = Barrier(2)

    def try_login(pc):
        st = Storage(svc.st.path)
        accounts = Accounts(st, clock=lambda: clock[0])
        try:
            barrier.wait(timeout=10)
            try:
                token, throttled = accounts.login(EMAIL, PASSWORD, "local-test", kind="desktop", install_id=pc)
            except DesktopTransferRequired:
                return "transfer_required"
            assert token and not throttled
            return accounts.desktop_lease(token, pc)["state"]
        finally:
            st.conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(try_login, pc) for pc in (PC_A, PC_B)]
        states = [a.result(timeout=15), b.result(timeout=15)]
    assert states.count("active") == 1
    assert states.count("transfer_required") == 1
    assert svc.db.execute("SELECT COUNT(*) FROM desktop_permits WHERE lease_until>? AND released_at IS NULL",
                          (clock[0],)).fetchone()[0] == 1


def test_desktop_permission_is_signed_and_tied_to_session(env):
    import base64
    import hashlib
    from cryptography.hazmat.primitives import serialization
    from admincenter import keys
    client, _, _, _ = env
    data = _login(client, PC_A)
    signed = json.loads(data["license"])
    payload = signed["payload"]
    public = serialization.load_pem_public_key(keys.public_pem())
    public.verify(base64.b64decode(signed["sig"]), keys.canonical(payload))
    assert payload["session_tag"] == hashlib.sha256(data["token"].encode()).hexdigest()
    assert payload["session_tag"] != data["token"]


def test_revoke_without_release_keeps_previous_lease(env):
    client, svc, _, _ = env
    a = _login(client, PC_A)
    r = client.post("/api/account/desktop/revoke", headers=_auth(a["token"]), json={"install_id": PC_A})
    assert r.status_code == 200
    assert _lease(client, a["token"], PC_A).status_code == 403
    b = _login(client, PC_B)
    assert b["state"] == "waiting_for_previous"
    assert _release(client, a["token"], PC_A).status_code == 200
    assert _lease(client, b["token"], PC_B).get_json()["state"] == "active"
