"""Native personal-account email challenge client (no local account state).

The server sends a one-time URL-safe token in an email link; this is not a
numeric OTP. Accept only the token or an exact link to the pinned HTTPS
origin and expected action. Do not navigate links or persist credentials.
"""
import re
import hashlib
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import license as LIC

_ACTIONS = {
    "register": ("/api/account/register", "/api/account/verify", "/account/verify"),
    "owner_register": ("/api/account/register", "/api/account/verify", "/account/verify"),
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


_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_MAX_POLICY_BYTES = 256 * 1024
_CONTRACT = "courtmon-registration/2"
_DOCUMENTS = ("terms", "privacy_notice")


@dataclass(frozen=True)
class PolicyDocument:
    version: str
    sha256: str
    text: str


@dataclass(frozen=True)
class RegistrationPolicy:
    terms: PolicyDocument
    privacy_notice: PolicyDocument


def parse_registration_policy(response):
    """Validate both exact server-reviewed UTF-8 documents; never infer acceptance."""
    if type(response) is not dict or set(response) != {"registration_policy"}:
        return None
    data = response["registration_policy"]
    if (type(data) is not dict or set(data) != {"contract", *_DOCUMENTS}
            or type(data["contract"]) is not str or data["contract"] != _CONTRACT):
        return None
    found = []
    for key in _DOCUMENTS:
        item = data[key]
        if type(item) is not dict or set(item) != {"version", "sha256", "text"}:
            return None
        version, digest, text = item["version"], item["sha256"], item["text"]
        if (type(version) is not str or not _VERSION.fullmatch(version)
                or type(digest) is not str or not _DIGEST.fullmatch(digest)
                or type(text) is not str or not text or len(text) > _MAX_POLICY_BYTES):
            return None
        try:
            raw = text.encode("utf-8")
        except UnicodeError:
            return None
        # Reject unrenderable controls rather than displaying altered text.
        if (len(raw) > _MAX_POLICY_BYTES or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text)
                or hashlib.sha256(raw).hexdigest() != digest):
            return None
        found.append(PolicyDocument(version, digest, text))
    if found[0].sha256 == found[1].sha256:
        return None
    return RegistrationPolicy(*found)


def fetch_registration_policy():
    if _trusted_origin() is None:
        return None
    try:
        code, data = LIC._account_post(None, _ACTIONS["register"][0], {"policy_preview": True})
        return parse_registration_policy(data) if code == 200 else None
    except Exception:
        return None


def acceptance_payload(policy, terms_accepted, privacy_acknowledged):
    if type(policy) is not RegistrationPolicy or terms_accepted is not True or privacy_acknowledged is not True:
        return None
    if any(type(getattr(policy,k)) is not PolicyDocument for k in _DOCUMENTS):
        return None
    external={"contract":_CONTRACT, **{k: vars(getattr(policy,k)) for k in _DOCUMENTS}}
    if parse_registration_policy({"registration_policy":external}) != policy:
        return None
    return {"contract":_CONTRACT,
            "terms":{"accepted":True,"version":policy.terms.version,"sha256":policy.terms.sha256},
            "privacy_notice":{"acknowledged":True,"version":policy.privacy_notice.version,"sha256":policy.privacy_notice.sha256}}


def _registration_body(purpose, body, policy, terms_accepted, privacy_acknowledged):
    if purpose == "register":
        accepted = acceptance_payload(policy, terms_accepted, privacy_acknowledged)
        if accepted is None:
            return None
        return {**body, "acceptance": accepted}
    # Explicit invitation path and reset send only their existing fields.
    if policy is not None or terms_accepted is not False or privacy_acknowledged is not False:
        return None
    return body


_POLICY_REQUIRED = ("Ознакомьтесь с условиями бесплатной регистрации и политикой обработки персональных данных. Примите условия и отдельно подтвердите ознакомление с политикой. "
                    "Если документы недоступны, обычная регистрация закрыта.")


def request_challenge(email, purpose, *, policy=None, terms_accepted=False, privacy_acknowledged=False):
    """Ordinary signup includes explicit current acceptance; invitation/reset do not."""
    if not isinstance(purpose, str) or purpose not in _ACTIONS or _trusted_origin() is None:
        return False, "Сервер личного аккаунта недоступен."
    email = LIC._profile_email(email)
    if not email:
        return False, "Введите корректную электронную почту."
    body = _registration_body(purpose, {"email": email}, policy, terms_accepted, privacy_acknowledged)
    if body is None:
        return False, _POLICY_REQUIRED
    try:
        code, data = LIC._account_post(None, _ACTIONS[purpose][0], body)
    except Exception:
        return False, "Не удалось связаться с сервером. Повторите позже."
    if code == 202 and isinstance(data, dict) and data.get("ok") is True:
        # Same response for existing/unknown addresses and server-side
        # throttling; don't promise sending, disclose account existence or
        # interpret response strings returned from the server.
        return True, ("Если действие доступно, письмо будет отправлено. Проверьте почту и папку «Спам». "
                      "Используйте последнее письмо; повтор доступен через минуту.")
    if code == 429:
        return False, "Слишком много попыток. Повторите позже."
    if code == 400:
        return False, _POLICY_REQUIRED if purpose == "register" else "Проверьте электронную почту."
    if code == 503:
        return False, "Подтверждение почты временно недоступно."
    return False, "Не удалось запросить подтверждение. Повторите позже."


def complete_challenge(value, password, purpose, *, policy=None, terms_accepted=False, privacy_acknowledged=False):
    """Consume challenge token + password. No automatic sign-in or DB mutation."""
    if not isinstance(purpose, str) or purpose not in _ACTIONS or _trusted_origin() is None:
        return False, "Сервер личного аккаунта недоступен."
    token = parse_confirmation(value, purpose)
    if not token:
        return False, "Вставьте код или ссылку из последнего письма CourtMonitor."
    if not password_valid(password):
        return False, "Пароль должен содержать 12–128 символов (не более 256 байт)."
    body = _registration_body(purpose, {"token": token, "password": password},
                              policy, terms_accepted, privacy_acknowledged)
    if body is None:
        return False, _POLICY_REQUIRED
    # Re-acquire authoritative current docs immediately before submitting
    # a token. If unavailable/changed, do not send the verification request.
    if purpose == "register" and fetch_registration_policy() != policy:
        return False, _POLICY_REQUIRED
    try:
        code, data = LIC._account_post(None, _ACTIONS[purpose][1], body)
    except Exception:
        return False, "Не удалось связаться с сервером. Повторите позже."
    if code == 200 and isinstance(data, dict) and data.get("ok") is True:
        if purpose in ("register", "owner_register"):
            return True, "Почта подтверждена. Войдите с почтой из письма и выбранным паролем."
        return True, "Пароль обновлён. Войдите с почтой из письма и новым паролем."
    if code in (400, 429):
        return False, ("Код недействителен, истёк или превышен лимит попыток. "
                       "Проверьте последнее письмо либо повторите запрос позже.")
    if code == 503:
        return False, "Подтверждение временно недоступно."
    return False, "Не удалось подтвердить действие. Повторите позже."
