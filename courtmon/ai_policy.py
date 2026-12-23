"""One explicitly approved commercial AI request/turn. No persistent cloud consent."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import threading
from urllib.parse import urlsplit, urlunsplit

from . import license as LIC
from . import pilot_integrations as PI

_LOCAL = {"localhost", "127.0.0.1", "::1"}
_current = threading.local()
METADATA = frozenset({"list_cases", "upcoming"})


def commercial():
    return LIC.COMMERCIAL_BUILD


class Denied(RuntimeError):
    pass


def destination(cfg):
    """Return canonical destination, not a substring test or arbitrary redirect."""
    if cfg.get("web") or cfg.get("provider") == "deepseek_web":
        raise Denied("Браузерный ИИ пока недоступен в коммерческой версии.")
    try:
        raw = cfg["base"]
        if not isinstance(raw, str) or not re.fullmatch(r"[!-~]+", raw) or any(c in raw for c in "\\%?#@"):
            raise ValueError()
        p = urlsplit(raw)
        host = p.hostname
        if not host or p.username or p.password or p.query or p.fragment:
            raise ValueError()
        port = p.port
        local = host in _LOCAL
        if not local and p.scheme != "https":
            raise ValueError()
        if local and p.scheme not in ("http", "https"):
            raise ValueError()
        if any(part in (".", "..") for part in p.path.split("/")) or "//" in p.path:
            raise ValueError()
        if not cfg.get("model"):
            raise ValueError()
        proxy = cfg.get("proxy") or ""
        if proxy:
            if local or not re.fullmatch(r"https?://[A-Za-z0-9.-]+:[0-9]{1,5}", proxy):
                raise ValueError()
            q = urlsplit(proxy)
            if not q.port or not 1 <= q.port <= 65535:
                raise ValueError()
        # localhost is pinned to literal loopback, not DNS/hosts.
        if host == "localhost":
            host = "127.0.0.1"
        netloc = ("[" + host + "]" if ":" in host else host) + (":" + str(port) if port else "")
        return urlunsplit((p.scheme, netloc, p.path.rstrip("/"), "", "")), local
    except (ValueError, KeyError, TypeError):
        raise Denied("Укажите безопасный HTTPS-адрес модели или точный локальный адрес; прокси без пароля.") from None


def _fingerprint(cfg):
    return hashlib.sha256(json.dumps({k: cfg.get(k) for k in ("provider","base","model","proxy","web","key")},
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _tag(db):
    token = LIC._secure_account_token(db)
    if not token:
        raise Denied("Войдите в личный кабинет.")
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Grant:
    session: str
    config: str
    scope: str


def approve(db, cfg, scope):
    PI.require_real(Denied)
    if scope not in ("text","metadata","case","test"):
        raise Denied("Некорректное разрешение ИИ.")
    destination(cfg)
    if not LIC.background_allowed(db):
        raise Denied("Доступ заблокирован.")
    return Grant(_tag(db), _fingerprint(cfg), scope)


def verify(db, cfg, grant):
    PI.require_real(Denied)
    from . import ai
    if not isinstance(grant, Grant) or not LIC.background_allowed(db):
        raise Denied("Доступ к ИИ не разрешён.")
    if not hmac.compare_digest(_tag(db), grant.session):
        raise Denied("Сеанс изменился.")
    if not (hmac.compare_digest(_fingerprint(cfg), grant.config) and
            hmac.compare_digest(_fingerprint(ai.settings(db)), grant.config)):
        raise Denied("Настройки модели изменились. Подтвердите новый запрос.")
    destination(cfg)
    return grant


@contextmanager
def operation(db, cfg, grant):
    PI.require_real(Denied)
    if not commercial():
        yield
        return
    if getattr(_current, "value", None) is not None:
        raise Denied("Повторная операция ИИ.")
    verify(db, cfg, grant)
    with LIC.paid_operation(db):
        _current.value = (db, grant)
        try:
            verify(db, cfg, grant)
            yield
        finally:
            _current.value = None


def require(cfg, scopes=None):
    PI.require_real(Denied)
    if not commercial():
        return None
    state = getattr(_current, "value", None)
    if state is None:
        raise Denied("Подтвердите передачу данных модели.")
    db, grant = state
    verify(db, cfg, grant)
    if scopes is not None and grant.scope not in scopes:
        raise Denied("Запрос не соответствует разрешению.")
    return grant


def consent_text(cfg, details):
    PI.require_real(Denied)
    base, local = destination(cfg)
    return ("Получатель: " + base + "\nМодель: " + str(cfg["model"]) +
            ("\nЛокальный endpoint (проверьте настройки самого сервера)." if local
             else "\nВнешний сервис: данные покинут компьютер.") +
            ("\nПрокси: " + cfg["proxy"] if cfg.get("proxy") else "") +
            "\n\n" + details)
