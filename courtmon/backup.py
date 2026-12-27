"""Резервные копии базы данных.

Копия делается средствами SQLite (online backup): она согласованна даже тогда, когда программа и бот в этот момент
пишут в базу. Копия создаётся при первом запуске за день и затем раз в сутки; хранится KEEP последних копий.
Восстановление выполняется при следующем запуске программы — до открытия базы (текущая база перед этим тоже
сохраняется в копию «перед восстановлением»).
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from .paths import app_dir, db_path

KEEP = 14
PREFIX = "court_monitor_"
MARKER = "restore_pending.txt"


class BackupDestinationUnavailable(OSError):
    """The configured backup destination cannot be used; never substitute another folder."""


def configured_backup_path(value):
    """Validate a nonblank selected directory without creating it."""
    try:
        if not isinstance(value, str) or not value.strip() or "\\x00" in value:
            raise ValueError
        p = Path(value)
        if not p.is_absolute() or not p.is_dir():
            raise ValueError
    except (OSError, ValueError, TypeError):
        raise BackupDestinationUnavailable(
            "Папка резервных копий недоступна. Подключите прежний диск или выберите существующую папку. "
            "Другая папка автоматически не используется.") from None
    return p


def read_backup_setting(source):
    """Read only the local setting; a missing row is a known default."""
    try:
        con = _connect_existing(Path(source))
        try:
            row = con.execute("SELECT value FROM settings WHERE key=?", ("backup_dir",)).fetchone()
        finally:
            con.close()
        if row is None:
            return ""
        if not isinstance(row[0], str):
            raise ValueError
        return row[0]
    except (sqlite3.Error, OSError, ValueError, TypeError):
        raise BackupDestinationUnavailable(
            "Не удалось прочитать настройку папки резервных копий. "
            "Проверьте доступность рабочей базы; другая папка автоматически не используется.") from None


def backup_dir(db=None, *, source=None) -> Path:
    from .build_config import COMMERCIAL_BUILD
    if COMMERCIAL_BUILD and (db is not None or source is not None):
        value = read_backup_setting(source if source is not None else db.path)
        if value.strip():
            return configured_backup_path(value)
        # A successfully read empty/missing setting explicitly selects the default.
        try:
            p = app_dir() / "Резервные копии"
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            raise BackupDestinationUnavailable("Папка резервных копий по умолчанию недоступна.") from None
    custom = (db.get_setting("backup_dir", "") if db is not None else "") or ""
    p = Path(custom) if custom.strip() else app_dir() / "Резервные копии"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = app_dir() / "Резервные копии"
        p.mkdir(parents=True, exist_ok=True)
    return p


def list_backups(folder: Path):
    """Копии, новые сверху: [(путь, время создания)]."""
    out = []
    for f in folder.glob(PREFIX + "*.db"):
        out.append((f, datetime.fromtimestamp(f.stat().st_mtime)))
    return sorted(out, key=lambda x: x[1], reverse=True)


def _connect_existing(path: Path, *, writable=False, timeout=3):
    mode = "rw" if writable else "ro"
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=" + mode, uri=True, timeout=timeout)


def _copy(src, dst, timeout=30):
    deadline = time.monotonic() + timeout

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("Не удалось скопировать базу за допустимое время.")

    src.backup(dst, pages=128, progress=progress, sleep=0.1)


def _validate(conn, *, full=True, compatible=True):
    """Only an intact compatible CourtMonitor database, not an arbitrary SQLite file."""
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
    from .db import read_schema, schema_compatible
    if compatible and not schema_compatible(*read_schema(conn)):
        raise ValueError("копия требует более новой версии программы")


def _save_snapshot(src, folder: Path, note="", keep=KEEP, *, require_existing=False):
    if require_existing:
        configured_backup_path(str(folder))
    else:
        folder.mkdir(parents=True, exist_ok=True)
    suffix = f"_{note}" if note else ""
    if "/" in suffix or "\\" in suffix:
        raise ValueError("недопустимое имя резервной копии")
    name = f"{PREFIX}{datetime.now():%Y-%m-%d_%H-%M-%S}_{uuid.uuid4().hex}{suffix}.db"
    target = folder / name
    partial = target.with_suffix(".partial")
    # Exclusive name reservation; only remove files created by this invocation.
    with partial.open("xb"):
        pass
    try:
        dst = sqlite3.connect(str(partial))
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


def make_backup(folder: Path, source: Path = None, note: str = "", keep: int = KEEP, *,
                require_existing=False) -> Path:
    source = Path(source or db_path())
    src = _connect_existing(source)
    try:
        return _save_snapshot(src, folder, note, keep, require_existing=require_existing)
    finally:
        src.close()


def prune(folder: Path, keep: int = KEEP):
    """Лишние старые копии удаляются; копии «перед восстановлением» не удаляются автоматически."""
    regular = [f for f, _t in list_backups(folder) if "_перед_восстановлением" not in f.name]
    for f in regular[keep:]:
        try:
            f.unlink()
        except OSError:
            pass


def check_backup(path: Path) -> str:
    """Verify integrity and compatible application schema; never creates a missing database."""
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
    today = datetime.now().strftime("%Y-%m-%d")
    if db.get_setting("last_backup_day") == today:
        return None
    from .build_config import COMMERCIAL_BUILD
    if COMMERCIAL_BUILD:
        path = make_backup(backup_dir(db), db.path, require_existing=True)
    else:
        path = make_backup(backup_dir(db), db.path)
    db.set_setting("last_backup_day", today)
    return path


def _write_marker(marker, value):
    tmp = marker.with_name(marker.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, marker)
    finally:
        tmp.unlink(missing_ok=True)


def request_restore(path: Path):
    path = Path(path).resolve()
    if "\n" in str(path) or "\r" in str(path):
        raise ValueError("недопустимое имя файла")
    _write_marker(app_dir() / MARKER, str(path))


def _require_quiet():
    # GUI has already acquired its single-instance lock at startup. Other
    # program processes (MCP etc.) must leave voluntarily before restoring.
    # No attempts to terminate them.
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
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "personal_active_ops" in tables and conn.execute("SELECT 1 FROM personal_active_ops LIMIT 1").fetchone():
            raise RuntimeError("Выполняется операция CourtMonitor; восстановление отложено.")
        if "settings" in tables and conn.execute(
                "SELECT 1 FROM settings WHERE key='commercial_maintenance_owner'").fetchone():
            raise RuntimeError("Выполняется переключение версии; восстановление отложено.")
        conn.commit()    # EXCLUSIVE locking mode retains DB locks until close.
        return conn
    except BaseException:
        conn.close()
        raise


# These settings are local connection/authorization state, not historical
# case data. Preserve their current raw values, including DPAPI ciphertext;
# never decrypt, log, or revive a secret from a historical backup.
_SECURITY_PREFIXES = ("account_", "license_", "personal_", "relay_", "sync_", "esia_",
                      "gas_login_", "gas_autologin", "mos_login_", "mos_autologin",
                      "caldav_", "cal_feed_", "gh_", "mobile_", "tg_", "web_", "cf_",
                      "cons_", "ai_", "support_")
_LEASE_COLUMNS = ("id", "install_id", "firm", "tariff", "paid_until", "status",
                  "blob", "last_ok", "updated_at")


def _local_security_key(key):
    from .secretstore import is_secret
    return isinstance(key, str) and (key in ("install_id", "commercial_profile_owner_v1") or is_secret(key)
                                    or key.startswith(_SECURITY_PREFIXES))


def _security_trigger_guard(staged, current):
    # A backup can be older than today's schema. Never run unknown triggers
    # while copying protected settings or current lease into staging.
    query = ("SELECT name,sql FROM sqlite_master WHERE type='trigger' "
             "AND tbl_name IN ('settings','license_state','personal_active_ops','sync_flags')")
    known = dict(current.execute(query))
    for name, sql in staged.execute(query):
        if name not in known or known[name] != sql:
            raise ValueError("несовместимые триггеры локального состояния в резервной копии")


def _preserve_current_security(staged, current):
    from .build_config import COMMERCIAL_BUILD
    from .secretstore import PREFIX
    _security_trigger_guard(staged, current)
    old = dict(staged.execute("SELECT key,value FROM settings"))
    live = dict(current.execute("SELECT key,value FROM settings"))
    from .license import _profile_owner
    import re

    def owner(settings):
        marker = settings.get("commercial_profile_owner_v1")
        email = settings.get("account_email")
        derived = _profile_owner(email)
        if email not in (None, "") and not derived:
            raise ValueError("не удалось подтвердить адрес владельца локального профиля")
        if marker not in (None, ""):
            if not isinstance(marker,str) or not re.fullmatch(r"[a-f0-9]{64}", marker) or (derived and marker != derived):
                raise ValueError("не удалось подтвердить владельца локального профиля")
            return marker
        return derived

    previous_owner, current_owner = owner(old), owner(live)
    if previous_owner and current_owner and previous_owner != current_owner:
        raise ValueError("копия принадлежит другому личному аккаунту")
    if COMMERCIAL_BUILD and previous_owner and not current_owner:
        raise ValueError("сначала подтвердите владельца текущего личного профиля")
    if COMMERCIAL_BUILD and current_owner and not previous_owner:
        raise ValueError("в копии невозможно подтвердить владельца личного профиля")

    staged_tables = {r[0] for r in staged.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    current_tables = {r[0] for r in current.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    flags = "sync_flags" in staged_tables
    old_applying = None
    if flags:
        old_applying = staged.execute("SELECT v FROM sync_flags WHERE k='applying'").fetchone()
        staged.execute("INSERT INTO sync_flags(k,v) VALUES('applying','1') "
                       "ON CONFLICT(k) DO UPDATE SET v='1'")
    try:
        # Removing first is intentional: absent current settings (e.g. revoked
        # token, disconnected phone) must stay absent after a restore.
        staged.executemany("DELETE FROM settings WHERE key=?", [(k,) for k in old if _local_security_key(k)])
        staged.executemany("INSERT INTO settings(key,value) VALUES(?,?)",
                           [(k,v) for k,v in live.items() if _local_security_key(k)])
        if "personal_active_ops" in staged_tables:
            staged.execute("DELETE FROM personal_active_ops")
        staged.execute("DELETE FROM settings WHERE key='commercial_maintenance_owner'")
        if "license_state" in staged_tables:
            staged.execute("DELETE FROM license_state")
        if "license_state" in current_tables and current.execute("SELECT 1 FROM license_state LIMIT 1").fetchone():
            if "license_state" not in staged_tables:
                raise ValueError("в старой копии нет таблицы текущей лицензии")
            for conn in (current, staged):
                cols = {r[1] for r in conn.execute("PRAGMA table_info(license_state)")}
                if cols != set(_LEASE_COLUMNS):
                    raise ValueError("несовместимая структура текущей лицензии")
            token = live.get("account_session_token")
            if not COMMERCIAL_BUILD or (live.get("account_session_status") == "active"
                    and isinstance(token, str) and token.startswith(PREFIX)
                    and live.get("install_id")):
                names = ",".join(_LEASE_COLUMNS)
                staged.executemany(f"INSERT INTO license_state({names}) VALUES({','.join('?' for _ in _LEASE_COLUMNS)})",
                                   current.execute(f"SELECT {names} FROM license_state").fetchall())
        if COMMERCIAL_BUILD and not live.get("account_session_token"):
            # Never re-open a historical session when the current account has
            # no token. Preserve explicit denial states (replaced etc.).
            if live.get("account_session_status") not in ("replaced", "logout_pending", "signed_out"):
                staged.execute("INSERT INTO settings(key,value) VALUES('account_session_status','signed_out') "
                               "ON CONFLICT(key) DO UPDATE SET value='signed_out'")
    finally:
        if flags:
            if old_applying is None:
                staged.execute("DELETE FROM sync_flags WHERE k='applying'")
            else:
                staged.execute("UPDATE sync_flags SET v=? WHERE k='applying'", old_applying)
    staged.commit()


def apply_pending_restore(expected_source=None):
    """Restore via SQLite backup API, preserving journal and recovery copy.

    A crash after the in-progress marker is written is never retried
    automatically: inspect the recovery copy and request a new restore.
    """
    marker = app_dir() / MARKER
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
        if expected_source is not None and raw != str(Path(expected_source).resolve()):
            raise ValueError("запрос восстановления не совпадает с разрешённым файлом")
        src_path = Path(raw)
        target = db_path()
        if not src_path.is_file() or src_path.resolve() == target.resolve():
            raise ValueError("выберите отдельный файл резервной копии")
        if not target.is_file():
            raise ValueError("основная база отсутствует; требуется отдельное восстановление данных")
        _require_quiet()
        # Copy chosen data into private temporary SQLite file, then validate
        # that exact snapshot. It cannot change between validation and restore.
        import tempfile
        with tempfile.TemporaryDirectory(prefix="courtmon-restore-") as directory:
            staged = sqlite3.connect(str(Path(directory) / "snapshot.sqlite"))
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
                    from .build_config import COMMERCIAL_BUILD
                    if COMMERCIAL_BUILD:
                        from .client_directory_restore import validate_client_restore
                        validate_client_restore(staged, dest)
                    _preserve_current_security(staged, dest)
                    rescue = _save_snapshot(dest, backup_dir(None), note="перед_восстановлением")
                    if marker.read_text(encoding="utf-8").strip() != raw:
                        raise ValueError("запрос восстановления изменился")
                    _write_marker(marker, "IN_PROGRESS\n" + str(src_path) + "\n" + str(rescue))
                    started = True
                    _copy(staged, dest)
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
    try:
        if path.exists() and path.stat().st_size > limit:
            old = path.with_name(path.name + ".1")
            if old.exists():
                old.unlink()
            path.rename(old)
    except OSError:
        pass
