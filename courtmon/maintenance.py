"""Cross-process commercial version-switch admission gate.

Only the GUI owning the single-instance lock can acquire/clear this marker.
The database transaction serializes it against paid_operation in MCP/bot/workers.
It does not revoke the subscription, touch case files or cancel active work.
"""
import secrets
import re
import os
import uuid
import sqlite3
import json
import tempfile
from pathlib import Path

SETTING = "commercial_maintenance_owner"


class MaintenanceBusy(RuntimeError):
    pass


def pending(db):
    return bool(db.conn.execute("SELECT value FROM settings WHERE key=?", (SETTING,)).fetchone())


def prune_dead(conn):
    """Remove only entries whose recorded owner PID no longer exists.

    PID reuse, unknown/legacy identifiers and inaccessible process state are
    deliberately retained. Caller holds the admission transaction.
    """
    import psutil
    for (identifier,) in conn.execute("SELECT op_id FROM personal_active_ops").fetchall():
        if not isinstance(identifier, str):
            continue
        match = re.fullmatch(r"p([1-9][0-9]{0,9})-[0-9a-f]{32}", identifier)
        if not match:
            continue
        try:
            alive = psutil.pid_exists(int(match.group(1)))
        except (OSError, ValueError, psutil.Error):
            continue
        if not alive:
            conn.execute("DELETE FROM personal_active_ops WHERE op_id=?", (identifier,))


def _active(conn):
    return conn.execute("SELECT 1 FROM personal_active_ops LIMIT 1").fetchone() is not None


def _connection(db):
    return sqlite3.connect(str(db.path), timeout=0.25)


def acquire(db):
    token = secrets.token_hex(32)
    conn = _connection(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        prune_dead(conn)
        if conn.execute("SELECT 1 FROM settings WHERE key=?", (SETTING,)).fetchone() or _active(conn):
            raise MaintenanceBusy("Выполняется операция. Дождитесь её окончания.")
        conn.execute("INSERT INTO settings(key,value) VALUES(?,?)", (SETTING, token))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return token


def release(db, token):
    conn = _connection(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("DELETE FROM settings WHERE key=? AND value=?", (SETTING, token)).rowcount != 1:
            raise MaintenanceBusy("Защитная блокировка уже изменилась.")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()



def recover_gui(db):
    """Call only after exclusive GUI lock, current installed executable check.

    Marker surviving an interrupted switch must not prevent a legitimate new
    GUI from starting. Any still-admitted operations keep this fail closed.
    """
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        if pending(db):
            prune_dead(db.conn)
            if _active(db.conn):
                raise MaintenanceBusy("Ещё выполняется операция предыдущего сеанса.")
            db.conn.execute("DELETE FROM settings WHERE key=?", (SETTING,))
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise


def register_db_open(conn):
    """Opening an existing DB can run migrations, so it too must be admitted.

    New/pre-commercial databases have no registry yet; they cannot contain a
    maintenance marker from a running commercial GUI.
    """
    from . import updater
    import sys
    from .product_scope import home_env
    smoke = "--smoke-exit" in sys.argv and bool(os.environ.get(home_env()))
    if getattr(sys, "frozen", False) and not smoke and not updater.commercial_current_matches():
        raise MaintenanceBusy("Эта сборка уже не активна.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('settings','personal_active_ops')")}
        if "settings" in tables and conn.execute("SELECT 1 FROM settings WHERE key=?", (SETTING,)).fetchone():
            raise MaintenanceBusy("Выполняется переключение версии.")
        if tables != {"settings", "personal_active_ops"}:
            conn.commit()
            return None
        identifier=f"p{os.getpid()}-{uuid.uuid4().hex}"
        conn.execute("INSERT INTO personal_active_ops(op_id,session_tag,created_at) VALUES(?,?,datetime('now'))",
                     (identifier,"db-open"))
        conn.commit()
        return identifier
    except BaseException:
        conn.rollback()
        raise


def finish_db_open(conn, identifier):
    if identifier:
        conn.execute("DELETE FROM personal_active_ops WHERE op_id=?", (identifier,))
        conn.commit()


def pending_path(path):
    if not Path(path).exists():
        return False
    conn=sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            return False
        return bool(conn.execute("SELECT 1 FROM settings WHERE key=?",(SETTING,)).fetchone())
    finally:
        conn.close()


def recover_gui_path(path):
    """Raw connection: remove marker before Database's migration admission."""
    class Adapter:
        conn=sqlite3.connect(str(path),timeout=5)
    try:
        recover_gui(Adapter())
    finally:
        Adapter.conn.close()


def require(path, token):
    """Updater worker verifies ownership without opening a migratable Database."""
    if not isinstance(token, str) or len(token) != 64:
        raise MaintenanceBusy("Нет разрешения на переключение версии.")
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (SETTING,)).fetchone()
        if not row or row[0] != token or _active(conn):
            raise MaintenanceBusy("Работа ещё не остановлена.")
    finally:
        conn.close()


