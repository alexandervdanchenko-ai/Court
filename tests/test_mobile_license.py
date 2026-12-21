"""Подписанная лицензия в снимке для iPhone (К1)."""
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from courtmon import license as LIC
from courtmon import mobile, sync as SY
from courtmon.db import Database

DEV_PRIV = Path(__file__).resolve().parents[1] / "server" / "keys" / "dev_ed25519_private.pem"


def _utc(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _sign(payload):
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(DEV_PRIV.read_bytes(), password=None)
    sig = key.sign(LIC.canonical(payload))
    return json.dumps({"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}, ensure_ascii=False)


def _license(db, lock_mode="hard"):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    payload = {
        "format": "courtmon-license/1",
        "firm": "ООО Ромашка",
        "firm_id": "firm-test-1",
        "install_id": LIC.install_id(db),
        "tariff": {"blocks": ["civil"], "seats": 1},
        "paid_until": _utc(now + timedelta(days=30)),
        "status": "active",
        "issued_at": _utc(now),
        "nonce": "0011223344556677",
    }
    if lock_mode is not None:
        payload["lock_mode"] = lock_mode
    return _sign(payload)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    cases = tmp_path / "Дела"
    cases.mkdir()
    monkeypatch.setattr(SY, "_cases_root", lambda: cases)
    db = Database(tmp_path / "pc.db")
    db.set_setting("sync_node", "pc1")
    return db


def test_snapshot_contains_valid_license_when_enabled(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    blob = _license(db)
    ok, message = LIC.apply_license(db, blob)
    assert ok, message

    snap = mobile.build(db)
    assert snap["license"] == blob
    payload = LIC.verify_blob(snap["license"])
    assert payload is not None
    assert payload["firm"] == "ООО Ромашка" and payload["lock_mode"] == "hard"


def test_snapshot_omits_saved_license_when_disabled(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    ok, message = LIC.apply_license(db, _license(db))
    assert ok, message
    db.set_setting(LIC.SETTING_ENABLED, "0")

    snap = mobile.build(db)
    assert "license" not in snap


def test_snapshot_omits_missing_license_when_enabled(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    assert "license" not in mobile.build(db)
