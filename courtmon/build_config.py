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
UPDATE_PUBLIC_KEY_PEM = _generated_or("UPDATE_PUBLIC_KEY_PEM", b"")
UPDATE_MANIFEST_URL = _generated_or("UPDATE_MANIFEST_URL", "")
LOCAL_PILOT_SERVER = "https://127.0.0.1:18443"
LOCAL_PILOT_MANIFEST = LOCAL_PILOT_SERVER + "/pilot-static-disabled.json"
LOCAL_PILOT_BUILD = _generated_or("LOCAL_PILOT_BUILD", False)
LOCAL_PILOT_CA_PEM = _generated_or("LOCAL_PILOT_CA_PEM", b"")


def validate_local_pilot(enabled, ca_pem, commercial, server, update_key, update_url, mobile):
    """Compile-time only, distinct local test trust, never runtime environment."""
    if type(enabled) is not bool or not isinstance(ca_pem, bytes):
        raise ValueError("Invalid local pilot configuration.")
    if not enabled:
        if ca_pem or (commercial and isinstance(server, str) and server.rstrip("/") == LOCAL_PILOT_SERVER) or update_url == LOCAL_PILOT_MANIFEST:
            raise ValueError("Pilot CA/origin forbidden outside the local pilot.")
        return
    if (not commercial or server != LOCAL_PILOT_SERVER or not update_key
            or update_url != LOCAL_PILOT_MANIFEST or mobile):
        raise ValueError("Local pilot requires fixed loopback TLS, separate package signature, no mobile.")
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_pem_x509_certificate(ca_pem)
    if (cert.public_bytes(serialization.Encoding.PEM) != ca_pem
            or not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca):
        raise ValueError("Local pilot requires one canonical public CA certificate.")


PERSONAL_MOBILE_EXPERIMENT = _generated_or("PERSONAL_MOBILE_EXPERIMENT", False)
if type(PERSONAL_MOBILE_EXPERIMENT) is not bool or (PERSONAL_MOBILE_EXPERIMENT and not COMMERCIAL_BUILD):
    raise RuntimeError("Некорректный признак тестового личного мобильного клиента.")


try:
    validate_local_pilot(LOCAL_PILOT_BUILD, LOCAL_PILOT_CA_PEM, COMMERCIAL_BUILD, DEFAULT_SERVER,
                         UPDATE_PUBLIC_KEY_PEM, UPDATE_MANIFEST_URL, PERSONAL_MOBILE_EXPERIMENT)
except Exception as exc:
    raise RuntimeError("Некорректная конфигурация локального теста CourtMonitor.") from exc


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


    if UPDATE_PUBLIC_KEY_PEM or UPDATE_MANIFEST_URL:
        try:
            update_key = serialization.load_pem_public_key(UPDATE_PUBLIC_KEY_PEM)
            update_canonical = update_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            update_url = urlsplit(UPDATE_MANIFEST_URL)
            _ = update_url.port
            if (not isinstance(update_key, Ed25519PublicKey) or update_canonical in (canonical, DEV_SERVER_PUBLIC_KEY_PEM)
                    or update_url.scheme != "https" or not update_url.hostname or not update_url.path
                    or update_url.path == "/" or update_url.username is not None or update_url.password is not None
                    or update_url.query or update_url.fragment
                    or any(ch.isspace() or ch == "\\" or ord(ch) < 32 for ch in UPDATE_MANIFEST_URL)):
                raise ValueError
        except (TypeError, ValueError, AttributeError):
            raise RuntimeError("Коммерческий канал обновлений требует отдельный Ed25519 ключ и HTTPS-манифест.") from None
