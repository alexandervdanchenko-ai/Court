"""Защита паролей и токенов в базе программы (Windows DPAPI).

Пароль Госуслуг, секрет аутентификатора, токены GitHub, ключи ИИ-сервисов, пароль календаря и ключ
синхронизации хранятся в таблице settings зашифрованными средствами Windows (CryptProtectData) — ключ
привязан к учётной записи Windows на этом компьютере. Поэтому:
* файл базы и её резервные копии (в том числе в папке OneDrive) не содержат этих сведений в открытом виде;
* другой пользователь компьютера или человек, получивший копию файла базы, расшифровать их не может;
* при восстановлении копии на другом компьютере пароли и токены нужно ввести заново (прочие данные сохраняются).

Вне Windows (проверки, запуск из исходного кода) значения хранятся как прежде — без преобразования.
Значения, записанные прежними версиями открытым текстом, шифруются при первом запуске новой версии (migrate).
"""
import base64
import logging
import sys

PREFIX = "dpapi:v1:"
ENTROPY = b"CourtMonitor-settings-v1"

# Пароли и токены. Токен бота и прокси Telegram — общие настройки (sync.SHARED_SETTINGS): в журнал синхронизации
# они передаются расшифрованными (журнал зашифрован общим ключом), а на каждом компьютере хранятся под его DPAPI.
SECRET_KEYS = {"esia_password", "esia_totp", "caldav_password", "gh_token", "mobile_token", "cal_feed_token",
               "sync_key", "tg_token", "tg_proxy", "ai_proxy", "web_password", "web_secret", "cf_token",
               "cons_password", "license_key", "web_pages_token", "account_session_token", "personal_relay_bundle"}
SECRET_PREFIXES = ("ai_key_",)


def is_secret(key: str) -> bool:
    return key in SECRET_KEYS or any(key.startswith(p) for p in SECRET_PREFIXES)


def available() -> bool:
    return sys.platform == "win32"


_API = None


def _api():
    """Функции Windows с явными типами параметров (на 64-битной Windows указатели не усекаются)."""
    global _API
    if _API is None:
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        sig = [ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.c_void_p,
               wintypes.DWORD, ctypes.POINTER(BLOB)]
        for name in ("CryptProtectData", "CryptUnprotectData"):
            f = getattr(crypt32, name)
            f.argtypes, f.restype = sig, wintypes.BOOL
        kernel32.LocalFree.argtypes, kernel32.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
        _API = (ctypes, BLOB, crypt32, kernel32)
    return _API


def _call(fn_name, data: bytes) -> bytes:
    ctypes, BLOB, crypt32, kernel32 = _api()

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    src, _k1 = blob(data)
    ent, _k2 = blob(ENTROPY)
    out = BLOB()
    CRYPTPROTECT_UI_FORBIDDEN = 0x01
    # CryptProtectData(pDataIn, szDataDescr, pOptionalEntropy, pvReserved, pPromptStruct, dwFlags, pDataOut);
    # у CryptUnprotectData второй параметр — выходное описание (не нужно), порядок остальных тот же.
    if not getattr(crypt32, fn_name)(ctypes.byref(src), None, ctypes.byref(ent), None, None,
                                     CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(f"{fn_name}: ошибка Windows {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


class SecretProtectionError(OSError):
    """Защищённое значение не записано; исходный секрет не включается в ошибку."""


def protect(value):
    """Зашифровать значение для записи в базу (вне Windows — без изменений).

    На Windows ошибка DPAPI не допускает запись нового секретного значения открытым текстом.
    Вызывающий код получает безопасную ошибку до SQL-записи и прежнее значение сохраняется.
    """
    if value in (None, "") or not available():
        return value
    if not isinstance(value, str):
        raise SecretProtectionError("Секрет не сохранён: требуется текстовое значение.")
    if value.startswith(PREFIX):
        return value
    try:
        encrypted = _call("CryptProtectData", value.encode("utf-8"))
        if not encrypted:
            raise OSError("DPAPI не вернул данные")
        return PREFIX + base64.b64encode(encrypted).decode("ascii")
    except (OSError, ValueError):
        raise SecretProtectionError(
            "Секрет не сохранён: Windows DPAPI недоступен. Проверьте профиль пользователя Windows и повторите попытку."
        ) from None


def unprotect(value):
    """Расшифровать значение из базы. Если расшифровать нельзя (копия базы с другого компьютера или другой
    учётной записи Windows) — пустая строка: пароль или токен нужно ввести заново."""
    if value in (None, ""):
        return value
    if not isinstance(value, str) or not value.startswith(PREFIX):
        # On Windows a raw legacy row is not a usable credential. Startup
        # migration may encrypt it; failure preserves the row but readers
        # report unavailable instead of using plaintext. Non-Windows source
        # tests retain their existing behavior; native secure storage is a
        # release prerequisite for other OSes.
        return "" if available() else value
    if not available():
        return ""
    try:
        return _call("CryptUnprotectData", base64.b64decode(value[len(PREFIX):])).decode("utf-8")
    except (OSError, ValueError):
        return ""


def migrate(conn):
    """Зашифровать секреты, сохранённые прежними версиями открытым текстом. Возвращает число записей."""
    if not available():
        return 0
    n = 0
    failed = 0
    for key, value in conn.execute("SELECT key, value FROM settings").fetchall():
        if is_secret(key) and isinstance(value, str) and value and not value.startswith(PREFIX):
            try:
                encrypted = protect(value)
            except SecretProtectionError:
                # Старое значение не уничтожается и не считается успешно мигрированным.
                # При следующем открытии базы миграция будет повторена.
                failed += 1
                continue
            conn.execute("UPDATE settings SET value = ? WHERE key = ?", (encrypted, key))
            n += 1
    if n:
        conn.commit()
    if failed:
        logging.getLogger(__name__).warning("DPAPI: не мигрировано старых секретов: %d; повтор при следующем запуске", failed)
    return n