# A commercial restore request is authorized by the exact maintenance switch
# which created it, not by an old path-only marker or an unrelated update.
RESTORE_OWNER = "restore_pending.owner.json"


def _restore_files():
    from . import backup
    from .paths import app_dir
    root = app_dir()
    return root / backup.MARKER, root / RESTORE_OWNER


def _read_restore_text(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(65537)
        return raw.decode("utf-8") if len(raw) <= 65536 else None
    except (OSError, UnicodeError):
        return None


def _restore_record(owner):
    try:
        value = json.loads(_read_restore_text(owner) or "")
    except (ValueError, TypeError):
        return None
    if (not isinstance(value, dict) or set(value) != {"token", "source"}
            or not isinstance(value["token"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["token"])
            or not isinstance(value["source"], str) or not value["source"]):
        return None
    return value


def stage_restore(path, source, token):
    """Only the drained maintenance worker can publish a commercial restore."""
    from .pilot_integrations import active, notice
    if active():
        raise MaintenanceBusy(notice("Восстановление резервной копии"))
    from . import backup
    require(path, token)
    marker, owner = _restore_files()
    normalized = str(Path(source).resolve())
    backup.request_restore(Path(normalized))
    fd, tmp = None, None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".restore-owner-", dir=owner.parent)
        with os.fdopen(fd, "wb") as stream:
            fd = None
            stream.write(json.dumps({"token": token, "source": normalized}, ensure_ascii=False).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, owner)
    except BaseException:
        # Never leave a newly published path-only request after owner write
        # failed. If cleanup itself fails, startup still refuses its authority.
        try:
            if _read_restore_text(marker) == normalized:
                marker.unlink()
        except OSError:
            pass
        raise
    finally:
        if fd is not None:
            os.close(fd)
        if tmp is not None:
            Path(tmp).unlink(missing_ok=True)


def authorized_restore_record(path):
    """Return exact authorized owner record before clearing the old gate."""
    marker, owner = _restore_files()
    record = _restore_record(owner)
    if record is None or _read_restore_text(marker) != record["source"]:
        return None
    try:
        require(path, record["token"])
    except (MaintenanceBusy, OSError, sqlite3.Error, ValueError, TypeError):
        return None
    return record


def retire_restore_owner(record):
    """After one startup attempt, discard only its local owner proof."""
    _, owner = _restore_files()
    try:
        if _restore_record(owner) == record:
            owner.unlink()
    except OSError:
        pass


def cancel_restore_request(source, token):
    """Failed successor launch cancels only this exact, not-yet-started request."""
    marker, owner = _restore_files()
    record = {"token": token, "source": str(Path(source).resolve())}
    if _restore_record(owner) != record or _read_restore_text(marker) != record["source"]:
        return False
    try:
        marker.unlink()
        owner.unlink(missing_ok=True)
    except OSError:
        return False
    return True
