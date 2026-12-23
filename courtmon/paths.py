"""Расположение рабочих файлов программы."""
import os
from pathlib import Path

from . import personal_test_scope as _test_scope


def documents_dir() -> Path:
    """Папка «Документы» текущего пользователя Windows (или домашняя папка в иных ОС)."""
    if _test_scope.enabled():
        return _test_scope.test_data_root()
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_PERSONAL = 5 — папка «Документы» (учитывает перенос на другой диск)
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)
            if buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def launcher_path() -> Path:
    """Постоянный путь программы для всего, что записывается во внешнюю конфигурацию (Claude Desktop, автозапуск,
    перезапуск, запуск после обновления). Новая раскладка: запускатель %LOCALAPPDATA%\\CourtMonitor\\CourtMonitor.exe,
    а не exe версии (versions\\<vid>\\...); старая схема и исходники - sys.executable. См. courtmon/layout.py."""
    from .layout import launcher_path as _lp
    return _lp()


def external_path() -> Path:
    """Путь программы для внешних записей (Claude Desktop, автозапуск): запускатель, если новая раскладка есть на
    компьютере, даже когда работает одиночный exe старой схемы (переходный период). См. layout.external_path."""
    from .layout import external_path as _ep
    return _ep()


def app_dir() -> Path:
    # COURTMON_HOME — другая рабочая папка (проверки, переносная установка); иначе — папка, выбранная в настройках
    # («Перенести рабочую папку…», см. datamove.py); иначе — «Документы\Мониторинг дел»
    if _test_scope.enabled():
        p = _test_scope.test_data_root()
    elif os.environ.get("COURTMON_HOME"):
        p = Path(os.environ["COURTMON_HOME"])
    else:
        from .datamove import custom_home
        p = custom_home() or documents_dir() / "Мониторинг дел"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return app_dir() / "court_monitor.db"


_root_cache = {}


def cases_root() -> Path:
    """Папка для дел: из настроек (например, папка внутри OneDrive) или «Документы\Мониторинг дел\Дела».
    Значение запоминается на минуту (при сборке снимка для телефона и отчётов оно нужно для каждого дела)."""
    if _test_scope.enabled():
        p = _test_scope.test_cases_root()
        p.mkdir(parents=True, exist_ok=True)
        return p
    import time
    key = str(db_path())
    hit = _root_cache.get(key)
    if hit and time.time() - hit[1] < 60:
        return hit[0]
    p = _cases_root()
    _root_cache[key] = (p, time.time())
    return p


def _cases_root() -> Path:
    if _test_scope.enabled():
        p = _test_scope.test_cases_root()
        p.mkdir(parents=True, exist_ok=True)
        return p
    import sqlite3
    custom = ""
    try:
        con = sqlite3.connect(str(db_path()), timeout=5)
        row = con.execute("SELECT value FROM settings WHERE key = 'cases_dir'").fetchone()
        con.close()
        custom = (row[0] or "").strip() if row else ""
    except sqlite3.Error:
        pass
    p = Path(custom) if custom else app_dir() / "Дела"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = app_dir() / "Дела"
        p.mkdir(parents=True, exist_ok=True)
    return p
