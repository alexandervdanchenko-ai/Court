"""Удалённая отладка: отправка журналов ошибок и диагностики в админ-центр владельца.

ВАЖНО. По умолчанию ВЫКЛЮЧЕНО и ничего не отправляет, пока механизм лицензирования выключен или не разрешена
отправка диагностики («diag_send» = «1»). НИКАКОГО удалённого выполнения команд на компьютере фирмы нет и быть
не может: канал - только исходящий, передаются технические сведения, а не инструкции.

Типовые признаки токенов и персональных данных маскируются, но фильтрация свободного текста не гарантирует
полного обезличивания. Для коммерческой диагностики нужен отдельный просмотр и подтверждение отчёта
пользователем до отправки; автоматическую передачу сырых журналов включать нельзя.
"""
import re
from pathlib import Path
from urllib.parse import urlsplit

from .tg_api import scrub as _scrub_token

SETTING_SEND = "diag_send"       # разрешена ли отправка диагностики (по умолчанию «0»)

# Шаблоны персональных данных: заменяются на метку. Список намеренно «с запасом».
_PATTERNS = [
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), "<токен>"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"), "<токен>"),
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
    # Для коммерческой диагностики сначала нужен личный scoped endpoint и просмотр отчёта.
    return not LIC.COMMERCIAL_BUILD and LIC.enabled(db) and (db.get_setting(SETTING_SEND, "0") or "0") == "1"


def report(db, kind: str, message: str, app_version: str = ""):
    """Отправить одну запись диагностики в админ-центр. Возвращает (ок, сообщение). Без отправки - тихо False."""
    if not send_enabled(db):
        return False, "отправка диагностики выключена"
    from . import license as LIC
    server = LIC.server_url(db) if LIC.COMMERCIAL_BUILD else (db.get_setting(LIC.SETTING_SERVER, "") or "").rstrip("/")
    if not server:
        return False, "нет адреса сервера"
    key = db.get_setting(LIC.SETTING_KEY, "") or ""
    if not LIC.valid_key_format(key):
        return False, "нет действительного ключа установки"
    try:
        parsed = urlsplit(server)
        # HTTP допустим только для локального тестового сервера.
        # Никаких URL с учётными данными, query и fragment.
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
                or (parsed.scheme != "https" and not (parsed.scheme == "http" and local))):
            return False, "для диагностики требуется HTTPS"
        _ = parsed.port
    except ValueError:
        return False, "некорректный адрес сервера"
    def clean(value, limit):
        return sanitize(str(value or "").replace(key, "<ключ скрыт>"))[:limit]
    body = {
        "install_id": LIC.install_id(db),
        "key": key,
        "app_version": clean(app_version or _version(), 50),
        "kind": clean(kind, 200),
        "message": clean(message, 8000),
    }
    try:
        import requests
        # Не следуем даже HTTPS-редиректу: иначе ключ может уйти другому хосту.
        r = requests.post(server + "/api/diag", json=body, timeout=15, allow_redirects=False)
        if r.status_code != 200:
            return False, f"сервер не принял отчёт (HTTP {r.status_code})"
        if r.json().get("ok") is not True:
            return False, "сервер не подтвердил приём отчёта"
        return True, "отправлено"
    except Exception:  # noqa - не возвращаем URL/секреты из сетевого исключения
        return False, "не удалось отправить отчёт"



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


# Журналы серверов MCP (W2-A, PR #18): у каждого сервера свой файл, при 2 МБ прежний переименовывается в *.1;
# mcp.log пишут и окно (инструменты из веб-версии), и сервер --mcp. Файлы-замки ротации (*.lock) - не журналы.
MCP_LOGS = ("mcp.log", "mcp-consultant.log", "mcp-flash.log")


def mcp_log_files(folder=None):
    """Все журналы серверов MCP в рабочей папке: известные имена (MCP_LOGS) и любые другие mcp*.log (журналы
    будущих или прежних версий), каждый - прежняя копия *.1 перед текущим файлом. Только существующие файлы."""
    if folder is None:
        from .paths import app_dir
        folder = app_dir()
    folder = Path(folder)
    names = list(MCP_LOGS)
    try:
        names += sorted(p.name for p in folder.glob("mcp*.log") if p.name not in MCP_LOGS)
    except OSError:
        pass
    out = []
    for n in names:
        for p in (folder / (n + ".1"), folder / n):
            try:
                if p.is_file():
                    out.append(p)
            except OSError:
                continue
    return out


def send_mcp_logs(db):
    """Отправить обезличенные хвосты журналов всех серверов MCP (mcp*.log и *.1), если отправка разрешена.
    Предел сообщения (8000 знаков) делится между файлами поровну."""
    if not send_enabled(db):
        return False, "выключено"
    files = mcp_log_files()
    tail = 8000 // max(1, len(files)) - 40
    parts = []
    for p in files:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")[-tail:]
        except OSError as ex:
            text = f"(не прочитан: {ex})"
        parts.append(f"--- {p.name} ---\n{text}")
    if not parts:
        return False, "журналов серверов MCP нет"
    return report(db, "mcp.log", "\n".join(parts))


def _version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:  # noqa
        return ""
