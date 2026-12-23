"""Device-class regression: one desktop lease, independent read-only mobile grant.

All accounts, tokens, node identifiers and data are synthetic; no network.
"""
import pytest

from test_desktop_sessions import _auth, _lease, _login, _release, PC_A, PC_B
from test_personal_relay import (
    env, pair, issue, read, publish, snapshot, headers, PHONE, OTHER, NODE, ISSUE
)


def active_permits(app, now):
    db = app.config["ACCOUNTS"].db
    return db.execute(
        "SELECT COUNT(*) FROM desktop_permits WHERE lease_until>? "
        "AND released_at IS NULL", (now,)
    ).fetchone()[0]


def revoke(c, desktop, scope, pc=PC_A):
    return c.post(ISSUE+"/revoke", headers=_auth(desktop),
                  json={"install_id": pc, "scope": scope})


def test_mobile_pair_and_revoke_preserve_active_desktop_seat(env):
    app, c, desktop, _, clock = env
    publisher, phone = pair(env)
    assert active_permits(app, clock[0]) == 1
    assert _lease(c, desktop, PC_A).json["state"] == "active"
    assert read(c, phone).status_code == 200

    # Revoke phone only: PC remains active and can publish; never a second seat.
    assert revoke(c, desktop, "mobile_read").status_code == 200
    assert read(c, phone).status_code == 403
    assert snapshot(c, publisher).status_code == 201
    assert _lease(c, desktop, PC_A).json["state"] == "active"
    assert active_permits(app, clock[0]) == 1

    phone2 = issue(c, desktop, "mobile_read", OTHER).json["token"]
    assert read(c, phone2, device=OTHER).status_code == 200
    # Revoking publisher alone cannot revoke the desktop account or phone grant.
    assert revoke(c, desktop, "desktop_publish").status_code == 200
    assert snapshot(c, publisher).status_code == 403
    assert read(c, phone2, device=OTHER).status_code == 200
    assert _lease(c, desktop, PC_A).json["state"] == "active"
    assert active_permits(app, clock[0]) == 1


@pytest.mark.parametrize("scope", ["mobile_read", "desktop_publish"])
def test_sync_credential_cannot_become_desktop_or_account_token(env, scope):
    app, c, desktop, _, clock = env
    publisher, phone = pair(env)
    raw, device = (phone, PHONE) if scope == "mobile_read" else (publisher, PC_A)
    for claimed_id in (device, PC_A, PC_B):
        assert _lease(c, raw, claimed_id).status_code == 403
        assert _release(c, raw, claimed_id).status_code == 403
        assert c.post("/api/account/desktop/revoke", headers=_auth(raw),
                      json={"install_id": claimed_id}).status_code == 403
        assert c.post("/api/account/desktop/payment-check", headers=_auth(raw),
                      json={"install_id": claimed_id}).status_code == 403
        assert issue(c, raw, "desktop_publish", claimed_id, install=claimed_id).status_code == 403
    assert c.get("/api/account/me", headers=_auth(raw)).status_code == 401
    assert revoke(c, raw, "mobile_read").status_code == 403
    for path in ("commands", "journal"):
        assert c.get("/api/sync/"+path, headers=headers(raw, device)).status_code == 403
        assert c.post("/api/sync/"+path, headers=headers(raw, device), json={}).status_code in (403,405)
    assert _lease(c, desktop, PC_A).json["state"] == "active"
    assert active_permits(app, clock[0]) == 1


