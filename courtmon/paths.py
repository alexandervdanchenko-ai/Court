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


class ProfilePathError(OSError):
    """Commercial workspace cannot be proven separate from the stable edition."""


def _overlap(a, b):
    # Resolve before comparing to detect directory junctions and symlinks.
    a = os.path.normcase(str(Path(a).resolve()))
    b = os.path.normcase(str(Path(b).resolve()))
    try:
        common = os.path.commonpath((a, b))
    except ValueError:  # different Windows drive
        return False
    return common in (a, b)


def _pointer_path(pointer, *, strict=False):
    """Read only the location marker, never the other edition's database."""
    try:
        raw = pointer.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        # Distinguish a missing marker from a dangling link.
        if pointer.is_symlink():
            raise ProfilePathError("Рабочая папка указана недействительной ссылкой.")
        return None
    except (OSError, UnicodeError) as exc:
        raise ProfilePathError("Не удалось проверить указатель рабочей папки.") from exc
    p = Path(raw)
    if strict and (not raw or not p.is_absolute() or not p.is_dir()):
        raise ProfilePathError("Ранее выбранная коммерческая рабочая папка недоступна.")
    return p


def validate_commercial_home(path):
    """Reject aliasing before mkdir, SQLite open/migration or log writes.

    A deliberate OS/database edit is outside this guard. Ordinary mistaken
    paths, redirected Documents, copied home pointers and hardlinks fail closed.
    """
    import stat
    from .product_scope import local_root, is_own_root
    p = Path(path)
    try:
        own_install = local_root()
        stable_install = own_install.with_name("CourtMonitor")
        if not p.is_absolute() or not is_own_root(own_install):
            raise ProfilePathError("Коммерческая рабочая папка или каталог установки не изолированы.")
        if os.name == "nt" and str(p).startswith("\\\\"):
            raise ProfilePathError("Рабочая папка должна находиться на локальном диске.")
        for part in reversed((p, *p.parents)):
            try:
                info = part.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISDIR(info.st_mode) or part.is_symlink()
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ProfilePathError("Рабочая папка содержит ссылку или точку соединения.")
        protected = [stable_install, own_install, own_install.with_name("CourtMonitor-commercial-profile"),
                     documents_dir() / "Мониторинг дел"]
        personal_home = _pointer_path(stable_install / "home.txt")
        if personal_home is not None:
            protected.append(personal_home)
        if os.environ.get("COURTMON_HOME"):
            protected.append(Path(os.environ["COURTMON_HOME"]))
        if any(_overlap(p, other) for other in protected):
            raise ProfilePathError("Рабочая папка коммерческой версии совпадает с личной версией "
                                   "или каталогом установки. Укажите отдельную папку, данные не изменены.")
        if p.exists() and not p.is_dir():
            raise ProfilePathError("Коммерческая рабочая папка не является каталогом.")
        # SQLite sidecars can also alias active files of the other edition.
        for name in ("court_monitor.db", "court_monitor.db-wal", "court_monitor.db-shm",
                     "court_monitor.db-journal"):
            f = p / name
            try:
                info = f.lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ProfilePathError("Рабочая база коммерческой версии содержит ссылку или общий файл. "
                                       "Данные не изменены.")
    except ProfilePathError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        raise ProfilePathError("Не удалось доказать изоляцию коммерческой рабочей папки.") from exc
    return p


def app_dir() -> Path:
    # COURTMON_HOME — другая рабочая папка (проверки, переносная установка); иначе — папка, выбранная в настройках
    # («Перенести рабочую папку…», см. datamove.py); иначе — «Документы\Мониторинг дел»
    from .product_scope import home_env, documents_folder, commercial
    override = home_env()
    if os.environ.get(override):
        p = Path(os.environ[override])
    elif commercial():
        from .commercial_profile_selection import resolve_home
        return resolve_home()
    else:
        from .datamove import custom_home
        p = custom_home() or documents_dir() / documents_folder()
    if commercial():
        p = validate_commercial_home(p)
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return app_dir() / "court_monitor.db"


_root_cache = {}


class CasesRootUnavailable(OSError):
    """The commercial profile's case-material location is not available."""

    def __init__(self):
        super().__init__("Папка материалов дел недоступна или её настройку не удалось прочитать. "
                         "Проверьте диск и папку в настройках. Прежняя папка не заменена.")


def configured_cases_directory(value):
    """Explicit commercial choice; never create a missing configured directory."""
    try:
        if not isinstance(value, str) or not value.strip():
            raise CasesRootUnavailable()
        p = Path(value.strip())
        if not p.is_absolute() or not p.is_dir():
            raise CasesRootUnavailable()
        return p
    except (OSError, ValueError, TypeError):
        raise CasesRootUnavailable() from None


def _commercial_cases_root() -> Path:
    import sqlite3
    from contextlib import closing
    try:
        # A failed settings read is different from a deliberately empty setting.
        # Read-only URI: never create an empty replacement SQLite database.
        uri = db_path().resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as con:
            row = con.execute("SELECT value FROM settings WHERE key = 'cases_dir'").fetchone()
        if row is not None and not isinstance(row[0], str):
            raise CasesRootUnavailable()
        custom = row[0].strip() if row is not None else ""
        if custom:
            return configured_cases_directory(custom)
        p = app_dir() / "Дела"
        p.mkdir(parents=True, exist_ok=True)
        return p
    except (OSError, sqlite3.Error, ValueError, TypeError):
        raise CasesRootUnavailable() from None


def cases_root() -> Path:
    """Папка для дел: из настроек (например, папка внутри OneDrive) или «Документы\Мониторинг дел\Дела».
    Значение запоминается на минуту (при сборке снимка для телефона и отчётов оно нужно для каждого дела)."""
    from .product_scope import commercial
    if commercial():
        # Do not keep a stale commercial location after the disk/path changes.
        return _commercial_cases_root()
    import time
    key = str(db_path())
    hit = _root_cache.get(key)
    if hit and time.time() - hit[1] < 60:
        return hit[0]
    p = _cases_root()
    _root_cache[key] = (p, time.time())
    return p


def _cases_root() -> Path:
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
