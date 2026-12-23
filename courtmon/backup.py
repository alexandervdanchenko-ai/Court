"""Резервные копии SQLite (включая подтверждённые записи в WAL).

Копия создаётся через SQLite online backup, временный файл проверяется до
публикации. Восстановление до открытия базы защищено отдельной спасательной
копией и эксклюзивным соединением; файлы WAL/SHM не удаляются вручную.
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import personal_test_scope as _test_scope
from .paths import app_dir, db_path

KEEP = 14
PREFIX = "court_monitor_"
MARKER = "restore_pending.txt"


def _deny_test_root(path):
    # Reject the reserved TEST namespace even if addressed through an alias.
    p = Path(path)
    try:
        candidates = (p, p.resolve())
    except OSError:
        raise _test_scope.PersonalTestScopeError("Не удалось проверить путь резервной копии.") from None
    for candidate in candidates:
        parts = str(candidate).replace("/", "\\").casefold().split("\\")
        if _test_scope.TEST_DIRECTORY.casefold() in parts:
            raise _test_scope.PersonalTestScopeError("Резервная копия персональной тестовой версии не принадлежит рабочей версии.")
        if set(parts) & {"courtmonitor-commercial", "courtmonitor-local-pilot", "courtmonitor-local-pilot-data"}:
            raise _test_scope.PersonalTestScopeError("Выбран путь другой редакции CourtMonitor.")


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
        try:
            _deny_test_root(f)
            if f.is_symlink() or not f.is_file() or getattr(f.lstat(), "st_file_attributes", 0) & 0x400:
                continue
            out.append((f, datetime.fromtimestamp(f.stat().st_mtime)))
        except (OSError, _test_scope.PersonalTestScopeError):
            continue
    return sorted(out, key=lambda x: x[1], reverse=True)


def _connect_existing(path: Path, *, writable=False, timeout=3):
    _test_scope.deny_unverified_external_operation()
    path = Path(path)
    _deny_test_root(path)
    mode = "rw" if writable else "ro"
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=" + mode, uri=True, timeout=timeout)


def _copy(src, dst, timeout=30):
    deadline = time.monotonic() + timeout

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("Не удалось скопировать базу за допустимое время.")

    src.backup(dst, pages=128, progress=progress, sleep=0.1)


def _validate(conn, *, full=True, compatible=True):
    conn.execute("PRAGMA trusted_schema=OFF")
    rows = conn.execute("PRAGMA integrity_check" if full else "PRAGMA quick_check").fetchall()
    if rows != [("ok",)]:
        raise ValueError("база повреждена")
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"cases", "courts", "settings"} <= tables:
        raise ValueError("файл не является базой CourtMonitor")
    for table, columns in (("cases", {"id", "court_id", "number"}),
                           ("courts", {"id", "name"}), ("settings", {"key", "value"})):
        if not columns <= {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
            raise ValueError("несовместимая структура базы CourtMonitor")
    # The personal edition has no commercial account. Do not copy/restore
    # a bound commercial profile accidentally (check existence, never read
    # or decrypt its credentials). The explicit separate migration workflow
    # is the right place for selected compatible data.
    if conn.execute("SELECT 1 FROM settings WHERE key IN "
                    "('commercial_profile_owner_v1','account_email','account_session_token','account_session_status') "
                    "AND value IS NOT NULL AND value <> '' LIMIT 1").fetchone():
        raise ValueError("копия принадлежит коммерческой редакции")
    from .db import read_schema, schema_compatible, SCHEMA_VERSION, MIN_READER_KEY
    version, minimum = read_schema(conn)
    if compatible and version > SCHEMA_VERSION:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (MIN_READER_KEY,)).fetchone()
        if not row or not str(row[0]).isdigit() or not 1 <= int(row[0]) <= SCHEMA_VERSION:
            raise ValueError("совместимость более новой схемы не подтверждена")
    if compatible and not schema_compatible(version, minimum):
        raise ValueError("копия требует более новой версии программы")


def _save_snapshot(src, folder: Path, note="", keep=KEEP):
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(folder)
    _validate(src, full=False, compatible=False)
    suffix = f"_{note}" if note else ""
    if any(ch in suffix for ch in '\\/:*?"<>|') or any(ord(ch) < 32 for ch in suffix):
        raise ValueError("недопустимое имя резервной копии")
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{PREFIX}{datetime.now():%Y-%m-%d_%H-%M-%S}_{uuid.uuid4().hex}{suffix}.db"
    target = folder / name
    partial = target.with_suffix(".partial")
    _deny_test_root(target)
    _deny_test_root(partial)
    with partial.open("xb"):
        pass
    try:
        dst = _connect_existing(partial, writable=True)
        try:
            _copy(src, dst)
            _validate(dst, full=False, compatible=False)
        finally:
            dst.close()
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    prune(folder, keep)
    return target


def make_backup(folder: Path, source: Path = None, note: str = "", keep: int = KEEP) -> Path:
    _test_scope.deny_unverified_external_operation()
    source = Path(source or db_path())
    _deny_test_root(source)
    _deny_test_root(folder)
    src = _connect_existing(source)
    try:
        return _save_snapshot(src, folder, note, keep)
    finally:
        src.close()


def prune(folder: Path, keep: int = KEEP):
    """Лишние старые копии удаляются; копии «перед восстановлением» не удаляются автоматически."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(folder)
    regular = [f for f, _t in list_backups(folder) if "_перед_восстановлением" not in f.name]
    for f in regular[keep:]:
        try:
            _deny_test_root(f)
            f.unlink()
        except (OSError, _test_scope.PersonalTestScopeError):
            pass


