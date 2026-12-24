"""One explicitly approved personal external AI request/turn."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import threading
from urllib.parse import urlsplit, urlunsplit


_LOCAL = {"localhost", "127.0.0.1", "::1"}
_current = threading.local()
METADATA = frozenset({"list_cases", "upcoming"})


class Denied(RuntimeError):
    pass


def destination(cfg):
    """Return canonical destination, not a substring test or arbitrary redirect."""
    if cfg.get("web") or cfg.get("provider") == "deepseek_web":
        if cfg.get("provider") != "deepseek_web" or not cfg.get("web"):
            raise Denied("Invalid web provider.")
        return "https://chat.deepseek.com", False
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
    return hashlib.sha256(json.dumps({k: cfg.get(k) for k in ("provider","base","model","proxy","web","key","port","context")},
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Grant:
    config: str
    scope: str


def approve(db, cfg, scope):
    if scope not in ("text", "case", "test"):
        raise Denied("Invalid AI consent scope.")
    destination(cfg)
    return Grant(_fingerprint(cfg), scope)


def verify(db, cfg, grant):
    from . import ai
    if not isinstance(grant, Grant) or not hmac.compare_digest(_fingerprint(cfg), grant.config):
        raise Denied("Подтвердите передачу данных заново.")
    if db is not None and not hmac.compare_digest(_fingerprint(ai.settings(db)), grant.config):
        raise Denied("Настройки изменились. Подтвердите отправку заново.")
    return grant


@contextmanager
def operation(db, cfg, grant):
    if destination(cfg)[1]:
        yield
        return
    if getattr(_current, "value", None) is not None:
        raise Denied("Повторная операция ИИ.")
    verify(db, cfg, grant)
    _current.value = (db, grant)
    try:
        yield
    finally:
        _current.value = None


def require(cfg):
    if destination(cfg)[1]:
        return
    state = getattr(_current, "value", None)
    if state is None:
        raise Denied("Подтвердите передачу данных внешнему сервису.")
    return verify(state[0], cfg, state[1])


def consent_text(cfg, details):
    base, local = destination(cfg)
    return ("Получатель: " + base + "\nМодель: " + str(cfg["model"]) +
            ("\nЛокальный endpoint (проверьте настройки самого сервера)." if local
             else "\nВнешний сервис: данные покинут компьютер.") +
            ("\nПрокси: настроен" if cfg.get("proxy") else "") +
            "\n\n" + details)
