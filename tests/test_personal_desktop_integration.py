"""Client-server personal desktop protocol on local Flask test client.
No external HTTP or real Windows credentials; DPAPI is synthetic.
"""
import base64
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import license as LIC, secretstore
from courtmon.db import Database

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from admincenter import create_app, keys  # noqa: E402


def test_personal_desktop_two_clients_with_real_server_protocol(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    private = tmp_path / "synthetic.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    private.chmod(0o600)
    monkeypatch.setenv("COURTMON_LICENSE_MODE", "production")
    monkeypatch.setenv("LICENSE_PRIVATE_KEY", str(private))
    sent = []
    app = create_app(tmp_path / "server.db", account_mailer=lambda *args: sent.append(args))
    client = app.test_client()
    email, password = "lawyer@example.invalid", "synthetic test password"
    assert client.post("/api/account/register", json={"email": email}).status_code == 202
    assert client.post("/api/account/verify", json={"token": sent[-1][2], "password": password}).status_code == 200
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "DEFAULT_SERVER", "https://license.example.invalid")
    monkeypatch.setattr(LIC, "SERVER_PUBLIC_KEY_PEM", keys.public_pem())
    monkeypatch.setattr(secretstore, "available", lambda: True)
    monkeypatch.setattr(secretstore, "_call", lambda op, data: b"test:" + data if op == "CryptProtectData" else data[5:])
    def transport(db, endpoint, body, token=None):
        response = client.post(endpoint, json=body, headers={"Authorization": "Bearer " + token} if token else {})
        return response.status_code, response.get_json()
    monkeypatch.setattr(LIC, "_account_post", transport)
    a, b = Database(tmp_path / "a.db"), Database(tmp_path / "b.db")
    assert LIC.install_id(a) != LIC.install_id(b)
    assert LIC.desktop_login(a, email, password)[0] and not LIC.hard_locked(a)
    old_token = LIC._secure_account_token(a)
    ok, detail = LIC.desktop_login(b, email, password)
    assert not ok and isinstance(detail, LIC.DesktopTransferRequiredMessage) and LIC.hard_locked(b)
    assert not LIC._secure_account_token(b)
    assert LIC.refresh(a)[0] and not LIC.hard_locked(a)
    assert not LIC.desktop_login(b, email, password, transfer=True)[0] and LIC.hard_locked(b)
    assert LIC.block_details(b)["reason"] == "waiting_for_previous"
    with LIC.paid_operation(a):
        assert not LIC.refresh(a)[0] and LIC.hard_locked(a)
        assert not LIC.refresh(b)[0]
        assert not LIC.release_after_drain(a)
    assert LIC.release_after_drain(a)
    assert not LIC._secure_account_token(a)
    assert LIC.refresh(b)[0] and not LIC.hard_locked(b)
    assert LIC.hard_locked(a)
    assert a.conn.execute("SELECT COUNT(*) FROM license_state").fetchone()[0] == 0
    assert password not in b.path.read_bytes().decode("latin1")


def test_commercial_login_requires_dpapi(tmp_path, monkeypatch):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(secretstore, "available", lambda: False)
    db = Database(tmp_path / "client.db")
    def forbidden(*args, **kwargs):
        raise AssertionError("no request without protected storage")
    monkeypatch.setattr(LIC, "_account_post", forbidden)
    assert not LIC.desktop_login(db, "lawyer@example.invalid", "synthetic test password")[0]
    assert LIC.hard_locked(db)