def check_backup(path: Path) -> str:
    """Проверка целостности и совместимости файла, без создания отсутствующей базы."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    try:
        con = _connect_existing(path)
        try:
            _validate(con)
        finally:
            con.close()
    except (sqlite3.Error, ValueError, OSError) as ex:
        return f"файл копии не подходит ({ex})"
    return ""


def daily(db):
    """Копия раз в сутки; отметка ставится только после подтверждённой копии."""
    _test_scope.deny_unverified_external_operation()
    today = datetime.now().strftime("%Y-%m-%d")
    if db.get_setting("last_backup_day") == today:
        return None
    path = make_backup(backup_dir(db), db.path)
    db.set_setting("last_backup_day", today)
    return path


def _write_marker(marker, value):
    _deny_test_root(marker)
    tmp = marker.with_name(marker.name + "." + uuid.uuid4().hex + ".tmp")
    _deny_test_root(tmp)
    try:
        with tmp.open("x", encoding="utf-8") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, marker)
    finally:
        tmp.unlink(missing_ok=True)


def request_restore(path: Path):
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    path = Path(path).resolve()
    if "\n" in str(path) or "\r" in str(path):
        raise ValueError("недопустимое имя файла")
    _write_marker(app_dir() / MARKER, str(path))


def _require_quiet():
    # A running MCP/GUI could otherwise resume writing after restore.
    # Do not terminate any process; fail closed if inspection is unavailable.
    try:
        import psutil
        from .datamove import other_processes
        if not callable(psutil.process_iter):
            raise RuntimeError("Недоступна проверка процессов.")
        others = other_processes()
    except Exception as exc:
        raise RuntimeError("Не удалось проверить другие процессы CourtMonitor.") from exc
    if others:
        raise RuntimeError("Закройте другие окна CourtMonitor и MCP-клиенты перед восстановлением.")


def _lock_target(target):
    conn = _connect_existing(target, writable=True, timeout=1)
    try:
        if conn.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()[0] != "exclusive":
            raise RuntimeError("Не удалось получить исключительный доступ к базе.")
        conn.execute("BEGIN EXCLUSIVE")
        conn.commit()     # exclusive locking mode retains DB locks until close
        return conn
    except BaseException:
        conn.close()
        raise


def apply_pending_restore():
    """Восстановить согласованный снимок до открытия базы, сохранив спасательную копию."""
    _test_scope.deny_unverified_external_operation()
    marker = app_dir() / MARKER
    try:
        _deny_test_root(marker)
    except _test_scope.PersonalTestScopeError as ex:
        return f"Восстановление не выполнено: {ex}"
    if not marker.exists():
        return ""
    staged = dest = None
    started = False
    rescue = None
    try:
        raw = marker.read_text(encoding="utf-8").strip()
        if raw.startswith("IN_PROGRESS\n"):
            return ("Предыдущее восстановление было прервано. Проверьте копию перед восстановлением "
                    "и при необходимости выберите её заново.")
        src_path = Path(raw)
        target = db_path()
        _deny_test_root(src_path)
        _deny_test_root(target)
        if not raw or not src_path.is_file() or src_path.resolve() == target.resolve():
            raise ValueError("выберите отдельный файл резервной копии")
        if not target.is_file():
            raise ValueError("основная база отсутствует; требуется отдельное восстановление данных")
        _require_quiet()
        import tempfile
        # Stage privately next to the target, on its own volume. Read the
        # selected backup including its committed WAL before touching target.
        with tempfile.TemporaryDirectory(prefix=".courtmon-restore-", dir=target.parent) as directory:
            p = Path(directory) / "snapshot.sqlite"
            _deny_test_root(p)
            staged = sqlite3.connect(str(p))
            try:
                src = _connect_existing(src_path)
                try:
                    _copy(src, staged)
                finally:
                    src.close()
                _validate(staged)
                dest = _lock_target(target)
                try:
                    _require_quiet()
                    rescue = _save_snapshot(dest, backup_dir(None), note="перед_восстановлением")
                    if marker.read_text(encoding="utf-8").strip() != raw:
                        raise ValueError("запрос восстановления изменился")
                    _write_marker(marker, "IN_PROGRESS\n" + str(src_path) + "\n" + str(rescue))
                    started = True
                    # SQLite backup to an exclusive destination, not a byte
                    # copy of its main file. Never unlink -wal or -shm.
                    _copy(staged, dest)
                    _validate(dest)
                    marker.unlink()
                finally:
                    dest.close()
                    dest = None
            finally:
                staged.close()
                staged = None
        return f"База восстановлена из копии {src_path.name}."
    except (sqlite3.Error, ValueError, OSError, RuntimeError) as ex:
        detail = f" Копия перед восстановлением: {rescue.name}." if rescue else ""
        if started:
            detail += " Автоматический повтор отключён; проверьте состояние и выберите копию заново."
        return f"Восстановление не выполнено или не подтверждено: {ex}.{detail}"
    finally:
        if dest is not None:
            dest.close()
        if staged is not None:
            staged.close()


def rotate_log(path: Path, limit: int = 2 * 1024 * 1024):
    """Журнал ошибок больше limit переименовывается в *.1 (хранится одна прежняя копия)."""
    _test_scope.deny_unverified_external_operation()
    _deny_test_root(path)
    try:
        if path.exists() and path.stat().st_size > limit:
            old = path.with_name(path.name + ".1")
            _deny_test_root(old)
            if old.exists():
                old.unlink()
            path.rename(old)
    except OSError:
        pass
