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
LOCAL_PREVIEW_BUILD = _generated_or("LOCAL_PREVIEW_BUILD", False)
LOCAL_PREVIEW_CA_PEM = _generated_or("LOCAL_PREVIEW_CA_PEM", b"")
PERSONAL_MOBILE_EXPERIMENT = _generated_or("PERSONAL_MOBILE_EXPERIMENT", False)
if type(PERSONAL_MOBILE_EXPERIMENT) is not bool or (PERSONAL_MOBILE_EXPERIMENT and not COMMERCIAL_BUILD):
    raise RuntimeError("Некорректный признак тестового личного мобильного клиента.")

# No environment switch and no network endpoint selection in local settings.
PREVIEW_SERVER = "https://127.0.0.1:19443"


def validate_local_preview(preview, ca_pem, commercial, server, update_key=b"", update_url="", mobile=False):
    """Test trust is compile-time, only one literal loopback origin, never an update build."""
    from urllib.parse import urlsplit
    import ipaddress
    if type(preview) is not bool or not isinstance(ca_pem, bytes):
        raise ValueError("Invalid local preview configuration.")
    host = urlsplit(server).hostname
    try:
        loopback = bool(host and ipaddress.ip_address(host).is_loopback)
    except ValueError:
        loopback = host == "localhost"
    if not preview:
        if ca_pem or (commercial and loopback):
            raise ValueError("Local preview trust is prohibited in ordinary commercial builds.")
        return
    if (not commercial or server != PREVIEW_SERVER or update_key or update_url or mobile
            or not ca_pem or len(ca_pem) > 16_384):
        raise ValueError("Local preview requires isolated loopback trust and no update/mobile channel.")
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from datetime import datetime, timezone
    cert = x509.load_pem_x509_certificate(ca_pem)
    now = datetime.now(timezone.utc)
    if (cert.public_bytes(serialization.Encoding.PEM) != ca_pem or cert.subject != cert.issuer
            or not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
            or not cert.not_valid_before_utc <= now < cert.not_valid_after_utc):
        raise ValueError("Invalid local preview CA.")
    if (cert.not_valid_after_utc - cert.not_valid_before_utc).total_seconds() > 2 * 86400:
        raise ValueError("Local preview CA lifetime exceeds 48 hours.")


try:
    validate_local_preview(LOCAL_PREVIEW_BUILD, LOCAL_PREVIEW_CA_PEM, COMMERCIAL_BUILD,
                           DEFAULT_SERVER, UPDATE_PUBLIC_KEY_PEM, UPDATE_MANIFEST_URL,
                           PERSONAL_MOBILE_EXPERIMENT)
except Exception:
    raise RuntimeError("Некорректная конфигурация локального теста.") from None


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
