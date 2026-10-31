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


def _license(db, paid_until, status="active", tariff=None, install_id=None):
    return {
        "format": "courtmon-license/1",
        "firm": "ООО Ромашка",
        "install_id": install_id if install_id is not None else LIC.install_id(db),
        "tariff": tariff or {"blocks": [], "seats": 1},
        "paid_until": paid_until,
        "status": status,
        "issued_at": _utc(_now()),
        "nonce": "0011223344556677",
    }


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
