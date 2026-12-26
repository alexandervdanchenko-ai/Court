"""Личный аккаунт, trial, rate limit и восстановление: синтетическая почта."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter import create_app  # noqa: E402
from admincenter.accounts import TRIAL_DAYS, WINDOW  # noqa: E402

from registration_policy_fixture import enable, ACCEPTANCE

EMAIL = "lawyer@example.invalid"
PASSWORD = "sufficient test password"
NEW_PASSWORD = "another test password"


@pytest.fixture
def env(tmp_path):
    sent = []
    time = [1800000000]
    app = create_app(tmp_path / "test.db", account_mailer=lambda *args: sent.append(args),
                     account_clock=lambda: time[0])
    enable(app.config["ACCOUNTS"])
    return app.test_client(), app.config["ACCOUNTS"], sent, time


def _register(env, email=EMAIL):
    client, svc, sent, time = env
    response = client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": email, "password": "ignored"})
    assert response.status_code == 202
    assert sent[-1][1] == "register"
    raw = sent[-1][2]
    assert raw not in response.get_data(as_text=True)
    response = client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": raw, "password": PASSWORD})
    assert response.status_code == 200 and response.get_json()["ok"]
    return raw


def _login(client, email=EMAIL, password=PASSWORD):
    return client.post("/api/account/login", json={"email": email, "password": password})


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_email_verification_creates_one_trial_and_no_plaintext(env):
    client, svc, sent, time = env
    response = client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": "LAWYER@EXAMPLE.INVALID"})
    raw = sent[-1][2]
    assert raw not in response.get_data(as_text=True)
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 0
    row = svc.db.execute("SELECT * FROM account_challenges").fetchone()
    assert row["token_hash"] == hashlib.sha256(raw.encode()).hexdigest()
    assert _login(client).status_code == 401
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": raw, "password": PASSWORD}).status_code == 200
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": raw, "password": PASSWORD}).status_code == 400
    a = svc.db.execute("SELECT * FROM personal_accounts").fetchone()
    assert a["email"] == EMAIL and a["trial_until"] == time[0] + TRIAL_DAYS * 86400
    assert PASSWORD not in a["password_hash"] and a["password_hash"].startswith("scrypt:")
    firm = svc.st.firm(a["firm_id"])
    tariff = json.loads(firm["tariff"])
    assert tariff == {"blocks": [], "seats": 1, "period_days": 30, "price": "2000.00"}
    assert firm["lock_mode"] == "hard"
    assert client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL}).status_code == 202
    assert len(sent) == 1
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 1


def test_registration_replaces_unused_challenge_without_creating_account(env):
    client, svc, sent, _ = env
    client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL})
    old = sent[-1][2]
    client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL})
    fresh = sent[-1][2]
    assert old != fresh
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": old, "password": PASSWORD}).status_code == 400
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": fresh, "password": PASSWORD}).status_code == 200


def test_login_personal_profile_logout_and_expired_subscription_support(env):
    client, svc, _, time = env
    _register(env)
    logged = _login(client)
    assert logged.status_code == 200
    token = logged.get_json()["token"]
    assert token != svc.db.execute("SELECT token_hash FROM account_sessions").fetchone()[0]
    res = client.get("/api/account/me", headers=_auth(token))
    assert res.status_code == 200 and res.headers["Cache-Control"] == "no-store"
    data = res.get_json()
    assert data["active"] and data["email"] == EMAIL and data["price_rub"] == "2000.00"
    assert data["unlimited_cases"] is True
    assert "firm_id" not in data and "pay_token" not in data and "key" not in data
    assert client.get("/api/account/me").status_code == 401
    assert client.post("/api/account/logout", headers=_auth(token)).status_code == 200
    assert client.get("/api/account/me", headers=_auth(token)).status_code == 401
    time[0] += 8*86400
    token2 = _login(client).get_json()["token"]
    assert client.get("/api/account/me", headers=_auth(token2)).get_json()["active"] is False


def test_five_wrong_passwords_lock_then_recover_and_clear_sessions(env):
    client, svc, sent, time = env
    _register(env)
    token = _login(client).get_json()["token"]
    for _ in range(5):
        assert _login(client, password="wrong").status_code == 401
    assert _login(client).status_code == 429
    # Failed attempts never log out an existing session.
    assert client.get("/api/account/me", headers=_auth(token)).status_code == 200
    assert client.post("/api/account/reset", json={"email": EMAIL}).status_code == 202
    raw = sent[-1][2]
    assert sent[-1][1] == "reset"
    assert client.post("/api/account/reset/complete", json={"token": raw, "password": NEW_PASSWORD}).status_code == 200
    assert client.post("/api/account/reset/complete", json={"token": raw, "password": PASSWORD}).status_code == 400
    assert client.get("/api/account/me", headers=_auth(token)).status_code == 401
    assert _login(client).status_code == 401
    assert _login(client, password=NEW_PASSWORD).status_code == 200
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 1


def test_lock_automatically_expires_after_timeout(env):
    client, _, _, time = env
    _register(env)
    for _ in range(5):
        _login(client, password="wrong")
    assert _login(client).status_code == 429
    time[0] += WINDOW
    assert _login(client).status_code == 200


def test_expired_challenge_and_unknown_reset_generic(env):
    client, svc, sent, time = env
    assert client.post("/api/account/reset", json={"email": EMAIL}).status_code == 202
    assert not sent
    client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL})
    raw = sent[-1][2]
    time[0] += 31*60
    assert client.post("/api/account/verify", json={"acceptance":ACCEPTANCE, "token": raw, "password": PASSWORD}).status_code == 400
    assert svc.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0] == 0


def test_email_challenge_rate_limit_and_mailer_disabled(env, tmp_path):
    client, _, sent, _ = env
    for _ in range(5):
        assert client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL}).status_code == 202
    assert len(sent) == 3
    app = create_app(tmp_path / "no-mail.db")
    assert app.test_client().post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL}).status_code == 503
    assert app.config["ACCOUNTS"].db.execute("SELECT COUNT(*) FROM account_challenges").fetchone()[0] == 0


@pytest.mark.parametrize("email", ["a", "a@invalid", "a..b@example.invalid", "a@x_.invalid", "a@b.invalid\nInjected: x"])
def test_invalid_email_rejected(env, email):
    client, _, sent, _ = env
    assert client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": email}).status_code == 400
    assert not sent


def test_account_and_trial_creation_roll_back_together(env):
    import sqlite3
    client, svc, sent, time = env
    client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL})
    raw = sent[-1][2]
    svc.db.execute("CREATE TRIGGER reject_test BEFORE INSERT ON personal_accounts "
                   "BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
    svc.db.commit()
    with pytest.raises(sqlite3.IntegrityError):
        svc.complete_challenge(raw, PASSWORD, "register", "local-test", acceptance=ACCEPTANCE)
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 0
    assert svc.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0] == 0
    svc.db.execute("DROP TRIGGER reject_test")
    svc.db.commit()
    svc.complete_challenge(raw, PASSWORD, "register", "local-test", acceptance=ACCEPTANCE)
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 1


def test_concurrent_verification_creates_one_trial(env):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from admincenter.accounts import Accounts, AuthError
    from admincenter.storage import Storage
    client, svc, sent, time = env
    client.post("/api/account/register", json={"acceptance":ACCEPTANCE, "email": EMAIL})
    raw = sent[-1][2]
    barrier = Barrier(2)

    def verify():
        st = Storage(svc.st.path)
        account_service = Accounts(st, clock=lambda: time[0])
        enable(account_service)
        try:
            barrier.wait(timeout=10)
            try:
                account_service.complete_challenge(raw, PASSWORD, "register", "local-test", acceptance=ACCEPTANCE)
                return True
            except AuthError:
                return False
        finally:
            st.conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(verify) for _ in range(2)]
        assert sorted((a.result(timeout=15), b.result(timeout=15))) == [False, True]
    assert svc.db.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 1
    assert svc.db.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0] == 1


def test_web_session_expires_without_extending_subscription(env):
    from admincenter.accounts import SESSION_TTL
    client, svc, sent, time = env
    _register(env)
    token = _login(client).get_json()["token"]
    before = svc.db.execute("SELECT trial_until FROM personal_accounts").fetchone()[0]
    time[0] += SESSION_TTL
    assert client.get("/api/account/me", headers=_auth(token)).status_code == 401
    assert _login(client).status_code == 200
    assert svc.db.execute("SELECT trial_until FROM personal_accounts").fetchone()[0] == before
