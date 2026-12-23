"""Резервные копии базы данных.

Копия делается средствами SQLite (online backup): она согласованна даже тогда, когда программа и бот в этот момент
пишут в базу. Копия создаётся при первом запуске за день и затем раз в сутки; хранится KEEP последних копий.
Восстановление выполняется при следующем запуске программы — до открытия базы (текущая база перед этим тоже
сохраняется в копию «перед восстановлением»).
"""
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from . import personal_test_scope as _test_scope
from .paths import app_dir, db_path

KEEP = 14
PREFIX = "court_monitor_"
MARKER = "restore_pending.txt"


def _deny_test_root(path):
    # The future TEST backup/restore flow requires separate, verified ownership.
    # This stable flow must not accidentally read or mutate its reserved namespace.
    parts = str(path).replace("/", "\\").casefold().split("\\")
    if _test_scope.TEST_DIRECTORY.casefold() in parts:
        raise _test_scope.PersonalTestScopeError("Резервная копия персональной тестовой версии не принадлежит рабочей версии.")


def backup_dir(db=None) -> Path:
    _test_scope.deny_unverified_external_operation()
    custom = (db.get_setting("backup_dir", "") if db is not None else "") or ""
    p = Path(custom) if custom.strip() else app_dir() / "Резервные копии"
    _deny_test_root(p)
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = app_dir() / "Резервные копии"
        _deny_test_root(p)
        p.mkdir(parents=True, exist_ok=True)
    return p


def list_backups(folder: Path):
    """Копии, новые сверху: [(путь, время создания)]."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(folder)
    out = []
    for f in folder.glob(PREFIX + "*.db"):
        out.append((f, datetime.fromtimestamp(f.stat().st_mtime)))
    return sorted(out, key=lambda x: x[1], reverse=True)


def make_backup(folder: Path, source: Path = None, note: str = "", keep: int = KEEP) -> Path:
    _test_scope.deny_unverified_external_operation()
    source = Path(source or db_path())
    _deny_test_root(source)
    _deny_test_root(folder)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{PREFIX}{datetime.now():%Y-%m-%d_%H-%M-%S}{('_' + note) if note else ''}.db"
    target = folder / name
    _deny_test_root(target)
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close(); src.close()
    prune(folder, keep)
    return target


def prune(folder: Path, keep: int = KEEP):
    """Лишние старые копии удаляются; копии «перед восстановлением» не удаляются автоматически."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(folder)
    regular = [f for f, _t in list_backups(folder) if "_перед_восстановлением" not in f.name]
    for f in regular[keep:]:
        try:
            f.unlink()
        except OSError:
            pass


def check_backup(path: Path) -> str:
    """Проверка файла копии: целостность и наличие таблицы дел. Возвращает пустую строку, если всё в порядке."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            con.execute("SELECT COUNT(*) FROM cases").fetchone()
        finally:
            con.close()
    except sqlite3.Error as ex:
        return f"файл не является базой программы ({ex})"
    return "" if ok == "ok" else f"база повреждена: {ok}"


def daily(db):
    """Копия раз в сутки (вызывается при запуске и по таймеру). Возвращает путь к копии или None."""
    _test_scope.deny_unverified_external_operation()
    today = datetime.now().strftime("%Y-%m-%d")
    if db.get_setting("last_backup_day") == today:
        return None
    path = make_backup(backup_dir(db))
    db.set_setting("last_backup_day", today)
    return path


def request_restore(path: Path):
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    marker = app_dir() / MARKER
    _deny_test_root(marker)
    marker.write_text(str(path), encoding="utf-8")


def apply_pending_restore():
    """Вызывается при запуске до открытия базы. Возвращает текст сообщения (или пустую строку)."""
    _test_scope.deny_unverified_external_operation()
    marker = app_dir() / MARKER
    try:
        _deny_test_root(marker)
    except _test_scope.PersonalTestScopeError as ex:
        return f"Восстановление не выполнено: {ex}"
    if not marker.exists():
        return ""
    src = Path(marker.read_text(encoding="utf-8").strip())
    # Reject a cross-edition source before consuming the restore marker.
    try:
        _deny_test_root(src)
        target = db_path()
        _deny_test_root(target)
    except _test_scope.PersonalTestScopeError as ex:
        return f"Восстановление не выполнено: {ex}"
    marker.unlink()
    problem = check_backup(src) if src.exists() else "файл копии не найден"
    if problem:
        return f"Восстановление не выполнено: {problem}."
    if target.exists():
        make_backup(backup_dir(None), target, note="перед_восстановлением")
    for suffix in ("-wal", "-shm"):
        side = Path(str(target) + suffix)
        if side.exists():
            side.unlink()
    shutil.copy2(src, target)
    return f"База восстановлена из копии {src.name}."


def rotate_log(path: Path, limit: int = 2 * 1024 * 1024):
    """Журнал ошибок больше limit переименовывается в *.1 (хранится одна прежняя копия)."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    try:
        if path.exists() and path.stat().st_size > limit:
            old = path.with_name(path.name + ".1")
            if old.exists():
                old.unlink()
            path.rename(old)
    except OSError:
        pass
