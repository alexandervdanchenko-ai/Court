"""Commercial local diagnostic metadata. Unknown free text is never persisted.

A regular expression cannot prove arbitrary exception text is free of passwords
or tokens. Emit only fixed labels, bounded numeric values and known code modules.
This is not document encryption, and does not read stored secrets or old logs.
"""
import platform
import re


def commercial():
    try:
        from .build_config import COMMERCIAL_BUILD
        return COMMERCIAL_BUILD is not False
    except Exception:
        return True  # unknown edition must not authorize raw diagnostics


_UNKNOWN = "Событие программы (подробности скрыты)"
_ACTIONS = (
    ("Запуск программы", "Запуск программы"),
    ("Выход из программы", "Выход из программы"),
    ("ОШИБКА", "Ошибка программы"),
    ("Ошибка", "Ошибка программы"),
    ("Сообщение об ошибке", "Ошибка программы"),
    ("Предупреждение", "Предупреждение программы"),
    ("Проверка дел начата", "Проверка дел начата"),
    ("Проверка дел завершена", "Проверка дел завершена"),
    ("Фоновая служба", "Событие фоновой службы"),
    ("Открыто окно", "Открыто окно"),
    ("Кнопка", "Нажата кнопка"),
    ("Меню", "Выбран пункт меню"),
    ("Вкладка", "Выбрана вкладка"),
    ("Список", "Выбран список"),
    ("Выбрано в списке", "Выбран список"),
    ("Таблица/список", "Выбрана строка таблицы"),
    ("Клавиши", "Нажата комбинация клавиш"),
    ("Клавиша", "Нажата клавиша"),
    ("Смена оформления", "Изменено оформление"),
    ("Резервная копия", "Событие резервного копирования"),
    ("Сбой при прошлом завершении", "Предыдущий сеанс не завершён штатно"),
    ("Временные файлы", "Очистка временных файлов"),
)
_LABELS = frozenset([_UNKNOWN, *[label for _, label in _ACTIONS]])
_STAMPED = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})  (.+)")
_TYPES = frozenset(("Exception", "RuntimeError", "ValueError", "TypeError", "KeyError",
                    "IndexError", "AttributeError", "ImportError", "ModuleNotFoundError",
                    "OSError", "PermissionError", "FileNotFoundError", "TimeoutError",
                    "ConnectionError", "MemoryError", "OperationalError", "IntegrityError",
                    "DatabaseError", "HTTPError", "RequestException"))
_MODULES = frozenset(("main.py","actionlog.py","db.py","service.py","monitor.py","kad.py",
                      "arb.py","gas.py","mosgorsud.py","sudrf.py","highcourts.py","backup.py",
                      "license.py","updater.py","signed_updates.py","commercial_install.py",
                      "maintenance.py","ui_maintenance.py","ui_main.py","ui_settings.py",
                      "ui_gas.py","mcp_server.py","mcp_consultant.py","web.py","bot.py",
                      "tg_api.py","personal_diagnostics.py","ui_personal_diagnostics.py",
                      "calendar_sync.py","internal_calendar.py","sync.py","mobile.py",
                      "personal_mobile.py","secretstore.py","ai.py","ai_policy.py"))


def action_label(value):
    if type(value) is str:
        for prefix, label in _ACTIONS:
            if value.startswith(prefix):
                return label
    return _UNKNOWN


def report_actions(values):
    """Only our generated fixed labels, never an old free-text journal tail."""
    result = []
    for value in values:
        match = _STAMPED.fullmatch(value) if type(value) is str else None
        if match and match.group(2) in _LABELS:
            result.append(match.group(1) + "  " + match.group(2))
    return result


def report_title(value):
    if type(value) is str and value.startswith("Отчёт об аварийном"):
        return "Предыдущий сеанс не завершён штатно"
    return "Отчёт об ошибке программы"


def version(value):
    if type(value) is str and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}",value):
        return value
    return "не определена"


def build_number(value):
    return str(value) if type(value) is int and 0 <= value <= 9999999 else ""


def system_name():
    value = platform.system()
    return value if value in ("Windows","Linux","Darwin") else "other"


def theme_name(value):
    return value if type(value) is str and value in ("light","dark","system") else "не определено"


def exception_text(exc_type, tb):
    """Do not evaluate exception values or extract source lines/locals/paths."""
    try:
        name = getattr(exc_type,"__name__",None)
        kind = name if name in _TYPES else "Exception"
    except Exception:
        kind = "Exception"
    frames = []
    # The traceback object may contain arbitrary user-controlled code filenames.
    # Only known source basenames and bounded line numbers leave this function.
    try:
        while tb is not None and len(frames) < 32:
            code = tb.tb_frame.f_code
            filename = code.co_filename.replace("\\","/").rsplit("/",1)[-1]
            module = filename if filename in _MODULES else "unknown"
            line = tb.tb_lineno
            if type(line) is int and 0 < line <= 1000000:
                frames.append(f"{module}:{line}")
            tb = tb.tb_next
    except Exception:
        pass
    return kind + ("; кадры: " + ", ".join(frames[-8:]) if frames else "") + "; подробности скрыты"


def mcp_label(value):
    if type(value) is str:
        if value == "MCP: ошибка разрешённого инструмента.":
            return value
        if value.startswith("сервер ") and " запущен" in value:
            return "MCP: сервер запущен"
        if value.startswith("сервер ") and value.endswith(" остановлен"):
            return "MCP: сервер остановлен"
        if value.startswith("Traceback"):
            return "MCP: ошибка сервера"
    return "MCP: техническое событие (подробности скрыты)"
