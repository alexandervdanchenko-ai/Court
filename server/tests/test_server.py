"""Проверки админ-центра (локально, через тестовый клиент Flask - без VPS)."""
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from admincenter import create_app, keys as KEYS  # noqa: E402
from admincenter.storage import Storage, generate_key, valid_key_format  # noqa: E402

SECRET = "общий-секрет-платёжного-сервиса"


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "ac.db"
    st = Storage(db)
    firm_id = st.create_firm("ООО Ромашка", blocks=["civil", "writs"], seats=2, days=30)
    key = st.issue_key(firm_id)
    app = create_app(db, webhook_secret=SECRET)
    return app.test_client(), st, firm_id, key


def test_generated_key_valid():
    for _ in range(20):
        k = generate_key()
        assert len(k) >= 50 and valid_key_format(k)


def test_activate_and_signature(env):
    client, st, firm_id, key = env
    r = client.post("/api/activate", json={"key": key, "install_id": "inst-1", "machine_info": "Windows 11 / PC"})
    assert r.status_code == 200
    blob = r.get_json()["license"]
    obj = json.loads(blob)
    # подпись проверяется открытым ключом сервера
    import base64
    from cryptography.hazmat.primitives import serialization
    pub = serialization.load_pem_public_key(KEYS.public_pem())
    pub.verify(base64.b64decode(obj["sig"]), KEYS.canonical(obj["payload"]))
    assert obj["payload"]["firm"] == "ООО Ромашка"
    assert obj["payload"]["tariff"] == {"blocks": ["civil", "writs"], "seats": 2}
    assert obj["payload"]["install_id"] == "inst-1"


def test_bad_key_rejected(env):
    client, st, firm_id, key = env
    r = client.post("/api/activate", json={"key": "short", "install_id": "inst-1"})
    assert r.status_code == 400
    r = client.post("/api/activate", json={"key": "A" * 60, "install_id": "inst-1"})  # один регистр
    assert r.status_code == 400


def test_seats_limit(env):
    client, st, firm_id, key = env
    assert client.post("/api/activate", json={"key": key, "install_id": "i1"}).status_code == 200
    assert client.post("/api/activate", json={"key": key, "install_id": "i2"}).status_code == 200
    assert client.post("/api/activate", json={"key": key, "install_id": "i3"}).status_code == 403  # мест только 2
    # уже привязанная установка активируется повторно всегда
    assert client.post("/api/activate", json={"key": key, "install_id": "i1"}).status_code == 200


def test_webhook_extends_and_requires_signature(env):
    client, st, firm_id, key = env
    before = st.firm(firm_id)["paid_until"]
    body = json.dumps({"firm_id": firm_id, "provider": "robokassa", "ext_id": "p-100", "period_days": 30}).encode()
    # без подписи - отказ
    assert client.post("/api/webhook/payment", data=body, content_type="application/json").status_code == 403
    sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    r = client.post("/api/webhook/payment", data=body, content_type="application/json", headers={"X-Signature": sig})
    assert r.status_code == 200
    assert r.get_json()["paid_until"] > before
    # идемпотентность: повтор того же платежа не продлевает повторно
    r2 = client.post("/api/webhook/payment", data=body, content_type="application/json", headers={"X-Signature": sig})
    assert r2.get_json()["paid_until"] == r.get_json()["paid_until"]


def test_license_check_after_activate(env):
    client, st, firm_id, key = env
    client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    r = client.post("/api/license", json={"key": key, "install_id": "inst-1"})
    assert r.status_code == 200 and "license" in r.get_json()
    # неактивированная установка
    assert client.post("/api/license", json={"key": key, "install_id": "nope"}).status_code == 403


def test_diag_sanitized(env):
    client, st, firm_id, key = env
    client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    msg = "Ошибка у клиента Иванов И.И., тел +7 930 088-69-11, почта test@example.ru, токен 123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"
    r = client.post("/api/diag", json={"install_id": "inst-1", "app_version": "0.54.0", "kind": "error", "message": msg})
    assert r.status_code == 200
    logs = st.diag_logs(firm_id)
    assert logs and "example.ru" not in logs[0]["message"]
    assert "930 088" not in logs[0]["message"]
    assert "123456:ABCDEFG" not in logs[0]["message"]


# ------------------------------------------------------------- режим блокировки lock_mode (К1)
def test_license_contains_default_hard_lock_mode(env):
    client, st, firm_id, key = env
    r = client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    obj = json.loads(r.get_json()["license"])
    assert obj["payload"]["lock_mode"] == "hard"     # коммерческие клиенты по умолчанию - жёсткая блокировка


def test_lock_mode_soft_issued_after_change(env):
    client, st, firm_id, key = env
    st.set_lock_mode(firm_id, "soft")
    r = client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    obj = json.loads(r.get_json()["license"])
    assert obj["payload"]["lock_mode"] == "soft"
    import pytest as _pt
    with _pt.raises(ValueError):
        st.set_lock_mode(firm_id, "medium")          # неизвестный режим отклоняется


def test_lock_mode_migration_existing_db(tmp_path):
    """База админ-центра старой схемы (без lock_mode): колонка добавляется, старые фирмы остаются мягкими."""
    import sqlite3
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE firms (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                 "tariff TEXT NOT NULL DEFAULT '{}', paid_until TEXT, status TEXT NOT NULL DEFAULT 'active', "
                 "created_at TEXT NOT NULL)")
    conn.execute("INSERT INTO firms(name, tariff, paid_until, status, created_at) "
                 "VALUES ('Старая фирма', '{}', '2026-01-01 00:00:00', 'active', '2025-12-01 00:00:00')")
    conn.commit(); conn.close()
    st = Storage(db)
    firm = st.firm(1)
    assert firm["lock_mode"] == "soft"               # поведение существующих фирм не меняется
    new_id = st.create_firm("Новая фирма")
    assert st.firm(new_id)["lock_mode"] == "hard"    # новые - жёсткие по умолчанию
