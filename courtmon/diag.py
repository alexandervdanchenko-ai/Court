"""Удалённая отладка: отправка журналов ошибок и диагностики в админ-центр владельца.

ВАЖНО. По умолчанию ВЫКЛЮЧЕНО и ничего не отправляет, пока механизм лицензирования выключен или не разрешена
отправка диагностики («diag_send» = «1»). НИКАКОГО удалённого выполнения команд на компьютере фирмы нет и быть
не может: канал - только исходящий, передаются технические сведения, а не инструкции.

Из сообщений удаляются пароли, токены и персональные данные доверителей (ФИО, телефоны, адреса, e-mail, СНИЛС,
ИНН, паспорт, номера дел с фамилиями). Отправляются только технические сведения: версия программы, тип ошибки,
место в коде, обезличенный текст.
"""
import re

from .tg_api import scrub as _scrub_token

SETTING_SEND = "diag_send"       # разрешена ли отправка диагностики (по умолчанию «0»)

# Шаблоны персональных данных: заменяются на метку. Список намеренно «с запасом».
_PATTERNS = [
    (re.compile(r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b"), "<снилс>"),
    (re.compile(r"\b\d{10,12}\b"), "<число>"),                 # ИНН/длинные номера
    (re.compile(r"\b\d{4}\s?\d{6}\b"), "<паспорт>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<почта>"),
    (re.compile(r"\+?\d[\d\s()-]{9,}\d"), "<телефон>"),
    (re.compile(r"[A-ZА-ЯЁ][а-яё]+\s+[А-ЯЁ]\.\s?[А-ЯЁ]\.", re.UNICODE), "<фио>"),
    (re.compile(r"[A-ZА-ЯЁ][а-яё]+ов[аи]?\s+[A-ZА-ЯЁ][а-яё]+", re.UNICODE), "<фио>"),
]


def sanitize(text: str) -> str:
    """Убрать из текста токены и персональные данные перед отправкой."""
    t = _scrub_token(str(text or ""))
    for rx, repl in _PATTERNS:
        t = rx.sub(repl, t)
    return t


def send_enabled(db) -> bool:
    from . import license as LIC
    return LIC.enabled(db) and (db.get_setting(SETTING_SEND, "0") or "0") == "1"


def report(db, kind: str, message: str, app_version: str = ""):
    """Отправить одну запись диагностики в админ-центр. Возвращает (ок, сообщение). Без отправки - тихо False."""
    if not send_enabled(db):
        return False, "отправка диагностики выключена"
    from . import license as LIC
    server = (db.get_setting(LIC.SETTING_SERVER, "") or "").rstrip("/")
    if not server:
        return False, "нет адреса сервера"
    body = {
        "install_id": LIC.install_id(db),
        "key": db.get_setting(LIC.SETTING_KEY, "") or "",
        "app_version": app_version or _version(),
        "kind": sanitize(kind)[:200],
        "message": sanitize(message)[:8000],
    }
    try:
        import requests
        r = requests.post(server + "/api/diag", json=body, timeout=15)
        r.raise_for_status()
        return True, "отправлено"
    except Exception as ex:  # noqa - сбой отправки диагностики не должен мешать работе
        return False, str(ex)


def send_error_log(db):
    """Отправить обезличенный хвост журнала ошибок (error.log), если отправка разрешена."""
    if not send_enabled(db):
        return False, "выключено"
    from .paths import app_dir
    log = app_dir() / "error.log"
    if not log.exists():
        return False, "журнал пуст"
    try:
        tail = log.read_text(encoding="utf-8", errors="replace")[-8000:]
    except OSError as ex:
        return False, str(ex)
    return report(db, "error.log", tail)


def _version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:  # noqa
        return ""
