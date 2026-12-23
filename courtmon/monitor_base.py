"""Лёгкая часть monitor.py: признак заседания и папка дела. Только стандартная библиотека и paths.py - без сетевого
стека (requests, bs4, lxml), поэтому модуль можно подключать в серверах MCP, окне и боте без загрузки модулей
проверки дел (backlog-after-wave-2 №9, OPT-W5D-01). monitor.py реэкспортирует эти имена: прежние импорты
`from .monitor import HEARING_RE, case_folder, safe_name` продолжают работать."""
import re
from pathlib import Path

# заседания и беседы; записи описи документов и местонахождения дела (mos-gorsud.ru) заседаниями не являются
HEARING_RE = re.compile(r"^(?!Документ:|Местонахождение).*?(?:заседани|собеседовани|подготовка дела|\bбеседа\b|"
                        r"подготовка к судебному разбирательству)", re.I | re.S)


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\n\r\t]+', "-", s or "").strip(" .")
    return (s or "без названия")[:120]


def case_folder(c) -> Path:
    """Папка дела: указанная в карточке (например, существующая папка в OneDrive), иначе —
    «Папка для дел\\Доверитель\\Номер дела»."""
    own = (c["folder"] if "folder" in c.keys() else "") or ""
    from . import pilot_courts as PC
    if own:
        own = PC.local_folder(own)
    if own and Path(own).exists():
        return Path(own)
    from . import paths
    p = paths.cases_root() / safe_name(c["client"] or "Без доверителя") / safe_name(c["number"] or c["uid"] or f"дело {c['id']}")
    p = Path(PC.local_folder(p))
    p.mkdir(parents=True, exist_ok=True)
    return p
