"""Расположение рабочих файлов программы."""
import os
from pathlib import Path


def documents_dir() -> Path:
    """Папка «Документы» текущего пользователя Windows (или домашняя папка в иных ОС)."""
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


def app_dir() -> Path:
    p = documents_dir() / "Мониторинг дел"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return app_dir() / "court_monitor.db"


def cases_root() -> Path:
    p = app_dir() / "Дела"
    p.mkdir(parents=True, exist_ok=True)
    return p
