"""Доверенные параметры клиента, задаваемые при сборке.

Проверенные в git значения предназначены только для разработки и тестов. Перед коммерческой сборкой
``tools/packaging/generate_build_config.py`` создаёт игнорируемый ``courtmon/_build.py`` с открытым ключом
сервера и его адресом. Обычные переменные окружения на компьютере пользователя здесь намеренно не читаются.
"""

# Ключ соответствует server/keys/dev_ed25519_private.pem и не предназначен для коммерческой поставки.
DEV_SERVER_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=
-----END PUBLIC KEY-----
"""
DEV_DEFAULT_SERVER = ""


# Отсутствие generated override допустимо только для прежней personal/dev сборки.
# Статический импорт важен для анализа зависимостей PyInstaller.
try:
    from . import _build as _generated
except ImportError as ex:
    if ex.name not in (__package__, f"{__package__}._build"):
        raise
    _generated = None


def _generated_or(name, default):
    return getattr(_generated, name, default)


COMMERCIAL_BUILD = _generated_or("COMMERCIAL_BUILD", False)
if type(COMMERCIAL_BUILD) is not bool:
    raise RuntimeError("Некорректный признак коммерческой сборки.")
SERVER_PUBLIC_KEY_PEM = _generated_or("SERVER_PUBLIC_KEY_PEM", DEV_SERVER_PUBLIC_KEY_PEM)
DEFAULT_SERVER = _generated_or("DEFAULT_SERVER", DEV_DEFAULT_SERVER)

if COMMERCIAL_BUILD:
    from urllib.parse import urlsplit
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        key = serialization.load_pem_public_key(SERVER_PUBLIC_KEY_PEM)
        canonical = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        parts = urlsplit(DEFAULT_SERVER)
        _ = parts.port
        if (not isinstance(key, Ed25519PublicKey) or canonical == DEV_SERVER_PUBLIC_KEY_PEM
                or parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment
                or any(ch.isspace() for ch in DEFAULT_SERVER)):
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise RuntimeError("Коммерческая сборка требует рабочий открытый ключ и фиксированный HTTPS-сервер.") from None
