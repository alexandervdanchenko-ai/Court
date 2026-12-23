"""Проверки коммерческого механизма (лицензия, шифрование, диагностика).

Главное требование безопасности: пока лицензирование выключено, поведение программы не меняется и база НЕ
шифруется. Остальное - цикл подпись/проверка, блокировка после истечения и льготного периода (с сохранением
просмотра и выгрузки), обратимость шифрования с резервной копией."""
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from courtmon import datacrypt as DC
from courtmon import diag as DIAG
from courtmon import license as LIC
from courtmon.blocks import block_enabled
from courtmon.db import Database

DEV_PRIV = Path(__file__).resolve().parents[1] / "server" / "keys" / "dev_ed25519_private.pem"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _sign(payload):
    """Подписать лицензию закрытым ключом разработки (парный встроенному в клиент открытому)."""
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(DEV_PRIV.read_bytes(), password=None)
    sig = key.sign(LIC.canonical(payload))
    return json.dumps({"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}, ensure_ascii=False)


def _license(db, paid_until, status="active", tariff=None, install_id=None, lock_mode=None):
    payload = {
        "format": "courtmon-license/1",
        "firm": "ООО Ромашка",
        "install_id": install_id if install_id is not None else LIC.install_id(db),
        "tariff": tariff or {"blocks": [], "seats": 1},
        "paid_until": paid_until,
        "status": status,
        "issued_at": _utc(_now()),
        "nonce": "0011223344556677",
    }
    if lock_mode is not None:
        payload["lock_mode"] = lock_mode
    return payload


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    return Database(tmp_path / "court_monitor.db")


# ------------------------------------------------------------- (1) выключено - поведение не меняется
def test_disabled_changes_nothing(db, tmp_path):
    assert LIC.enabled(db) is False
    assert LIC.is_blocked(db) is False            # никогда не блокирует
    assert LIC.background_allowed(db) is True
    assert DC.enabled(db) is False                # шифрование выключено
    # все блоки функций доступны как раньше
    for name in ("civil", "writs", "ai", "sync", "portals"):
        assert block_enabled(db, name) is True
    # таблица состояния лицензии пуста
    assert db.conn.execute("SELECT COUNT(*) FROM license_state").fetchone()[0] == 0
    # файл базы на диске - обычный SQLite, не зашифрован
    db.conn.commit()
    head = Path(tmp_path / "court_monitor.db").read_bytes()[:16]
    assert head.startswith(b"SQLite format 3")
    assert DC.is_encrypted(tmp_path / "court_monitor.db") is False
    # диагностика не отправляется
    assert DIAG.send_enabled(db) is False


# ------------------------------------------------------------- (2) цикл подпись/проверка и защита от подделки
def test_sign_verify_cycle(db):
    blob = _sign(_license(db, paid_until=_utc(_now() + timedelta(days=30))))
    payload = LIC.verify_blob(blob)
    assert payload is not None and payload["firm"] == "ООО Ромашка"
    ok, _ = LIC.apply_license(db, blob)
    assert ok


def test_tampered_period_fails(db):
    blob = _sign(_license(db, paid_until=_utc(_now() - timedelta(days=LIC.GRACE_DAYS + 1))))
    obj = json.loads(blob)
    obj["payload"]["paid_until"] = _utc(_now() + timedelta(days=3650))  # подделка срока
    assert LIC.verify_blob(json.dumps(obj, ensure_ascii=False)) is None
    # и правка кэша в базе ничего не даёт: истина в подписи
    db.set_setting(LIC.SETTING_ENABLED, "1")
    LIC.apply_license(db, blob)                   # исходная (истёкшая) лицензия
    db.conn.execute("UPDATE license_state SET paid_until = ? WHERE id = 1",
                    (_utc(_now() + timedelta(days=3650)),))
    db.conn.commit()
    assert LIC.is_blocked(db) is True             # подпись перекрывает подделанный столбец


# ------------------------------------------------------------- (3) истечение + льготный период -> блокировка
def test_block_after_expiry_and_grace(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    now = _now()
    # внутри льготного периода (истекло 2 дня назад) - ещё работает
    LIC.apply_license(db, _sign(_license(db, paid_until=_utc(now - timedelta(days=2)))))
    assert LIC.is_blocked(db) is False
    # истекло и 5 льготных дней прошли
    LIC.apply_license(db, _sign(_license(db, paid_until=_utc(now - timedelta(days=LIC.GRACE_DAYS + 1)))))
    assert LIC.is_blocked(db) is True
    assert LIC.background_allowed(db) is False
    # просмотр и выгрузка своих дел доступны и при блокировке
    assert LIC.view_export_allowed(db) is True
    # активная подписка - не заблокировано
    LIC.apply_license(db, _sign(_license(db, paid_until=_utc(now + timedelta(days=10)))))
    assert LIC.is_blocked(db) is False


def test_tariff_limits_blocks(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    LIC.apply_license(db, _sign(_license(db, paid_until=_utc(_now() + timedelta(days=30)),
                                         tariff={"blocks": ["civil"], "seats": 1})))
    assert block_enabled(db, "civil") is True
    assert block_enabled(db, "ai") is False       # тариф не включает блок «ИИ-помощник»


# ------------------------------------------------------------- (5) режим блокировки soft/hard (К1)
def _expired(db, **kw):
    """Применить лицензию с истёкшим оплаченным периодом и льготой (доступ заблокирован)."""
    db.set_setting(LIC.SETTING_ENABLED, "1")
    blob = _sign(_license(db, paid_until=_utc(_now() - timedelta(days=LIC.GRACE_DAYS + 1)), **kw))
    ok, _ = LIC.apply_license(db, blob)
    assert ok


def test_lock_mode_default_soft(db):
    _expired(db)                                # лицензия режим не задаёт, локальной настройки нет
    assert LIC.is_blocked(db) is True
    assert LIC.lock_mode(db) == "soft"          # прежнее (мягкое) поведение по умолчанию
    assert LIC.hard_locked(db) is False
    assert LIC.view_export_allowed(db) is True
    assert LIC.ui_allowed(db) is True


def test_hard_lock_from_signed_license(db):
    _expired(db, lock_mode="hard")              # владелец задал жёсткую блокировку в подписанной лицензии
    assert LIC.lock_mode(db) == "hard"
    assert LIC.hard_locked(db) is True
    assert LIC.view_export_allowed(db) is False  # интерфейс закрыт до оплаты
    assert LIC.ui_allowed(db) is False
    info = LIC.block_details(db)
    assert info["hard_locked"] is True and info["reason"] == "expired"
    assert info["firm"] == "ООО Ромашка" and info["paid_until"]
    assert "Оплаченный период" in info["reason_text"]


def test_local_soft_cannot_weaken_server_hard(db):
    _expired(db, lock_mode="hard")
    db.set_setting(LIC.SETTING_LOCK_MODE, "soft")   # локальная настройка НЕ смягчает режим владельца
    assert LIC.lock_mode(db) == "hard"
    assert LIC.hard_locked(db) is True


def test_local_hard_mode_when_license_silent(db):
    _expired(db)                                # лицензия режим не задаёт (старый формат)
    db.set_setting(LIC.SETTING_LOCK_MODE, "hard")
    assert LIC.lock_mode(db) == "hard"
    assert LIC.hard_locked(db) is True


def test_local_hard_can_strengthen_server_soft(db):
    _expired(db, lock_mode="soft")
    db.set_setting(LIC.SETTING_LOCK_MODE, "hard")   # усилить локально можно, смягчить - нельзя
    assert LIC.lock_mode(db) == "hard"


def test_hard_mode_does_not_block_active_subscription(db):
    db.set_setting(LIC.SETTING_ENABLED, "1")
    db.set_setting(LIC.SETTING_LOCK_MODE, "hard")
    LIC.apply_license(db, _sign(_license(db, paid_until=_utc(_now() + timedelta(days=10)), lock_mode="hard")))
    assert LIC.is_blocked(db) is False
    assert LIC.hard_locked(db) is False          # активная подписка - никакой блокировки
    assert LIC.ui_allowed(db) is True


def test_disabled_never_hard_locked(db):
    db.set_setting(LIC.SETTING_LOCK_MODE, "hard")
    assert LIC.enabled(db) is False
    assert LIC.hard_locked(db) is False          # выключенный механизм ничего не блокирует
    assert LIC.ui_allowed(db) is True


def test_tampered_blob_does_not_weaken_hard_mode(db):
    _expired(db, lock_mode="hard")
    # порча кэша лицензии (попытка обхода): подпись перестаёт сходиться, но режим владельца сохраняется
    db.conn.execute("UPDATE license_state SET blob = '{\"payload\": {}, \"sig\": \"\"}' WHERE id = 1")
    db.conn.commit()
    assert LIC.is_blocked(db) is True
    assert LIC.server_lock_mode(db) == "hard"    # последний действительный режим владельца
    assert LIC.hard_locked(db) is True


def test_unlock_by_new_license_restores_access(db):
    _expired(db, lock_mode="hard")
    assert LIC.hard_locked(db) is True
    ok, _ = LIC.apply_license(db, _sign(_license(db, paid_until=_utc(_now() + timedelta(days=30)),
                                                 lock_mode="hard")))
    assert ok
    assert LIC.hard_locked(db) is False          # оплата -> обычная работа, данные на месте
    assert LIC.ui_allowed(db) is True


# ------------------------------------------------------------- (4) шифрование обратимо + резервная копия
def test_encrypt_bytes_roundtrip(db):
    db.set_setting(LIC.SETTING_KEY, "A" * 25 + "a" * 25 + "9")   # ключ активации для вывода ключа шифрования
    key = DC.derive_key(db)
    assert len(key) == 32
    data = "Данные дела: решение суда, суммы, стороны".encode("utf-8")
    blob = DC.encrypt_bytes(key, data)
    assert blob.startswith(DC.MAGIC) and blob != data
    assert DC.decrypt_bytes(key, blob) == data


def test_enable_disable_reversible_with_backup(db, tmp_path):
    db.set_setting(LIC.SETTING_KEY, "B" * 25 + "b" * 25 + "7")
    from courtmon.paths import cases_root
    f = cases_root() / "акт.txt"
    original = "Текст судебного акта по делу".encode("utf-8")
    f.write_bytes(original)
    n, backup_copy = DC.enable(db)
    assert n >= 1
    assert Path(backup_copy).exists()             # резервная копия базы сделана до преобразования
    assert DC.is_encrypted(f) is True
    assert f.read_bytes() != original
    assert DC.enabled(db) is True
    # обратное преобразование
    m = DC.disable(db)
    assert m >= 1
    assert f.read_bytes() == original             # данные совпадают после расшифровки
    assert DC.enabled(db) is False


# ------------------------------------------------------------- диагностика: обезличивание
def test_diag_sanitize():
    t = DIAG.sanitize("Иванов И.И., +7 930 088-69-11, mail@test.ru, 123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ0")
    assert "test.ru" not in t and "930 088" not in t and "123456:ABCDEFG" not in t


@pytest.fixture
def commercial(db, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    from courtmon import secretstore
    # Synthetic DPAPI fixture, real Windows DPAPI test stays separate.
    monkeypatch.setattr(secretstore, "available", lambda: True)
    def fake_dpapi(operation, data):
        if operation == "CryptProtectData":
            return b"fixture:" + data
        assert data.startswith(b"fixture:")
        return data[len(b"fixture:"):]
    monkeypatch.setattr(secretstore, "_call", fake_dpapi)
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    monkeypatch.setattr(LIC, "DEFAULT_SERVER", "https://license.example.test")
    monkeypatch.setattr(LIC, "SERVER_PUBLIC_KEY_PEM", key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    def sign(payload):
        return json.dumps({"payload": payload, "sig": base64.b64encode(key.sign(LIC.canonical(payload))).decode("ascii")})
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "A" * 43)
    db.set_setting(LIC.SETTING_ACCOUNT_EMAIL, "lawyer@example.invalid")
    return db, sign


def _personal_payload(db, issued=None, paid=None, until=None):
    import hashlib
    issued = issued or _now()
    paid = paid or issued + timedelta(days=30)
    until = until or min(paid, issued + timedelta(hours=72))
    payload = _license(db, _utc(paid), lock_mode="hard")
    payload.update(account_kind="personal", session_tag=hashlib.sha256(LIC._secure_account_token(db).encode()).hexdigest(),
                   issued_at=_utc(issued), lease_until=_utc(until))
    return payload


def test_commercial_license_cannot_be_turned_off_locally(commercial):
    db, _ = commercial
    db.set_setting(LIC.SETTING_ENABLED, "0")
    db.set_setting(LIC.SETTING_LOCK_MODE, "soft")
    db.set_setting(LIC.SETTING_SERVER, "https://attacker.example")
    assert LIC.enabled(db) and LIC.hard_locked(db)
    assert not LIC.background_allowed(db) and not block_enabled(db, "civil")
    assert LIC.server_url(db) == "https://license.example.test"


def test_commercial_lease_age_and_paid_expiry_not_local_cache(commercial):
    db, sign = commercial
    now = _now()
    payload = _personal_payload(db, issued=now - timedelta(hours=73), paid=now + timedelta(days=30))
    assert LIC.apply_license(db, sign(payload))[0]
    db.conn.execute("UPDATE license_state SET last_ok=? WHERE id=1", (_utc(now),))
    db.conn.commit()
    assert LIC.block_details(db)["reason"] == "lease_expired" and LIC.hard_locked(db)
    payload = _personal_payload(db, issued=now, paid=now + timedelta(days=30))
    assert LIC.apply_license(db, sign(payload))[0] and not LIC.hard_locked(db)
    payload = _personal_payload(db, issued=now - timedelta(days=1), paid=now - timedelta(seconds=1))
    assert LIC.apply_license(db, sign(payload))[0] and LIC.hard_locked(db)
    assert LIC.block_details(db)["reason"] == "expired"


def test_commercial_rejects_unbound_or_wrong_format_license(commercial):
    db, sign = commercial
    payload = _personal_payload(db)
    payload["install_id"] = ""
    assert not LIC.apply_license(db, sign(payload))[0]
    payload["install_id"] = LIC.install_id(db)
    payload["format"] = "courtmon-role/1"
    assert not LIC.apply_license(db, sign(payload))[0]
    assert LIC.hard_locked(db)


def test_commercial_network_failure_keeps_lease_but_explicit_refusal_locks(commercial, monkeypatch):
    import requests
    db, sign = commercial
    db.set_setting(LIC.SETTING_ACCOUNT_STATUS, "active")
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    def offline(*a, **k):
        raise requests.ConnectionError("synthetic")
    monkeypatch.setattr(LIC, "_account_post", offline)
    assert not LIC.refresh(db)[0] and not LIC.hard_locked(db)
    monkeypatch.setattr(LIC, "_account_post", lambda *a, **k: (403, {"state": "replaced"}))
    assert not LIC.refresh(db)[0] and LIC.hard_locked(db)
    assert LIC.block_details(db)["reason"] == "replaced"


def test_commercial_request_has_fixed_destination_and_no_redirect(commercial, monkeypatch):
    import requests
    db, _ = commercial
    db.set_setting(LIC.SETTING_SERVER, "https://attacker.example")
    def fake(session, url, **kwargs):
        assert session.trust_env is False
        assert url == "https://license.example.test/api/account/desktop/lease"
        assert kwargs["allow_redirects"] is False
        return type("Response", (), {"status_code": 307})()
    monkeypatch.setattr(requests.Session, "post", fake)
    with pytest.raises(ValueError, match="Переадресация"):
        LIC._account_post(db, "/api/account/desktop/lease", {}, token="synthetic")


def test_commercial_relay_destination_pinned_and_master_key_not_in_qr(commercial):
    from courtmon import mobile, relay_client
    db, _ = commercial
    db.set_setting(LIC.SETTING_SERVER, "https://attacker.example")
    db.set_setting(LIC.SETTING_KEY, "A" * 25 + "b" * 25 + "7")
    with pytest.raises(relay_client.RelayError, match="отдельного токена"):
        relay_client._settings(db, transport=object())
    assert mobile.relay_bootstrap(db, wifi=True) == {}


def test_commercial_diagnostics_cannot_redirect_key_to_untrusted_host(commercial, monkeypatch):
    import requests
    db, _ = commercial
    db.set_setting(LIC.SETTING_SERVER, "https://attacker.example")
    db.set_setting(LIC.SETTING_KEY, "A" * 25 + "b" * 25 + "7")
    db.set_setting(DIAG.SETTING_SEND, "1")
    def fake(*a, **kwargs):
        pytest.fail("Legacy diagnostic token may not be sent")
    monkeypatch.setattr(requests, "post", fake)
    assert not DIAG.report(db, "test", "synthetic")[0]


def test_personal_desktop_login_pending_then_active_and_replaced(commercial, monkeypatch):
    db, sign = commercial
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "")
    token = "B" * 43
    calls = []
    def api(database, endpoint, body, token=None):
        calls.append(endpoint)
        if endpoint.endswith("/login"):
            assert body["email"] == "lawyer@example.invalid" and body["password"] == "synthetic password"
            return 200, {"token": "B" * 43, "state": "waiting_for_previous", "wait_until": "2099-01-01 11:00:00"}
        assert token == "B" * 43
        return 200, {"state": "active", "license": sign(_personal_payload(database))}
    monkeypatch.setattr(LIC, "_account_post", api)
    assert not LIC.desktop_login(db, "lawyer@example.invalid", "synthetic password")[0]
    assert LIC.block_details(db)["reason"] == "waiting_for_previous"
    stored = db.conn.execute("SELECT value FROM settings WHERE key=?", (LIC.SETTING_ACCOUNT_TOKEN,)).fetchone()[0]
    assert stored.startswith("dpapi:v1:") and token not in stored
    assert "synthetic password" not in repr(db.conn.execute("SELECT key,value FROM settings").fetchall())
    assert LIC.refresh(db)[0] and not LIC.hard_locked(db)
    assert calls == ["/api/account/desktop/login", "/api/account/desktop/lease"]
    monkeypatch.setattr(LIC, "_account_post", lambda *a, **k: (403, {"state": "replaced", "release_required": True}))
    assert not LIC.refresh(db)[0] and LIC.hard_locked(db)
    assert LIC.block_details(db)["reason"] == "replaced"
    assert LIC._secure_account_token(db) == token


def test_desktop_token_must_be_dpapi_and_bound_to_signed_permit(commercial):
    db, sign = commercial
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    assert not LIC.hard_locked(db)
    db.conn.execute("UPDATE settings SET value=? WHERE key=?", ("A"*43, LIC.SETTING_ACCOUNT_TOKEN))
    db.conn.commit()
    assert LIC.hard_locked(db)
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "C"*43)
    assert LIC.hard_locked(db)


def test_logout_revokes_without_release_claim_and_old_response_cannot_clear_new_session(commercial, monkeypatch):
    db, sign = commercial
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    old = LIC._secure_account_token(db)
    calls = []
    def revoke(database, endpoint, body, token=None):
        assert LIC.hard_locked(database)
        assert LIC._secure_account_token(database) == old
        calls.append((endpoint, token))
        return 200, {"ok": True}
    monkeypatch.setattr(LIC, "_account_post", revoke)
    assert LIC.desktop_logout(db)[0] and LIC.hard_locked(db)
    assert calls == [("/api/account/desktop/revoke", old)]
    assert not LIC._apply_desktop_state(db, {"state": "active", "license": sign(_personal_payload(db))}, old)[0]
    assert LIC.hard_locked(db)
    assert LIC.release_after_drain(db)
    assert not LIC._secure_account_token(db)
    assert calls[-1] == ("/api/account/desktop/release", old)
    db.set_setting(LIC.SETTING_ACCOUNT_STATUS, "connecting")
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "D"*43)
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    assert not LIC._apply_desktop_state(db, {"state": "replaced"}, old)[0]
    assert not LIC.hard_locked(db)


def test_release_waits_for_registered_operation(commercial, monkeypatch):
    db, sign = commercial
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    calls = []
    def post(database, endpoint, body, token=None):
        calls.append(endpoint)
        return 200, {"ok": True}
    monkeypatch.setattr(LIC, "_account_post", post)
    with LIC.paid_operation(db):
        LIC._clear_permit(db, "replaced")
        assert not LIC.release_after_drain(db)
        assert not calls
        with pytest.raises(LIC.LicenseDenied):
            with LIC.paid_operation(db):
                pytest.fail("revoked operation admitted")
    assert LIC.release_after_drain(db)
    assert calls == ["/api/account/desktop/release"]
    assert LIC.hard_locked(db)


def test_profile_owner_blocks_different_login_and_keeps_same_account(commercial, monkeypatch):
    db, sign = commercial
    # An authenticated pre-upgrade email remains the owner even before a v1 marker.
    db.set_setting("synthetic_local_case_reference", "private")
    db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "")
    calls = []

    def api(database, endpoint, body, token=None):
        calls.append(endpoint)
        assert endpoint.endswith("/login")
        assert body["email"] == "lawyer@example.invalid"
        return 200, {"token": "B" * 43, "state": "waiting_for_previous"}

    monkeypatch.setattr(LIC, "_account_post", api)
    assert not LIC.desktop_login(db, "other@example.invalid", "synthetic password")[0]
    assert not calls and LIC.hard_locked(db)
    assert not LIC.desktop_login(db, "LAWYER@EXAMPLE.INVALID", "synthetic password")[0]
    assert len(calls) == 1
    assert LIC._profile_matches(db, "lawyer@example.invalid")
    owner = db.get_setting(LIC.SETTING_PROFILE_OWNER, "")
    assert owner == LIC._profile_owner("lawyer@example.invalid")
    assert LIC.forget_desktop_session(db)
    assert db.get_setting(LIC.SETTING_PROFILE_OWNER, "") == owner
    assert db.get_setting("synthetic_local_case_reference", "") == "private"
    assert not LIC.desktop_login(db, "other@example.invalid", "synthetic password")[0]
    assert len(calls) == 1


def test_forget_and_relogin_wait_for_active_operations(commercial, monkeypatch):
    db, sign = commercial
    assert LIC.apply_license(db, sign(_personal_payload(db)))[0]
    calls = []
    monkeypatch.setattr(LIC, "_account_post", lambda *a, **k: calls.append(a) or (403, {}))
    old = LIC._secure_account_token(db)
    with LIC.paid_operation(db):
        LIC._clear_permit(db, "replaced")
        assert not LIC.forget_desktop_session(db)
        assert LIC._secure_account_token(db) == old
        # Simulate another state transition that removed the token but did
        # not prove the old operation had finished.
        db.set_setting(LIC.SETTING_ACCOUNT_TOKEN, "")
        assert not LIC.desktop_login(db, "lawyer@example.invalid", "synthetic password")[0]
        assert not calls
        assert LIC.hard_locked(db)
    assert not LIC.desktop_login(db, "lawyer@example.invalid", "synthetic password")[0]
    assert len(calls) == 1


def test_marked_profile_rejects_mismatched_email_and_lease(commercial):
    db, sign = commercial
    db.set_setting(LIC.SETTING_PROFILE_OWNER, LIC._profile_owner("lawyer@example.invalid"))
    payload = _personal_payload(db)
    assert LIC.apply_license(db, sign(payload))[0]
    assert not LIC.hard_locked(db)
    db.set_setting(LIC.SETTING_ACCOUNT_EMAIL, "other@example.invalid")
    assert LIC.hard_locked(db)
    assert not LIC.background_allowed(db)
    assert not LIC.ui_allowed(db)
    assert not LIC.block_allowed(db, "civil")