def test_legacy_relay_repairs_phone_without_extra_desktop_and_pc_transfer(env):
    app, c, desktop, _, clock = env
    publisher, phone = pair(env)
    # The current *disabled-by-default relay only* has one token per scope.
    # This documents its legacy behaviour, not a product-wide phone-count decision.
    next_phone = issue(c, desktop, "mobile_read", OTHER).json["token"]
    assert read(c, phone).status_code == 403
    assert read(c, next_phone, device=OTHER).status_code == 200
    assert read(c, next_phone, device=PHONE).status_code == 403
    assert _lease(c, desktop, PC_A).json["state"] == "active"
    assert active_permits(app, clock[0]) == 1

    new = _login(c, PC_B)
    assert new["state"] == "waiting_for_previous" and "license" not in new
    # Old desktop-session-bound relay credentials are invalid until explicit re-pair.
    assert read(c, next_phone, device=OTHER).status_code == 403
    assert snapshot(c, publisher).status_code == 403
    assert _lease(c, new["token"], PC_B).json["state"] == "waiting_for_previous"
    assert active_permits(app, clock[0]) == 1
    assert _release(c, desktop, PC_A).status_code == 200
    assert _lease(c, new["token"], PC_B).json["state"] == "active"
    assert active_permits(app, clock[0]) == 1
    assert _lease(c, desktop, PC_A).status_code == 403

    node = "pc-personal-b"
    pub2 = issue(c, new["token"], device=PC_B, node=node, install=PC_B).json["token"]
    assert publish(c, pub2, node=node, device=PC_B).status_code == 200
    assert snapshot(c, pub2, node=node, device=PC_B).status_code == 201
    paired = issue(c, new["token"], "mobile_read", OTHER, node=node, install=PC_B)
    assert paired.status_code == 200
    assert read(c, paired.json["token"], device=OTHER).status_code == 200
    assert active_permits(app, clock[0]) == 1


def test_mobile_and_publisher_tokens_cannot_unlock_real_desktop_entitlement(env, monkeypatch):
    import sqlite3
    from datetime import datetime, timezone
    from admincenter import keys
    from courtmon import license as lic, secretstore, mcp_policy

    app, c, desktop, _, clock = env
    publisher, phone = pair(env)
    lease = _lease(c, desktop, PC_A).json["license"]
    monkeypatch.setattr(lic, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(lic, "SERVER_PUBLIC_KEY_PEM", keys.public_pem())
    monkeypatch.setattr(lic, "_utcnow", lambda: datetime.fromtimestamp(
        clock[0], timezone.utc).replace(tzinfo=None))

    class DesktopDB:
        def __init__(self):
            self.conn = sqlite3.connect(":memory:")
            self.conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
            self.conn.commit()
        def get_setting(self, key, default=""):
            row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default
        def set_setting(self, key, value):
            self.conn.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
            self.conn.commit()

    db = DesktopDB()
    # Stub only the OS protection interface; evaluate the actual signed desktop
    # license and token parser/client policy with real server-issued test tokens.
    values = {}
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "unprotect", lambda x: values[x])
    def install(raw):
        protected = secretstore.PREFIX + "synthetic-sealed-test-value"
        values[protected] = raw
        db.set_setting(lic.SETTING_ACCOUNT_TOKEN, protected)

    try:
        db.set_setting("install_id", PC_A)
        db.set_setting(lic.SETTING_ACCOUNT_EMAIL, "lawyer@example.invalid")
        db.set_setting(lic.SETTING_ACCOUNT_STATUS, "active")
        monkeypatch.setattr(lic, "_load_state", lambda _: {"blob": lease})
        install(desktop)
        assert lic.verify_blob(lease) is not None
        assert lic.background_allowed(db)
        mcp_policy.set_policy(db, "documents", True)
        assert mcp_policy.allowed(db, "list_cases", {})

        for raw in (phone, publisher, phone[4:], publisher[4:]):
            install(raw)
            # Stripping the scope prefix cannot match the signed session binding.
            assert lic.is_blocked(db)
            assert not lic.background_allowed(db)
            assert mcp_policy.current(db) == ("off", False)
            assert not mcp_policy.allowed(db, "list_cases", {})
            assert not mcp_policy.allowed(db, "prepare_mos_document", {})
            with pytest.raises(lic.LicenseDenied):
                with lic.paid_operation(db):
                    pytest.fail("sync credential entered a paid desktop operation")

        install(desktop)
        assert lic.background_allowed(db)
        assert mcp_policy.allowed(db, "list_cases", {})
    finally:
        db.conn.close()