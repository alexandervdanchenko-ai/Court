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
