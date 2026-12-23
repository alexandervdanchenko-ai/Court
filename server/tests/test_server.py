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
    assert obj["payload"]["tariff"] == {"blocks": ["civil", "writs"], "seats": 2, "period_days": 30}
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
    r = client.post("/api/diag", json={"install_id": "inst-1", "key": key, "app_version": "0.54.0", "kind": "error", "message": msg})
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


# ------------------------------------------------------------- тариф и безопасность оплаты (К1)
def _post_payment(client, payload):
    body = json.dumps(payload).encode()
    sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/api/webhook/payment", data=body, content_type="application/json",
                       headers={"X-Signature": sig})


def _payments(st):
    return [dict(r) for r in st.conn.execute("SELECT * FROM payments ORDER BY id").fetchall()]


def test_firm_tariff_contains_period_and_price(tmp_path):
    st = Storage(tmp_path / "tariff.db")
    firm_id = st.create_firm("Платная фирма", period_days=45, price="1990.00")
    assert json.loads(st.firm(firm_id)["tariff"]) == {
        "blocks": [], "seats": 1, "period_days": 45, "price": "1990.00"}


def test_webhook_uses_tariff_period_and_decimal_amount(env):
    from datetime import datetime, timedelta
    client, st, _, _ = env
    firm_id = st.create_firm("Тариф 45 дней", days=10, period_days=45, price="1990.00")
    before = st.firm(firm_id)["paid_until"]
    r = _post_payment(client, {"firm_id": firm_id, "provider": "custom", "ext_id": "tariff-period",
                               "period_days": 2, "amount": "1990.0"})
    assert r.status_code == 200
    expected = (datetime.strptime(before, "%Y-%m-%d %H:%M:%S") + timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
    assert r.get_json()["paid_until"] == expected       # параметр webhook на 2 дня проигнорирован
    assert _payments(st)[0]["period_days"] == 45


def test_webhook_legacy_tariff_accepts_explicit_period(env):
    from datetime import datetime, timedelta
    client, st, firm_id, _ = env
    st.conn.execute("UPDATE firms SET tariff = ? WHERE id = ?", ('{"blocks": [], "seats": 2}', firm_id))
    st.conn.commit()
    before = st.firm(firm_id)["paid_until"]
    r = _post_payment(client, {"firm_id": firm_id, "provider": "custom", "ext_id": "legacy-period",
                               "period_days": 7})
    assert r.status_code == 200
    expected = (datetime.strptime(before, "%Y-%m-%d %H:%M:%S") + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    assert r.get_json()["paid_until"] == expected


def test_webhook_wrong_amount_rejected_without_extension(env):
    client, st, _, _ = env
    firm_id = st.create_firm("Цена по тарифу", period_days=45, price="1990.00")
    before = st.firm(firm_id)["paid_until"]
    r = _post_payment(client, {"firm_id": firm_id, "provider": "custom", "ext_id": "bad-amount",
                               "amount": "1990.01"})
    assert r.status_code == 400
    assert st.firm(firm_id)["paid_until"] == before
    assert _payments(st) == []


@pytest.mark.parametrize("as_string", [True, False])
def test_webhook_metadata_firm_id_has_priority(env, as_string):
    client, st, original_firm_id, key = env
    paid_firm_id = st.create_firm("Фирма из metadata")
    original_before = st.firm(original_firm_id)["paid_until"]
    paid_before = st.firm(paid_firm_id)["paid_until"]
    metadata_firm_id = str(paid_firm_id) if as_string else paid_firm_id
    r = _post_payment(client, {"metadata": {"firm_id": metadata_firm_id}, "firm_id": original_firm_id,
                               "key": key, "provider": "custom", "ext_id": f"metadata-{as_string}"})
    assert r.status_code == 200
    assert st.firm(original_firm_id)["paid_until"] == original_before
    assert st.firm(paid_firm_id)["paid_until"] > paid_before
    assert _payments(st)[0]["firm_id"] == paid_firm_id


def test_rejected_payment_does_not_lock_ext_id(env):
    client, st, _, _ = env
    firm_id = st.create_firm("Повтор после ошибки", period_days=20, price="1990.00")
    before = st.firm(firm_id)["paid_until"]
    payload = {"firm_id": firm_id, "provider": "custom", "ext_id": "same-payment", "amount": "1.00"}
    assert _post_payment(client, payload).status_code == 400
    assert st.firm(firm_id)["paid_until"] == before
    assert _payments(st) == []
    payload["amount"] = "1990.00"
    r = _post_payment(client, payload)
    assert r.status_code == 200
    assert st.firm(firm_id)["paid_until"] > before
    payments = _payments(st)
    assert len(payments) == 1 and payments[0]["amount"] == "1990.00"


# Диагностика не доверяет переданным клиентом firm_id и install_id без ключа.
def test_diag_requires_bound_key_and_rejects_foreign_installation(env):
    client, st, firm_id, key = env
    other = st.create_firm("other")
    other_key = st.issue_key(other)
    client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    client.post("/api/activate", json={"key": other_key, "install_id": "inst-2"})
    for body in ({"install_id": "inst-1"}, {"install_id": "inst-1", "key": other_key},
                 {"install_id": "inst-2", "key": key}, {"install_id": "unknown", "key": key},
                 {"install_id": "inst-1", "key": "z"}, {"install_id": 1, "key": key}):
        assert client.post("/api/diag", json=body).status_code == 403
    assert st.diag_logs() == []
    r = client.post("/api/diag", json={"install_id": "inst-1", "key": key,
                                     "firm_id": other, "message": "synthetic " + key})
    assert r.status_code == 200
    assert len(st.diag_logs(firm_id)) == 1 and not st.diag_logs(other)
    assert key not in st.diag_logs(firm_id)[0]["message"]
    st.revoke_key(key)
    assert client.post("/api/diag", json={"install_id": "inst-1", "key": key}).status_code == 403
    assert len(st.diag_logs(firm_id)) == 1


def test_diag_accepts_support_from_blocked_subscription(env):
    client, st, firm_id, key = env
    client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    st.set_status(firm_id, "blocked")
    assert client.post("/api/diag", json={"install_id": "inst-1", "key": key,
                                       "message": "test report"}).status_code == 200
    assert len(st.diag_logs(firm_id)) == 1


def test_diag_rejects_malformed_and_oversized_body(env):
    client, st, firm_id, key = env
    client.post("/api/activate", json={"key": key, "install_id": "inst-1"})
    assert client.post("/api/diag", json=[]).status_code == 400
    assert client.post("/api/diag", json={"install_id": "inst-1", "key": key,
                                       "message": {"secret": "not text"}}).status_code == 400
    assert client.post("/api/diag", json={"install_id": "inst-1", "key": key,
                                       "message": "x" * 140000}).status_code == 413
    assert not st.diag_logs()


def test_activation_cannot_reassign_foreign_installation_or_bypass_seats(env):
    client, st, firm_id, key = env
    other_id = st.create_firm("other", seats=1)
    other_key = st.issue_key(other_id)
    assert client.post("/api/activate", json={"key": key, "install_id": "victim"}).status_code == 200
    assert client.post("/api/activate", json={"key": other_key, "install_id": "own"}).status_code == 200
    assert client.post("/api/activate", json={"key": other_key, "install_id": "victim"}).status_code == 403
    assert st.installation("victim")["firm_id"] == firm_id
    assert st.seats_used(other_id) == 1
    assert client.post("/api/license", json={"key": key, "install_id": "victim"}).status_code == 200


def test_license_uses_bound_key_and_rejects_revoked_key(env):
    client, st, firm_id, key = env
    new_key = st.issue_key(firm_id)
    assert client.post("/api/activate", json={"key": key, "install_id": "i"}).status_code == 200
    assert client.post("/api/license", json={"key": new_key, "install_id": "i"}).status_code == 403
    assert client.post("/api/activate", json={"key": new_key, "install_id": "i"}).status_code == 200
    assert client.post("/api/license", json={"key": key, "install_id": "i"}).status_code == 403
    st.revoke_key(new_key)
    assert client.post("/api/license", json={"key": new_key, "install_id": "i"}).status_code == 403


def test_activation_concurrent_last_seat(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    db = tmp_path / "concurrent.db"
    st = Storage(db)
    firm = st.create_firm("one seat", seats=1)
    key = st.issue_key(firm)
    barrier = Barrier(2)

    def try_activate(name):
        local = Storage(db)
        try:
            barrier.wait(timeout=10)
            try:
                local.activate_installation(name, key)
                return True
            except ValueError:
                return False
        finally:
            local.conn.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = [pool.submit(try_activate, name) for name in ("one", "two")]
        assert sorted((a.result(timeout=15), b.result(timeout=15))) == [False, True]
    assert st.seats_used(firm) == 1


@pytest.mark.parametrize("body", [[], {"key": 123, "install_id": "x"},
                                     {"key": "x", "install_id": []}])
def test_activation_rejects_malformed_identity(env, body):
    client, _, _, _ = env
    assert client.post("/api/activate", json=body).status_code == 400
    assert client.post("/api/license", json=body).status_code == 403
