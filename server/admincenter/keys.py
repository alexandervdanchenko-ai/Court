"""Ключи подписи лицензий (Ed25519) и подпись.

Закрытый ключ сервера подписывает лицензии; программа-клиент проверяет подпись встроенным открытым ключом.
Порядок поиска закрытого ключа:
  1) переменная окружения LICENSE_PRIVATE_KEY - путь к PEM закрытого ключа (рабочий режим на сервере);
  2) файл server/keys/ed25519_private.pem, если он есть (рабочий режим);
  3) файл server/keys/dev_ed25519_private.pem - ключ ДЛЯ РАЗРАБОТКИ И ТЕСТОВ (в поставке; на бой заменить).

ВАЖНО (безопасность): рабочий закрытый ключ создаётся на сервере и НИКОГДА не попадает в репозиторий. См. README.
"""
import base64
import json
import os
from pathlib import Path

KEYS_DIR = Path(__file__).resolve().parent.parent / "keys"


def _private_key_pem() -> bytes:
    env = os.environ.get("LICENSE_PRIVATE_KEY")
    if env and Path(env).exists():
        return Path(env).read_bytes()
    prod = KEYS_DIR / "ed25519_private.pem"
    if prod.exists():
        return prod.read_bytes()
    return (KEYS_DIR / "dev_ed25519_private.pem").read_bytes()


def load_private():
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_private_key(_private_key_pem(), password=None)


def public_pem() -> bytes:
    """Открытый ключ (PEM) - его вставляют в клиент (courtmon/license.py, SERVER_PUBLIC_KEY_PEM)."""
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
