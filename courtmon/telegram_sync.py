"""Резервный Telegram-канал: manifest, части и постоянная очередь.

Первый срез К4. Модуль передаёт только уже зашифрованные snapshot/JSONL/command
bytes и не получает ключ фирмы. Формат прикладных объектов не меняется. Здесь нет
MTProto/TDLib-сессии телефона, привязки чата, приёма Bot API updates и выбора auto.

Импорт не создаёт таблицы и не выполняет сеть. ``install(conn)`` вызывается только
при явном использовании канала. Отправка выполняется последовательно через
``send_next``: manifest, затем части с сохранением прогресса после каждого документа.
"""
import hashlib
import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass

from . import tg_api

PROTOCOL = 2
KINDS = frozenset(("snapshot", "journal", "command"))
MAX_OBJECT = 64 * 1024 * 1024
PART_SIZE = 45 * 1024 * 1024
MAX_PARTS = 8
MAX_MANIFEST = 16 * 1024
PART_TTL = 24 * 60 * 60
RECEIVED_RETENTION = 30 * 24 * 60 * 60
RATE_INTERVAL = 1.0
RATE_WINDOW = 60.0
RATE_LIMIT = 20
MAX_BACKOFF = 300
LEASE_SECONDS = 180
NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
DOCUMENT_RE = re.compile(r"courtmon-([0-9a-fA-F-]{36})(?:\.json|-[0-9]{4}\.bin)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_outbox (
    transfer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts_count INTEGER NOT NULL,
    payload BLOB NOT NULL,
    manifest_sent INTEGER NOT NULL DEFAULT 0,
    next_part INTEGER NOT NULL DEFAULT 1,
    attempts INTEGER NOT NULL DEFAULT 0,
    available_at REAL,
    lease_until REAL,
    created_at REAL NOT NULL,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS telegram_outbox_due
    ON telegram_outbox(available_at, lease_until, created_at);
CREATE TABLE IF NOT EXISTS telegram_completed (
    transfer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts_count INTEGER NOT NULL,
    completed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_incoming (
    transfer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts_count INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'collecting',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    applied_at REAL,
    UNIQUE(kind, node_id, upload_id)
);
CREATE TABLE IF NOT EXISTS telegram_parts (
    transfer_id TEXT NOT NULL,
    part_no INTEGER NOT NULL,
    data BLOB NOT NULL,
    received_at REAL NOT NULL,
    PRIMARY KEY(transfer_id, part_no)
);
CREATE INDEX IF NOT EXISTS telegram_parts_transfer ON telegram_parts(transfer_id);
CREATE TABLE IF NOT EXISTS telegram_send_log (
    id INTEGER PRIMARY KEY,
    sent_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS telegram_send_log_time ON telegram_send_log(sent_at);
"""


class TelegramError(Exception):
    """Безопасная для очереди ошибка без тела, token и ciphertext."""

    def __init__(self, message, status=None, code="telegram_error", retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class Transfer:
    transfer_id: str
    manifest: dict
    manifest_bytes: bytes
    parts: tuple

    @property
    def manifest_name(self):
        return manifest_name(self.transfer_id)

    def part_name(self, part_no):
        return part_name(self.transfer_id, part_no)


@dataclass(frozen=True)
class SendResult:
    status: str
    transfer_id: str = ""
    filename: str = ""
    completed: bool = False
    retry_after: float = 0
    error: str = ""


def install(conn):
    if conn.row_factory is None:
        conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()


def _uuid(value, field):
    if not isinstance(value, str):
        raise TelegramError(f"Поле {field} должно быть UUID.", code="invalid_request")
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise TelegramError(f"Поле {field} должно быть UUID.", code="invalid_request") from None


def _kind(value):
    if value not in KINDS:
        raise TelegramError("Некорректный тип Telegram-объекта.", code="invalid_request")
    return value


def _node(value):
    if not isinstance(value, str) or not NODE_RE.fullmatch(value):
        raise TelegramError("Некорректный node_id.", code="invalid_request")
    return value


def manifest_name(transfer_id):
    return f"courtmon-{_uuid(transfer_id, 'transfer_id')}.json"


def part_name(transfer_id, part_no):
    if isinstance(part_no, bool) or not isinstance(part_no, int) or not 1 <= part_no <= MAX_PARTS:
        raise TelegramError("Некорректный номер части.", code="invalid_part")
    return f"courtmon-{_uuid(transfer_id, 'transfer_id')}-{part_no:04d}.bin"


def transfer_id_from_name(filename):
    if not isinstance(filename, str):
        raise TelegramError("Некорректное имя документа.", code="invalid_request")
    # Имя разбирается строго, без basename-путей и произвольных suffix.
    match = DOCUMENT_RE.fullmatch(filename)
    if not match:
        raise TelegramError("Некорректное имя документа CourtMonitor.", code="invalid_request")
    return _uuid(match.group(1), "transfer_id")


def _manifest_bytes(manifest):
    return json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def _part_count(size):
    return (size + PART_SIZE - 1) // PART_SIZE


def create_transfer(kind, node_id, upload_id, blob, transfer_id=None):
    """Создать неизменяемый manifest и части точных ciphertext bytes."""
    _kind(kind)
    _node(node_id)
    upload_id = _uuid(upload_id, "upload_id")
    transfer_id = _uuid(transfer_id or str(uuid.uuid4()), "transfer_id")
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise TelegramError("Объект должен быть байтовой строкой.", code="invalid_request")
    raw = bytes(blob)
    if not raw or len(raw) > MAX_OBJECT:
        raise TelegramError("Размер объекта не допускается.", status=413, code="payload_too_large")
    count = _part_count(len(raw))
    if count > MAX_PARTS:
        raise TelegramError("Объект требует слишком много частей.", status=413, code="payload_too_large")
    manifest = {
        "v": PROTOCOL,
        "kind": kind,
        "node_id": node_id,
        "upload_id": upload_id,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "parts": count,
    }
    parts = tuple(raw[offset:offset + PART_SIZE] for offset in range(0, len(raw), PART_SIZE))
    return Transfer(transfer_id, manifest, _manifest_bytes(manifest), parts)


def parse_manifest(value, expected_transfer_id=None):
    """Проверить все транспортные поля до сохранения частей."""
    if expected_transfer_id is not None:
        _uuid(expected_transfer_id, "transfer_id")
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) > MAX_MANIFEST:
            raise TelegramError("Manifest превышает лимит.", status=413, code="payload_too_large")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise TelegramError("Некорректный JSON manifest.", code="invalid_manifest") from None
    if not isinstance(value, dict):
        raise TelegramError("Manifest должен быть объектом.", code="invalid_manifest")
    required = {"v", "kind", "node_id", "upload_id", "size", "sha256", "parts"}
    if set(value) != required or value.get("v") != PROTOCOL or isinstance(value.get("v"), bool):
        raise TelegramError("Неподдерживаемый manifest CourtMonitor.", code="invalid_manifest")
    _kind(value.get("kind"))
    _node(value.get("node_id"))
    value["upload_id"] = _uuid(value.get("upload_id"), "upload_id")
    size, count = value.get("size"), value.get("parts")
    if (isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_OBJECT
            or isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_PARTS):
        raise TelegramError("Некорректные размер или число частей.", code="invalid_manifest")
    if count != _part_count(size):
        raise TelegramError("Число частей не соответствует размеру.", code="invalid_manifest")
    if not isinstance(value.get("sha256"), str) or not SHA256_RE.fullmatch(value["sha256"]):
        raise TelegramError("Некорректный SHA-256 manifest.", code="invalid_manifest")
    return dict(value)


def _metadata(row):
    return {"v": PROTOCOL, "kind": row["kind"], "node_id": row["node_id"], "upload_id": row["upload_id"],
            "size": int(row["size"]), "sha256": row["sha256"], "parts": int(row["parts_count"])}


def _same_metadata(row, manifest):
    return _metadata(row) == {key: manifest[key] for key in ("v", "kind", "node_id", "upload_id", "size", "sha256", "parts")}


def enqueue(conn, kind, node_id, upload_id, blob, transfer_id=None, now=None):
    """Сохранить точные bytes до сети; повтор upload_id не меняет очередь."""
    requested_transfer_id = transfer_id
    transfer = create_transfer(kind, node_id, upload_id, blob, transfer_id)
    now = time.time() if now is None else float(now)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_outbox WHERE upload_id=?",
                           (transfer.manifest["upload_id"],)).fetchone()
        if row is not None:
            if not _same_metadata(row, transfer.manifest) or bytes(row["payload"]) != b"".join(transfer.parts):
                raise TelegramError("upload_id уже использован с другим объектом.", status=409,
                                    code="idempotency_conflict")
            conn.commit()
            return row["transfer_id"]
        row = conn.execute("SELECT * FROM telegram_completed WHERE upload_id=? OR transfer_id=?",
                           (transfer.manifest["upload_id"], transfer.transfer_id)).fetchone()
        if row is not None:
            if ((requested_transfer_id is not None and row["transfer_id"] != transfer.transfer_id)
                    or not _same_metadata(row, transfer.manifest)):
                raise TelegramError("Идентификатор уже подтверждён для другого объекта.", status=409,
                                    code="idempotency_conflict")
            conn.commit()
            return row["transfer_id"]
        if conn.execute("SELECT 1 FROM telegram_outbox WHERE transfer_id=?", (transfer.transfer_id,)).fetchone():
            raise TelegramError("transfer_id уже использован.", status=409, code="idempotency_conflict")
        conn.execute(
            "INSERT INTO telegram_outbox(transfer_id,kind,node_id,upload_id,size,sha256,parts_count,payload,"
            "created_at,available_at) VALUES (?,?,?,?,?,?,?,?,?,0)",
            (transfer.transfer_id, kind, node_id, transfer.manifest["upload_id"], len(b"".join(transfer.parts)),
             transfer.manifest["sha256"], len(transfer.parts), sqlite3.Binary(b"".join(transfer.parts)), now),
        )
        conn.commit()
        return transfer.transfer_id
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def pending(conn):
    install(conn)
    return conn.execute("SELECT COUNT(*) FROM telegram_outbox").fetchone()[0]


def _rate_delay(conn, now):
    rows = conn.execute("SELECT sent_at FROM telegram_send_log WHERE sent_at>? ORDER BY sent_at",
                        (now - RATE_WINDOW,)).fetchall()
    delay = 0.0
    if rows:
        delay = max(delay, float(rows[-1]["sent_at"]) + RATE_INTERVAL - now)
    if len(rows) >= RATE_LIMIT:
        delay = max(delay, float(rows[0]["sent_at"]) + RATE_WINDOW - now)
    return max(0.0, delay)


def _claim(conn, now, force):
    conn.execute("BEGIN IMMEDIATE")
    try:
        due = "((available_at IS NOT NULL AND available_at<=?) OR ?)"
        row = conn.execute(
            "SELECT * FROM telegram_outbox WHERE " + due +
            " AND (lease_until IS NULL OR lease_until<=?) ORDER BY created_at,transfer_id LIMIT 1",
            (now, int(bool(force)), now),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        conn.execute("UPDATE telegram_outbox SET lease_until=? WHERE transfer_id=?",
                     (now + LEASE_SECONDS, row["transfer_id"]))
        conn.commit()
        return conn.execute("SELECT * FROM telegram_outbox WHERE transfer_id=?", (row["transfer_id"],)).fetchone()
    except BaseException:
        conn.rollback()
        raise


def _temporary(error):
    if error.status in (401, 403) or error.code in ("auth_required", "access_denied", "license_locked"):
        return False
    return (error.code in ("network_error", "proxy_error", "rate_limited", "invalid_response",
                           "temporarily_unavailable")
            or error.status in (408, 429)
            or (isinstance(error.status, int) and 500 <= error.status <= 599))


def _error_label(error):
    code = error.code or "telegram_error"
    return f"HTTP {error.status} {code}" if error.status is not None else code


def _finish_failure(conn, row, error, now):
    attempts = int(row["attempts"]) + 1
    temporary = _temporary(error)
    if temporary:
        delay = error.retry_after if error.retry_after is not None else min(MAX_BACKOFF, 2 ** min(attempts - 1, 8))
        available_at = now + max(0.0, float(delay))
        status = "retry"
        retry_after = max(0.0, float(delay))
    else:
        available_at = None
        status = "blocked"
        retry_after = 0.0
    label = _error_label(error)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE telegram_outbox SET attempts=?,available_at=?,lease_until=NULL,last_error=? "
                     "WHERE transfer_id=?", (attempts, available_at, label, row["transfer_id"]))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return SendResult(status, row["transfer_id"], retry_after=retry_after, error=label)


def _finish_success(conn, row, filename, is_manifest, now):
    completed = False
    conn.execute("BEGIN IMMEDIATE")
    try:
        if is_manifest:
            conn.execute("UPDATE telegram_outbox SET manifest_sent=1,next_part=1,attempts=0,"
                         "available_at=0,lease_until=NULL,last_error='' WHERE transfer_id=?",
                         (row["transfer_id"],))
        else:
            next_part = int(row["next_part"]) + 1
            completed = next_part > int(row["parts_count"])
            if completed:
                conn.execute("INSERT INTO telegram_completed(transfer_id,kind,node_id,upload_id,size,sha256,"
                             "parts_count,completed_at) VALUES (?,?,?,?,?,?,?,?)",
                             (row["transfer_id"], row["kind"], row["node_id"], row["upload_id"],
                              row["size"], row["sha256"], row["parts_count"], now))
                conn.execute("DELETE FROM telegram_outbox WHERE transfer_id=?", (row["transfer_id"],))
            else:
                conn.execute("UPDATE telegram_outbox SET next_part=?,attempts=0,available_at=0,"
                             "lease_until=NULL,last_error='' WHERE transfer_id=?",
                             (next_part, row["transfer_id"]))
        conn.execute("INSERT INTO telegram_send_log(sent_at) VALUES (?)", (now,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return SendResult("sent", row["transfer_id"], filename, completed)


def send_next(conn, send_document, now=None, force=False):
    """Отправить не более одного документа с учётом rate limit и retry_after."""
    install(conn)
    now = time.time() if now is None else float(now)
    delay = _rate_delay(conn, now)
    if delay > 0:
        return SendResult("waiting", retry_after=delay)
    row = _claim(conn, now, force)
    if row is None:
        return SendResult("empty")
    raw = bytes(row["payload"])
    if len(raw) != int(row["size"]) or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        error = TelegramError("Локальная Telegram-очередь повреждена.", code="outbox_corrupted")
        return _finish_failure(conn, row, error, now)
    is_manifest = not bool(row["manifest_sent"])
    if is_manifest:
        transfer = create_transfer(row["kind"], row["node_id"], row["upload_id"], raw, row["transfer_id"])
        filename = transfer.manifest_name
        document = transfer.manifest_bytes
    else:
        part_no = int(row["next_part"])
        filename = part_name(row["transfer_id"], part_no)
        start = (part_no - 1) * PART_SIZE
        document = raw[start:start + PART_SIZE]
    try:
        send_document(filename, document)
    except TelegramError as error:
        return _finish_failure(conn, row, error, now)
    return _finish_success(conn, row, filename, is_manifest, now)


class BotSender:
    """Адаптер существующего ``TgApi.document`` без caption и plaintext."""

    def __init__(self, api, chat_id):
        self.api = api
        self.chat_id = chat_id

    def __call__(self, filename, document):
        try:
            return self.api.document(self.chat_id, document, filename, caption="")
        except tg_api.TgError as error:
            raise TelegramError(str(error), status=error.status, code=error.code,
                                retry_after=error.retry_after) from None


def receive_manifest(conn, transfer_id, value, now=None):
    transfer_id = _uuid(transfer_id, "transfer_id")
    manifest = parse_manifest(value, transfer_id)
    now = time.time() if now is None else float(now)
    install(conn)
    cleanup(conn, now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?", (transfer_id,)).fetchone()
        if row is not None:
            if not _same_metadata(row, manifest):
                raise TelegramError("transfer_id повторён с другим manifest.", status=409,
                                    code="manifest_conflict")
            conn.commit()
            return "duplicate"
        duplicate = conn.execute("SELECT * FROM telegram_incoming WHERE kind=? AND node_id=? AND upload_id=?",
                                 (manifest["kind"], manifest["node_id"], manifest["upload_id"])).fetchone()
        if duplicate is not None:
            if not _same_metadata(duplicate, manifest):
                raise TelegramError("upload_id повторён с другим manifest.", status=409,
                                    code="manifest_conflict")
            conn.commit()
            return "duplicate"
        conn.execute("INSERT INTO telegram_incoming(transfer_id,kind,node_id,upload_id,size,sha256,parts_count,"
                     "created_at,expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (transfer_id, manifest["kind"], manifest["node_id"], manifest["upload_id"],
                      manifest["size"], manifest["sha256"], manifest["parts"], now, now + PART_TTL))
        conn.commit()
        return "created"
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _expected_part_size(row, part_no):
    count = int(row["parts_count"])
    if part_no < count:
        return PART_SIZE
    return int(row["size"]) - PART_SIZE * (count - 1)


def receive_part(conn, transfer_id, part_no, data, now=None):
    transfer_id = _uuid(transfer_id, "transfer_id")
    if isinstance(part_no, bool) or not isinstance(part_no, int):
        raise TelegramError("Некорректный номер части.", code="invalid_part")
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TelegramError("Часть должна быть байтовой строкой.", code="invalid_part")
    raw = bytes(data)
    now = time.time() if now is None else float(now)
    install(conn)
    cleanup(conn, now)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?", (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Manifest для части не найден.", status=409, code="manifest_required")
        if row["state"] == "applied":
            conn.commit()
            return "applied"
        if not 1 <= part_no <= int(row["parts_count"]):
            raise TelegramError("Неожиданный номер части.", code="invalid_part")
        if len(raw) != _expected_part_size(row, part_no):
            raise TelegramError("Размер части не соответствует manifest.", code="invalid_part")
        previous = conn.execute("SELECT data FROM telegram_parts WHERE transfer_id=? AND part_no=?",
                                (transfer_id, part_no)).fetchone()
        if previous is not None:
            if bytes(previous["data"]) != raw:
                raise TelegramError("Часть повторена с другим содержимым.", status=409, code="part_conflict")
            conn.commit()
            return "duplicate"
        conn.execute("INSERT INTO telegram_parts(transfer_id,part_no,data,received_at) VALUES (?,?,?,?)",
                     (transfer_id, part_no, sqlite3.Binary(raw), now))
        conn.commit()
        return "created"
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _verified_blob(conn, row):
    transfer_id = row["transfer_id"]
    parts = conn.execute("SELECT part_no,data FROM telegram_parts WHERE transfer_id=? ORDER BY part_no",
                         (transfer_id,)).fetchall()
    expected = int(row["parts_count"])
    if len(parts) != expected or [int(part["part_no"]) for part in parts] != list(range(1, expected + 1)):
        raise TelegramError("Набор частей неполный.", status=409, code="incomplete_transfer")
    for part in parts:
        if len(bytes(part["data"])) != _expected_part_size(row, int(part["part_no"])):
            raise TelegramError("Часть повреждена.", code="invalid_part")
    raw = b"".join(bytes(part["data"]) for part in parts)
    if len(raw) != int(row["size"]) or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise TelegramError("Собранный объект не прошёл проверку SHA-256.", code="integrity_failed")
    return raw


def assemble(conn, transfer_id):
    """Вернуть bytes только после полной проверки; состояние не меняется."""
    transfer_id = _uuid(transfer_id, "transfer_id")
    install(conn)
    row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?", (transfer_id,)).fetchone()
    if row is None:
        raise TelegramError("Transfer не найден.", status=404, code="not_found")
    if row["state"] == "applied":
        raise TelegramError("Transfer уже применён.", status=409, code="already_applied")
    return _verified_blob(conn, row)


def apply_incoming(conn, transfer_id, apply_callback, now=None):
    """Атомарно применить проверенный объект и удалить его части.

    Callback получает ``(blob, manifest)`` и выполняется в той же SQLite-транзакции.
    Он должен проверять v2/eid/q и применять прикладной формат обычным кодом sync.py.
    """
    transfer_id = _uuid(transfer_id, "transfer_id")
    now = time.time() if now is None else float(now)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?", (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Transfer не найден.", status=404, code="not_found")
        if row["state"] == "applied":
            conn.commit()
            return None
        raw = _verified_blob(conn, row)
        manifest = _metadata(row)
        apply_callback(raw, manifest)
        conn.execute("UPDATE telegram_incoming SET state='applied',applied_at=? WHERE transfer_id=?",
                     (now, transfer_id))
        conn.execute("DELETE FROM telegram_parts WHERE transfer_id=?", (transfer_id,))
        conn.commit()
        return manifest
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def cleanup(conn, now=None):
    """Удалить просроченные неполные части и старые технические отметки."""
    now = time.time() if now is None else float(now)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute("SELECT transfer_id FROM telegram_incoming "
                            "WHERE state='collecting' AND expires_at<=?", (now,)).fetchall()
        for row in rows:
            conn.execute("DELETE FROM telegram_parts WHERE transfer_id=?", (row["transfer_id"],))
            conn.execute("DELETE FROM telegram_incoming WHERE transfer_id=?", (row["transfer_id"],))
        conn.execute("DELETE FROM telegram_incoming WHERE state='applied' AND applied_at<=?",
                     (now - RECEIVED_RETENTION,))
        conn.execute("DELETE FROM telegram_completed WHERE completed_at<=?", (now - RECEIVED_RETENTION,))
        conn.execute("DELETE FROM telegram_send_log WHERE sent_at<=?", (now - RATE_WINDOW,))
        conn.commit()
        return len(rows)
    except BaseException:
        conn.rollback()
        raise
