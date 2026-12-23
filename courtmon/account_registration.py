"""Native personal-account email challenge client (no local account state).

The server sends a one-time URL-safe token in an email link; this is not a
numeric OTP. Accept only the token or an exact link to the pinned HTTPS
origin and expected action. Do not navigate links or persist credentials.
"""
import re
from urllib.parse import urlsplit

from . import license as LIC

_ACTIONS = {
    "register": ("/api/account/register", "/api/account/verify", "/account/verify"),
    "reset": ("/api/account/reset", "/api/account/reset/complete", "/account/reset"),
}
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _origin(value):
    """Pinned build-time origin, no userinfo, path, query, redirect or custom port."""
    try:
        if (not isinstance(value, str) or not value or len(value) > 1024 or "?" in value or "#" in value
                or any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value):
            return None
        u = urlsplit(value)
        from .build_config import LOCAL_PILOT_BUILD, LOCAL_PILOT_SERVER
        if LOCAL_PILOT_BUILD and value == LOCAL_PILOT_SERVER:
            return ("127.0.0.1", 18443)
        if (u.scheme != "https" or not u.hostname or u.username is not None
                or u.password is not None or u.port not in (None, 443)
                or u.path not in ("", "/") or u.query or u.fragment):
            return None
        # The licensed build supplies the actual DNS host; compare the exact
        # normalized HTTPS origin, never an arbitrary URL or prefix.
        return (u.hostname.lower(), 443)
    except (ValueError, UnicodeError):
        return None


def _trusted_origin():
    if not LIC.COMMERCIAL_BUILD:
        return None
    try:
        return _origin(LIC.server_url(None))
    except (TypeError, AttributeError, ValueError):
        return None


def parse_confirmation(value, purpose):
    """Raw token or exact trusted email link; never returns an external URL."""
    if not isinstance(purpose, str) or purpose not in _ACTIONS or not isinstance(value, str) or len(value) > 2048:
        return ""
    origin = _trusted_origin()
    if origin is None:
        return ""
    value = value.strip()
    if _TOKEN.fullmatch(value):
        return value
    if "?" in value or any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value:
        return ""
    try:
        link = urlsplit(value)
        base = _origin(link.scheme + "://" + link.netloc)
        if (base != origin or link.path != _ACTIONS[purpose][2] or link.query
                or not link.fragment.startswith("token=")):
            return ""
        token = link.fragment[6:]
        return token if _TOKEN.fullmatch(token) else ""
    except (ValueError, UnicodeError):
        return ""


def password_valid(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or "\x00" in password:
        return False
    try:
        return len(password.encode("utf-8")) <= 256
    except UnicodeError:
        return False


def request_challenge(email, purpose):
    """Send only the email to the existing generic challenge endpoint."""
    if not isinstance(purpose, str) or purpose not in _ACTIONS or _trusted_origin() is None:
        return False, "Сервер личного аккаунта недоступен."
    email = LIC._profile_email(email)
    if not email:
        return False, "Введите корректную электронную почту."
    from .build_config import LOCAL_PILOT_BUILD
    if LOCAL_PILOT_BUILD and not email.endswith(".invalid"):
        return False, "Локальный тест: используйте вымышленную почту с окончанием .invalid."
    try:
        code, data = LIC._account_post(None, _ACTIONS[purpose][0], {"email": email})
    except Exception:
        return False, "Не удалось связаться с сервером. Повторите позже."
    if code == 202 and isinstance(data, dict) and data.get("ok") is True:
        # Same response for existing/unknown addresses and server-side
        # throttling; don't promise sending, disclose account existence or
        # interpret response strings returned from the server.
        if LOCAL_PILOT_BUILD:
            return True, "Локальный тест: код находится в тестовом почтовом ящике, реальное письмо не отправлено."
        return True, ("Если действие доступно, письмо будет отправлено. Проверьте почту и папку «Спам». "
                      "Используйте последнее письмо; повтор доступен через минуту.")
    if code == 429:
        return False, "Слишком много попыток. Повторите позже."
    if code == 400:
        return False, "Проверьте электронную почту."
    if code == 503:
        return False, "Подтверждение почты временно недоступно."
    return False, "Не удалось запросить подтверждение. Повторите позже."


def complete_challenge(value, password, purpose):
    """Consume challenge token + password. No automatic sign-in or DB mutation."""
    if not isinstance(purpose, str) or purpose not in _ACTIONS or _trusted_origin() is None:
        return False, "Сервер личного аккаунта недоступен."
    token = parse_confirmation(value, purpose)
    if not token:
        return False, "Вставьте код или ссылку из последнего письма CourtMonitor."
    if not password_valid(password):
        return False, "Пароль должен содержать 12–128 символов (не более 256 байт)."
    try:
        code, data = LIC._account_post(None, _ACTIONS[purpose][1],
                                      {"token": token, "password": password})
    except Exception:
        return False, "Не удалось связаться с сервером. Повторите позже."
    if code == 200 and isinstance(data, dict) and data.get("ok") is True:
        if purpose == "register":
            return True, "Почта подтверждена. Войдите с почтой из письма и выбранным паролем."
        return True, "Пароль обновлён. Войдите с почтой из письма и новым паролем."
    if code in (400, 429):
        return False, ("Код недействителен, истёк или превышен лимит попыток. "
                       "Проверьте последнее письмо либо повторите запрос позже.")
    if code == 503:
        return False, "Подтверждение временно недоступно."
    return False, "Не удалось подтвердить действие. Повторите позже."
