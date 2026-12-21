"""Выбор интернет-ретранслятора и постоянная очередь исходящих снимков.

Модуль не получает ключ фирмы и не изменяет шифртекст. В ``relay_outbox`` до
подтверждения хранятся точные байты ``mobile.pack``, постоянный ``upload_id``,
SHA-256 и состояние повторов. Старый режим OneDrive/gist не создаёт эти таблицы
и не вызывает этот модуль из ``mobile.publish``.

Это намеренно ограниченный вертикальный срез: отправка снимков, а не входящие
журналы/команды. Файловые offsets и серверные курсоры здесь не смешиваются.
"""
import hashlib
import time
import uuid
from dataclasses import dataclass

from . import license as LIC
from . import relay_client

MODES = ("auto", "relay")
LEASE_SECONDS = 900
MAX_BACKOFF = 300
FLUSH_LIMIT = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_outbox (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    upload_id TEXT NOT NULL UNIQUE,
    node TEXT NOT NULL,
    payload BLOB NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    digest TEXT NOT NULL DEFAULT '',
    generated TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL,
    lease_until REAL,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS relay_outbox_due ON relay_outbox(kind, next_attempt, id);
CREATE TABLE IF NOT EXISTS relay_counters (
    node TEXT PRIMARY KEY,
    snapshot_seq INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass
class Delivery:
    """Результат одной попытки; payload нужен для fallback/dual-write без перешифрования."""

    status: str
    upload_id: str
    node: str
    payload: bytes
    sha256: str
    digest: str
    generated: str
    error: relay_client.RelayError = None


def mode(db):
    value = (db.get_setting("sync_channel", "") or "").strip().lower()
    return value if value in MODES else "legacy"


def selected(db):
    """Relay выбирается только явной настройкой; унаследованные установки не затрагиваются."""
    return mode(db) in MODES


def dual_write(db):
    return (db.get_setting("sync_dual_write", "0") or "0") == "1"


def ready(db, transport=None):
    """Проверить реквизиты без сетевого запроса.

    В ``auto`` неполная настройка означает прежний канал. В ручном ``relay``
    молчаливый возврат к OneDrive/gist запрещён: ошибка показывается вызывающему.
    """
    try:
        relay_client._settings(db, transport)
        return True
    except relay_client.RelayError:
        if mode(db) == "auto":
            return False
        raise


def install(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def pending(db):
    install(db.conn)
    return db.conn.execute("SELECT COUNT(*) FROM relay_outbox").fetchone()[0]


def next_snapshot_seq(db, node):
    """Атомарно зарезервировать строго растущий номер; пропуск после сбоя допустим, повтор — нет."""
    install(db.conn)
    conn = db.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT snapshot_seq FROM relay_counters WHERE node = ?", (node,)).fetchone()
        seq = (int(row[0]) if row else 0) + 1
        conn.execute(
            "INSERT INTO relay_counters(node, snapshot_seq) VALUES (?, ?) "
            "ON CONFLICT(node) DO UPDATE SET snapshot_seq = excluded.snapshot_seq",
            (node, seq),
        )
        conn.commit()
        return seq
    except BaseException:
        conn.rollback()
        raise


def enqueue_snapshot(db, blob, node, digest, generated):
    """Сохранить ciphertext и digest атомарно, до первого сетевого обращения."""
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise relay_client.RelayError("Снимок должен быть байтовой строкой.", code="invalid_snapshot")
    raw = bytes(blob)
    upload_id = str(uuid.uuid4())
    now = time.time()
    install(db.conn)
    conn = db.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Один незавершённый снимок узла сначала должен быть подтверждён или отложен.
        if conn.execute("SELECT 1 FROM relay_outbox LIMIT 1").fetchone():
            conn.rollback()
            return None
        conn.execute(
            "INSERT INTO relay_outbox(kind, upload_id, node, payload, sha256, size, digest, generated, "
            "created_at, next_attempt) VALUES ('snapshot', ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (upload_id, node, raw, hashlib.sha256(raw).hexdigest(), len(raw), digest, generated, now),
        )
        # Нельзя ставить digest до сохранения ciphertext: иначе сбой потерял бы отправку.
        conn.execute(
            "INSERT INTO settings(key, value) VALUES ('mobile_digest', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (digest,),
        )
        conn.commit()
        return upload_id
    except BaseException:
        conn.rollback()
        raise


def _temporary(error):
    if error.status in (401, 403) or error.code in ("auth_required", "access_denied", "license_locked"):
        return False
    return (
        error.code in ("network_error", "temporarily_unavailable", "rate_limited", "invalid_response")
        or error.status in (408, 429)
        or (isinstance(error.status, int) and 500 <= error.status <= 599)
    )


def _error_label(error):
    code = error.code or "relay_error"
    return f"HTTP {error.status} {code}" if error.status is not None else code


def _claim(conn, now, force):
    conn.execute("BEGIN IMMEDIATE")
    try:
        due = "(next_attempt IS NULL OR next_attempt <= ?)" if force else \
              "(next_attempt IS NOT NULL AND next_attempt <= ?)"
        row = conn.execute(
            "SELECT * FROM relay_outbox WHERE kind = 'snapshot' AND " + due +
            " AND (lease_until IS NULL OR lease_until <= ?) ORDER BY id LIMIT 1",
            (now, now),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute(
            "UPDATE relay_outbox SET attempts = attempts + 1, lease_until = ?, last_error = '' WHERE id = ?",
            (now + LEASE_SECONDS, row["id"]),
        )
        conn.commit()
        return conn.execute("SELECT * FROM relay_outbox WHERE id = ?", (row["id"],)).fetchone()
    except BaseException:
        conn.rollback()
        raise


def _finish_failure(conn, row, error, now):
    attempts = int(row["attempts"])
    temporary = _temporary(error)
    if temporary:
        delay = min(MAX_BACKOFF, 2 ** min(max(0, attempts - 1), 8))
        next_attempt = now + delay
    else:
        next_attempt = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE relay_outbox SET next_attempt = ?, lease_until = NULL, last_error = ? WHERE id = ?",
            (next_attempt, _error_label(error), row["id"]),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return "retry" if temporary else "blocked"


def _delivery(status, row, raw, error=None):
    return Delivery(status, row["upload_id"], row["node"], raw, row["sha256"],
                    row["digest"], row["generated"], error)


def flush(db, transport=None, retries=None, now=None, force=False):
    """Передать созревшие элементы; остановиться на первой ошибке.

    Каждый вызов ограничен ``FLUSH_LIMIT``. Подтверждённый relay элемент удаляется;
    временная ошибка оставляет прежние bytes/upload_id и назначает backoff, а
    постоянная блокирует автоматические повторы до явного ``force``.
    """
    install(db.conn)
    conn = db.conn
    now = time.time() if now is None else float(now)
    out = []
    for _ in range(FLUSH_LIMIT):
        row = _claim(conn, now, force)
        if row is None:
            break
        raw = bytes(row["payload"])
        if len(raw) != row["size"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            error = relay_client.RelayError("Локальная очередь relay повреждена.", code="outbox_corrupted")
            status = _finish_failure(conn, row, error, now)
            out.append(_delivery(status, row, raw, error))
            break
        kwargs = {"transport": transport}
        if retries is not None:
            kwargs["retries"] = retries
        try:
            relay_client.push_snapshot(
                db, raw, node_id=row["node"], upload_id=row["upload_id"], **kwargs
            )
        except relay_client.RelayError as error:
            status = _finish_failure(conn, row, error, now)
            out.append(_delivery(status, row, raw, error))
            break
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM relay_outbox WHERE id = ?", (row["id"],))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        out.append(_delivery("sent", row, raw))
    return out
