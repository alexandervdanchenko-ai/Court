"""Ключи подписи лицензий (Ed25519) и подпись.

Закрытый ключ сервера подписывает лицензии; программа-клиент проверяет подпись встроенным открытым ключом.
Режим production требует явно заданный LICENSE_PRIVATE_KEY, отдельный от открытого ключа разработки.
Development допускает тестовый ключ только если рабочий путь не был задан.
ВАЖНО (безопасность): рабочий закрытый ключ создаётся на сервере и НИКОГДА не попадает в репозиторий. См. README.
"""
import base64
import json
import os
from pathlib import Path

KEYS_DIR = Path(__file__).resolve().parent.parent / "keys"


DEV_PUBLIC_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=
-----END PUBLIC KEY-----
"""


def production_mode():
    mode = os.environ.get("COURTMON_LICENSE_MODE", "development").strip().lower()
    if mode not in ("development", "production"):
        raise RuntimeError("Некорректный COURTMON_LICENSE_MODE.")
    return mode == "production"


def _private_key_pem() -> bytes:
    production = production_mode()
    env = os.environ.get("LICENSE_PRIVATE_KEY")
    if production and not env:
        raise RuntimeError("В production требуется явный LICENSE_PRIVATE_KEY.")
    if env:
        path = Path(env)
    else:
        prod = KEYS_DIR / "ed25519_private.pem"
        path = prod if prod.exists() else KEYS_DIR / "dev_ed25519_private.pem"
    try:
        # Не откатываемся на dev-ключ при ошибке пути или чтения.
        if production and os.name == "posix" and path.stat().st_mode & 0o077:
            raise RuntimeError("Закрытый ключ production должен быть доступен только владельцу.")
        return path.read_bytes()
    except OSError:
        raise RuntimeError("Не удалось прочитать настроенный закрытый ключ лицензий.") from None


def load_private():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    try:
        key = serialization.load_pem_private_key(_private_key_pem(), password=None)
    except (TypeError, ValueError):
        raise RuntimeError("Настроенный закрытый ключ не является читаемым PEM Ed25519.") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise RuntimeError("Для лицензий необходим закрытый ключ Ed25519.")
    if production_mode():
        pub = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
        if pub == DEV_PUBLIC_PEM:
            raise RuntimeError("Известный ключ разработки запрещён в production.")
    return key


def validate_startup():
    """Проверить ключ до открытия БД/приёма HTTP, а не при первом запросе."""
    load_private()


def public_pem() -> bytes:
    """Открытый ключ (PEM) для генерации build-time конфигурации клиента (tools/packaging/)."""
    from cryptography.hazmat.primitives import serialization
    return load_private().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def canonical(payload: dict) -> bytes:
    """Канонический вид полезной части лицензии (должен совпадать с courtmon/license.canonical)."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_document(payload: dict) -> str:
    """Подписать документ сервера (лицензию или роль). Возвращает JSON {"payload":..., "sig": base64}."""
    sig = load_private().sign(canonical(payload))
    return json.dumps({"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}, ensure_ascii=False)


def sign_license(payload: dict) -> str:
    """Прежнее имя подписи лицензии сохранено для совместимости."""
    return sign_document(payload)
