"""Telegram-резерв: неизменные manifest/части, строгая сборка и persistent outbox.

Канал видит только заранее зашифрованные bytes. Модуль не шифрует, не расшифровывает
и не применяет снимки/журналы. Сетевое подтверждение означает лишь отправку документа;
прикладное подтверждение по-прежнему приходит снимком/курсором ПК.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from . import relay_sync
from .tg_api import TgApi, TgError

VERSION = 2
PART_SIZE = 45 * 1024 * 1024
MAX_OBJECT_BYTES = 64 * 1024 * 1024
MAX_PARTS = 8
MAX_MANIFEST_BYTES = 16 * 1024
RETENTION_SECONDS = 24 * 60 * 60
RECEIVED_RETENTION = 30 * 24 * 60 * 60
DOCUMENT_INTERVAL = 1.0
DOCUMENTS_PER_MINUTE = 20
MAX_BACKOFF = 300
LEASE_SECONDS = 900
KINDS = {"snapshot", "journal", "command"}
COMMAND_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
HEX256_RE = re.compile(r"[0-9a-f]{64}\Z")
FLOOD_RE = re.compile(r"FLOOD(?:_WAIT)?[_ ](\d{1,9})(?:\D|\Z)", re.IGNORECASE)

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_outbox (
    id INTEGER PRIMARY KEY,
    transfer_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    payload BLOB NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts INTEGER NOT NULL,
    manifest BLOB NOT NULL,
    next_document INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL,
    lease_until REAL,
    last_error TEXT NOT NULL DEFAULT '',
    UNIQUE(node_id, kind, upload_id)
);
CREATE INDEX IF NOT EXISTS telegram_outbox_order ON telegram_outbox(id);
CREATE TABLE IF NOT EXISTS telegram_send_times (
    chat_id TEXT NOT NULL,
    sent_at REAL NOT NULL,
    PRIMARY KEY(chat_id, sent_at)
);
CREATE INDEX IF NOT EXISTS telegram_send_times_age ON telegram_send_times(sent_at);
CREATE TABLE IF NOT EXISTS telegram_completed (
    transfer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts INTEGER NOT NULL,
    manifest BLOB NOT NULL,
    completed_at REAL NOT NULL,
    UNIQUE(node_id, kind, upload_id)
);
CREATE TABLE IF NOT EXISTS telegram_incoming (
    transfer_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    parts INTEGER NOT NULL,
    manifest BLOB NOT NULL,
    state TEXT NOT NULL DEFAULT 'collecting',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    applied_at REAL,
    UNIQUE(node_id, kind, upload_id)
);
CREATE TABLE IF NOT EXISTS telegram_parts (
    transfer_id TEXT NOT NULL,
    part_no INTEGER NOT NULL,
    data BLOB NOT NULL,
    received_at REAL NOT NULL,
    PRIMARY KEY(transfer_id, part_no)
);
CREATE INDEX IF NOT EXISTS telegram_parts_transfer ON telegram_parts(transfer_id);
"""
_FLUSH_LOCK = threading.Lock()


class TelegramError(Exception):
    """Ошибка без ciphertext, токена и содержимого документа."""

    def __init__(self, message, code="invalid_transfer", retry_after=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


def _uuid(value, field_name="transfer_id"):
    if not isinstance(value, str):
        raise TelegramError(f"Поле {field_name} должно быть UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        raise TelegramError(f"Поле {field_name} должно быть UUID.") from None
    if str(parsed).casefold() != value.casefold():
        raise TelegramError(f"Поле {field_name} должно быть UUID с дефисами.")
    return value


def _integer(value, field_name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise TelegramError(f"Поле {field_name} имеет неверный формат.")
    return value


def _object_id(value, kind):
    if kind == "command" and isinstance(value, str) and COMMAND_ID_RE.fullmatch(value):
        return value
    return _uuid(value, "upload_id")


def _node(value):
    if not isinstance(value, str) or relay_sync.NODE_RE.fullmatch(value) is None:
        raise TelegramError("Некорректный node_id.")
    return value


def _digest(value):
    if not isinstance(value, str) or HEX256_RE.fullmatch(value) is None:
        raise TelegramError("Некорректный SHA-256.")
    return value


@dataclass(frozen=True)
class Transfer:
    transfer_id: str
    kind: str
    node_id: str
    upload_id: str
    payload: bytes = field(repr=False)
    size: int
    sha256: str
    parts: int

    @property
    def manifest(self):
        return {"v": VERSION, "kind": self.kind, "node_id": self.node_id,
                "upload_id": self.upload_id, "size": self.size,
                "sha256": self.sha256, "parts": self.parts}

    @property
    def manifest_bytes(self):
        return json.dumps(self.manifest, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":")).encode("utf-8")

    @property
    def document_count(self):
        return self.parts + 1

    def document(self, index):
        """0 — manifest, 1..parts — части; те же bytes при каждом повторе."""
        _integer(index, "document_index")
        if index == 0:
            return f"courtmon-{self.transfer_id}.json", self.manifest_bytes
        if index > self.parts:
            raise TelegramError("Номер части выходит за пределы manifest.")
        start = (index - 1) * PART_SIZE
        return (f"courtmon-{self.transfer_id}-{index:04d}.bin",
                self.payload[start:start + PART_SIZE])


def make_transfer(kind, node_id, upload_id, payload, transfer_id=None):
    if kind not in KINDS:
        raise TelegramError("Недопустимый kind Telegram-объекта.")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TelegramError("Telegram-объект должен быть байтовой строкой.")
    raw = bytes(payload)
    if not raw or len(raw) > MAX_OBJECT_BYTES:
        raise TelegramError("Размер Telegram-объекта должен быть от 1 до 64 МиБ.", "payload_too_large")
    parts = (len(raw) + PART_SIZE - 1) // PART_SIZE
    if parts > MAX_PARTS:
        raise TelegramError("Telegram-объект требует слишком много частей.", "payload_too_large")
    return Transfer(_uuid(transfer_id or str(uuid.uuid4())), kind, _node(node_id),
                    _object_id(upload_id, kind), raw, len(raw), hashlib.sha256(raw).hexdigest(), parts)


def parse_manifest(raw, expected_transfer_id=None):
    if not isinstance(raw, (bytes, bytearray, memoryview)) or not raw or len(raw) > MAX_MANIFEST_BYTES:
        raise TelegramError("Некорректный размер manifest.")
    try:
        value = json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise TelegramError("Manifest должен быть JSON UTF-8.") from None
    fields = {"v", "kind", "node_id", "upload_id", "size", "sha256", "parts"}
    if not isinstance(value, dict) or set(value) != fields or value.get("v") != VERSION \
            or isinstance(value.get("v"), bool):
        raise TelegramError("Некорректная схема manifest.")
    kind = value["kind"]
    if kind not in KINDS:
        raise TelegramError("Недопустимый kind manifest.")
    _node(value["node_id"])
    _object_id(value["upload_id"], kind)
    size = _integer(value["size"], "size", 1)
    parts = _integer(value["parts"], "parts", 1)
    if size > MAX_OBJECT_BYTES or parts > MAX_PARTS or parts != (size + PART_SIZE - 1) // PART_SIZE:
        raise TelegramError("Размер и число частей manifest не совпадают.", "payload_too_large")
    _digest(value["sha256"])
    if expected_transfer_id is not None:
        _uuid(expected_transfer_id)
    return value


def expected_part_size(manifest, index):
    parts = _integer(index, "part_index", 1)
    if parts > manifest["parts"]:
        raise TelegramError("Лишняя часть Telegram-объекта.")
    return min(PART_SIZE, manifest["size"] - (parts - 1) * PART_SIZE)


def validate_part(manifest, index, payload):
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TelegramError("Часть Telegram-объекта должна быть байтовой строкой.")
    raw = bytes(payload)
    if len(raw) != expected_part_size(manifest, index):
        raise TelegramError("Размер части не соответствует manifest.", "part_mismatch")
    return raw


class Assembly:
    """Части одного transfer_id; готовый объект возвращается только после полной сверки."""

    def __init__(self, transfer_id, manifest_raw, now=None):
        self.transfer_id = _uuid(transfer_id)
        self.manifest_raw = bytes(manifest_raw)
        self.manifest = parse_manifest(self.manifest_raw, transfer_id)
        self.created_at = time.time() if now is None else float(now)
        self.updated_at = self.created_at
        self.parts = {}

    def add_manifest(self, raw, now=None):
        if bytes(raw) != self.manifest_raw:
            raise TelegramError("Повтор manifest имеет другие bytes.", "manifest_conflict")
        self.updated_at = time.time() if now is None else float(now)
        return False

    def add_part(self, index, payload, now=None):
        raw = validate_part(self.manifest, index, payload)
        previous = self.parts.get(index)
        if previous is not None:
            if previous != raw:
                raise TelegramError("Повтор части имеет другие bytes.", "part_conflict")
            return False
        self.parts[index] = raw
        self.updated_at = time.time() if now is None else float(now)
        return True

    def assemble(self):
        if set(self.parts) != set(range(1, self.manifest["parts"] + 1)):
            raise TelegramError("Набор частей неполный.", "incomplete_transfer")
        raw = b"".join(self.parts[index] for index in range(1, self.manifest["parts"] + 1))
        if len(raw) != self.manifest["size"] or hashlib.sha256(raw).hexdigest() != self.manifest["sha256"]:
            raise TelegramError("Собранный объект не прошёл размер/SHA-256.", "object_mismatch")
        return raw


def cleanup(assemblies, now=None):
    """Удалить просроченные неполные наборы; возвращает число удалённых transfer_id."""
    current = time.time() if now is None else float(now)
    expired = [key for key, item in assemblies.items()
               if current - item.updated_at > RETENTION_SECONDS]
    for key in expired:
        del assemblies[key]
    return len(expired)


def receive_manifest(db, transfer_id, raw, now=None):
    """Сохранить строгий manifest до приёма частей; одинаковый повтор безопасен."""
    transfer_id = _uuid(transfer_id)
    manifest = parse_manifest(raw, transfer_id)
    manifest_raw = bytes(raw)
    current = time.time() if now is None else float(now)
    conn = _connection(db)
    install(conn)
    cleanup_incoming(conn, current)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?",
                           (transfer_id,)).fetchone()
        if row is not None:
            if bytes(row["manifest"]) != manifest_raw:
                raise TelegramError("Повтор manifest имеет другие bytes.", "manifest_conflict")
            if row["state"] == "collecting":
                conn.execute("UPDATE telegram_incoming SET updated_at=? WHERE transfer_id=?",
                             (current, transfer_id))
            conn.commit()
            return "duplicate"
        other = conn.execute(
            "SELECT transfer_id FROM telegram_incoming WHERE node_id=? AND kind=? AND upload_id=?",
            (manifest["node_id"], manifest["kind"], manifest["upload_id"])).fetchone()
        if other is not None:
            raise TelegramError("upload_id повторён с другим transfer_id.", "idempotency_conflict")
        conn.execute(
            "INSERT INTO telegram_incoming(transfer_id,kind,node_id,upload_id,size,sha256,parts,manifest,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (transfer_id, manifest["kind"], manifest["node_id"], manifest["upload_id"],
             manifest["size"], manifest["sha256"], manifest["parts"], manifest_raw, current, current))
        conn.commit()
        return "created"
    except BaseException:
        conn.rollback()
        raise


def receive_part(db, transfer_id, index, payload, now=None):
    """Сохранить часть только после manifest; конфликтный повтор не заменяет исходные bytes."""
    transfer_id = _uuid(transfer_id)
    _integer(index, "part_index", 1)
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TelegramError("Часть Telegram-объекта должна быть байтовой строкой.")
    raw = bytes(payload)
    current = time.time() if now is None else float(now)
    conn = _connection(db)
    install(conn)
    cleanup_incoming(conn, current)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?",
                           (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Manifest для части не найден.", "manifest_required")
        if row["state"] == "applied":
            conn.commit()
            return "applied"
        if row["state"] == "rejected":
            conn.commit()
            return "rejected"
        manifest = parse_manifest(bytes(row["manifest"]), transfer_id)
        raw = validate_part(manifest, index, raw)
        previous = conn.execute("SELECT data FROM telegram_parts WHERE transfer_id=? AND part_no=?",
                                (transfer_id, index)).fetchone()
        if previous is not None:
            if bytes(previous["data"]) != raw:
                raise TelegramError("Повтор части имеет другие bytes.", "part_conflict")
            conn.commit()
            return "duplicate"
        conn.execute("INSERT INTO telegram_parts(transfer_id,part_no,data,received_at) VALUES(?,?,?,?)",
                     (transfer_id, index, raw, current))
        conn.execute("UPDATE telegram_incoming SET updated_at=? WHERE transfer_id=?", (current, transfer_id))
        conn.commit()
        return "created"
    except BaseException:
        conn.rollback()
        raise


def _verified_incoming(conn, row):
    manifest = parse_manifest(bytes(row["manifest"]), row["transfer_id"])
    stored = conn.execute("SELECT part_no,data FROM telegram_parts WHERE transfer_id=? ORDER BY part_no",
                          (row["transfer_id"],)).fetchall()
    expected = list(range(1, manifest["parts"] + 1))
    if [int(part["part_no"]) for part in stored] != expected:
        raise TelegramError("Набор частей неполный.", "incomplete_transfer")
    raw = b"".join(validate_part(manifest, int(part["part_no"]), bytes(part["data"])) for part in stored)
    if len(raw) != manifest["size"] or hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
        raise TelegramError("Собранный объект не прошёл размер/SHA-256.", "object_mismatch")
    return raw, manifest


def assemble_incoming(db, transfer_id):
    """Вернуть bytes только после полной проверки; состояние набора не меняется."""
    transfer_id = _uuid(transfer_id)
    conn = _connection(db)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?",
                           (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Telegram-набор не найден.", "not_found")
        if row["state"] == "applied":
            raise TelegramError("Telegram-набор уже применён.", "already_applied")
        raw, _ = _verified_incoming(conn, row)
        conn.commit()
        return raw
    except BaseException:
        conn.rollback()
        raise


def apply_incoming(db, transfer_id, apply_callback, now=None):
    """Атомарно применить проверенный объект. Callback не должен делать commit/rollback."""
    transfer_id = _uuid(transfer_id)
    current = time.time() if now is None else float(now)
    conn = _connection(db)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?",
                           (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Telegram-набор не найден.", "not_found")
        if row["state"] == "applied":
            conn.commit()
            return None
        if row["state"] == "rejected":
            conn.rollback()
            raise TelegramError("Отклонённый Telegram-набор нельзя применить.", "rejected")
        raw, manifest = _verified_incoming(conn, row)
        apply_callback(raw, manifest)
        conn.execute("UPDATE telegram_incoming SET state='applied',applied_at=?,updated_at=? WHERE transfer_id=?",
                     (current, current, transfer_id))
        conn.execute("DELETE FROM telegram_parts WHERE transfer_id=?", (transfer_id,))
        conn.commit()
        return manifest
    except BaseException:
        conn.rollback()
        raise


def reject_incoming(db, transfer_id, now=None):
    """Оставить повреждённый набор до TTL, не применяя его и не повторяя разбор."""
    transfer_id = _uuid(transfer_id)
    current = time.time() if now is None else float(now)
    conn = _connection(db)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT state FROM telegram_incoming WHERE transfer_id=?",
                           (transfer_id,)).fetchone()
        if row is None:
            raise TelegramError("Telegram-набор не найден.", "not_found")
        if row["state"] == "collecting":
            conn.execute("UPDATE telegram_incoming SET state='rejected',updated_at=? WHERE transfer_id=?",
                         (current, transfer_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def cleanup_incoming(db, now=None):
    """Удалить просроченные наборы и старые технические отметки одной транзакцией."""
    current = time.time() if now is None else float(now)
    conn = _connection(db)
    install(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute("SELECT transfer_id FROM telegram_incoming "
                            "WHERE state IN ('collecting','rejected') AND updated_at<=?",
                            (current - RETENTION_SECONDS,)).fetchall()
        for row in rows:
            conn.execute("DELETE FROM telegram_parts WHERE transfer_id=?", (row["transfer_id"],))
            conn.execute("DELETE FROM telegram_incoming WHERE transfer_id=?", (row["transfer_id"],))
        conn.execute("DELETE FROM telegram_incoming WHERE state='applied' AND applied_at<=?",
                     (current - RECEIVED_RETENTION,))
        conn.execute("DELETE FROM telegram_completed WHERE completed_at<=?",
                     (current - RECEIVED_RETENTION,))
        conn.commit()
        return len(rows)
    except BaseException:
        conn.rollback()
        raise


def install(conn):
    if conn.row_factory is None:
        conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()


def _connection(value):
    return value.conn if hasattr(value, "conn") else value


def enqueue(db, transfer, now=None):
    """Сохранить объект и manifest до сети. Повтор допускается только с теми же bytes."""
    if not isinstance(transfer, Transfer):
        raise TelegramError("Нужен проверенный Transfer.")
    current = time.time() if now is None else float(now)
    install(db.conn)
    conn = db.conn
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT * FROM telegram_outbox WHERE node_id=? AND kind=? AND upload_id=?",
            (transfer.node_id, transfer.kind, transfer.upload_id)).fetchone()
        if row is not None:
            if row["transfer_id"] != transfer.transfer_id or bytes(row["payload"]) != transfer.payload \
                    or bytes(row["manifest"]) != transfer.manifest_bytes:
                raise TelegramError("Идентификатор объекта уже занят другими bytes.", "idempotency_conflict")
            conn.commit()
            return False
        completed = conn.execute(
            "SELECT * FROM telegram_completed WHERE node_id=? AND kind=? AND upload_id=?",
            (transfer.node_id, transfer.kind, transfer.upload_id)).fetchone()
        if completed is not None:
            if bytes(completed["manifest"]) != transfer.manifest_bytes:
                raise TelegramError("Подтверждённый идентификатор занят другими bytes.", "idempotency_conflict")
            conn.commit()
            return False
        if conn.execute("SELECT 1 FROM telegram_outbox WHERE transfer_id=?",
                        (transfer.transfer_id,)).fetchone() is not None or conn.execute(
                            "SELECT 1 FROM telegram_completed WHERE transfer_id=?",
                            (transfer.transfer_id,)).fetchone() is not None:
            raise TelegramError("transfer_id уже использован другим объектом.", "idempotency_conflict")
        conn.execute(
            "INSERT INTO telegram_outbox(transfer_id,kind,node_id,upload_id,payload,size,sha256,parts,manifest,"
            "created_at,updated_at,next_attempt) VALUES(?,?,?,?,?,?,?,?,?,?,?,0)",
            (transfer.transfer_id, transfer.kind, transfer.node_id, transfer.upload_id,
             transfer.payload, transfer.size, transfer.sha256, transfer.parts,
             transfer.manifest_bytes, current, current))
        conn.commit()
        return True
    except BaseException:
        conn.rollback()
        raise


def _transfer(row):
    raw = bytes(row["payload"])
    if len(raw) != row["size"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise TelegramError("Локальная Telegram-очередь повреждена.", "outbox_corrupted")
    transfer = Transfer(row["transfer_id"], row["kind"], row["node_id"], row["upload_id"],
                        raw, row["size"], row["sha256"], row["parts"])
    # Конструктор из SQLite тоже проходит валидацию; manifest не пересоздаётся при retry.
    make_transfer(transfer.kind, transfer.node_id, transfer.upload_id, raw, transfer.transfer_id)
    if bytes(row["manifest"]) != transfer.manifest_bytes:
        raise TelegramError("Manifest локальной очереди изменён.", "outbox_corrupted")
    return transfer


class DocumentRateLimiter:
    """Один документ/с и 20/мин; при db история сохраняется между перезапусками."""

    def __init__(self, db=None, chat_id="", clock=None, sleep=None):
        self.db = db
        self.chat_id = str(chat_id)
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.events = deque()

    def _rows(self, now):
        if self.db is None:
            while self.events and now - self.events[0] >= 60:
                self.events.popleft()
            return list(self.events)
        conn = self.db.conn
        conn.execute("DELETE FROM telegram_send_times WHERE chat_id=? AND sent_at<=?", (self.chat_id, now - 60))
        conn.commit()
        return [float(row[0]) for row in conn.execute(
            "SELECT sent_at FROM telegram_send_times WHERE chat_id=? ORDER BY sent_at", (self.chat_id,))]

    def _record(self, now):
        if self.db is None:
            self.events.append(now)
            return
        self.db.conn.execute("INSERT INTO telegram_send_times(chat_id,sent_at) VALUES(?,?)",
                             (self.chat_id, now))
        self.db.conn.commit()

    def wait(self):
        """Зарезервировать слот до сети; при crash пауза будет консервативной, не более быстрой."""
        while True:
            now = float(self.clock())
            rows = self._rows(now)
            delay = 0.0
            if rows:
                delay = max(delay, DOCUMENT_INTERVAL - (now - rows[-1]))
            if len(rows) >= DOCUMENTS_PER_MINUTE:
                delay = max(delay, 60.0 - (now - rows[0]))
            if delay <= 0:
                self._record(now)
                return 0.0
            self.sleep(delay)


def retry_after(error):
    value = getattr(error, "retry_after", None)
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return max(1, int(value))
    match = FLOOD_RE.search(str(getattr(error, "description", "") or str(error)))
    if match:
        return max(1, int(match.group(1)))
    if getattr(error, "status", None) == 429:
        return 1
    return None


def _temporary(error):
    if retry_after(error) is not None or getattr(error, "status", None) in (408, 429):
        return True
    status = getattr(error, "status", None)
    return getattr(error, "code", None) in {
        "network_error", "proxy_error", "temporarily_unavailable", "rate_limited", "timeout",
    } or (isinstance(status, int) and 500 <= status <= 599)


def _error_code(error):
    return str(getattr(error, "code", None) or "telegram_error")[:60]


def _claim(conn, now, force, kinds=None):
    conn.execute("BEGIN IMMEDIATE")
    try:
        if kinds is None:
            row = conn.execute("SELECT * FROM telegram_outbox ORDER BY id LIMIT 1").fetchone()
        else:
            kinds = tuple(sorted(set(kinds)))
            if not kinds or not set(kinds) <= KINDS:
                conn.commit()
                return None
            placeholders = ",".join("?" for _ in kinds)
            row = conn.execute(
                f"SELECT * FROM telegram_outbox WHERE kind IN ({placeholders}) ORDER BY id LIMIT 1",
                kinds).fetchone()
        if row is None or (not force and (row["next_attempt"] is None or row["next_attempt"] > now)) \
                or (row["lease_until"] is not None and row["lease_until"] > now):
            conn.commit()
            return None
        conn.execute("UPDATE telegram_outbox SET lease_until=?,updated_at=? WHERE id=?",
                     (now + LEASE_SECONDS, now, row["id"]))
        conn.commit()
        return conn.execute("SELECT * FROM telegram_outbox WHERE id=?", (row["id"],)).fetchone()
    except BaseException:
        conn.rollback()
        raise


def _failure(conn, row, error, now):
    temporary = _temporary(error)
    server_delay = retry_after(error)
    if server_delay is not None:
        delay = server_delay                 # retry_after/FLOOD_WAIT важнее локального backoff
    elif temporary:
        delay = min(MAX_BACKOFF, 2 ** min(int(row["attempts"]), 8))
    else:
        delay = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE telegram_outbox SET attempts=attempts+1,next_attempt=?,lease_until=NULL,"
            "last_error=?,updated_at=? WHERE id=?",
            (None if delay is None else now + delay, _error_code(error), now, row["id"]))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return delay


def _sender(db):
    from . import license as LIC
    if LIC.is_blocked(db):
        raise TgError("Лицензия заблокирована.", status=403, code="license_locked")
    token = db.get_setting("tg_token", "")
    api = TgApi(token, db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))

    def send(chat_id, filename, payload):
        return api.document(chat_id, payload, filename, caption="")
    return send


def flush(db, chat_id=None, sender=None, limiter=None, max_documents=20, now=None, force=False,
          kinds=None, authorize=None):
    """Отправить документы головы выбранной очереди; сбой не пропускает её.

    Прикладной канал задаёт допустимые kinds и повторно проверяет consent
    через authorize непосредственно перед каждой отправкой, даже после limiter.wait.
    """
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD or (sender is None and authorize is None):
        raise TelegramError("Обмен Telegram не разрешён.", "consent_required")
    if not _FLUSH_LOCK.acquire(blocking=False):
        return {"sent": 0, "transfers": 0, "pending": None, "busy": True, "error": ""}
    try:
        install(db.conn)
        chat_id = str(chat_id if chat_id is not None else db.get_setting("tg_sync_chat_id", "")).strip()
        if not chat_id:
            raise TelegramError("Не настроен приватный чат Telegram-резерва.", "not_configured")
        sender = sender or _sender(db)
        limiter = limiter or DocumentRateLimiter(db, chat_id)
        out = {"sent": 0, "transfers": 0, "pending": 0, "busy": False,
               "error": "", "retry_after": None}
        for _ in range(max(0, int(max_documents))):
            current = time.time() if now is None else float(now)
            row = _claim(db.conn, current, force, kinds)
            if row is None:
                break
            try:
                transfer = _transfer(row)
                name, payload = transfer.document(int(row["next_document"]))
                limiter.wait()
                if authorize is not None and not authorize(transfer.kind):
                    # Consent may have changed while waiting. Preserve document
                    # position and retry state, release only our unsent lease.
                    db.conn.execute("UPDATE telegram_outbox SET lease_until=NULL WHERE id=?", (row["id"],))
                    db.conn.commit()
                    out["error"] = "consent_required"
                    break
                sender(chat_id, name, payload)
            except (TgError, TelegramError, OSError, sqlite3.Error) as error:
                delay = _failure(db.conn, row, error, current)
                out["error"] = _error_code(error)
                out["retry_after"] = delay
                break
            complete = int(row["next_document"]) + 1 >= transfer.document_count
            db.conn.execute("BEGIN IMMEDIATE")
            try:
                if complete:
                    db.conn.execute(
                        "INSERT INTO telegram_completed(transfer_id,kind,node_id,upload_id,size,sha256,parts,"
                        "manifest,completed_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (transfer.transfer_id, transfer.kind, transfer.node_id, transfer.upload_id,
                         transfer.size, transfer.sha256, transfer.parts, transfer.manifest_bytes, current))
                    db.conn.execute("DELETE FROM telegram_outbox WHERE id=?", (row["id"],))
                else:
                    db.conn.execute(
                        "UPDATE telegram_outbox SET next_document=next_document+1,attempts=attempts+1,"
                        "lease_until=NULL,next_attempt=0,last_error='',updated_at=? WHERE id=?",
                        (current, row["id"]))
                db.conn.commit()
            except BaseException:
                db.conn.rollback()
                raise
            out["sent"] += 1
            if complete:
                out["transfers"] += 1
            # Постоянный ``now`` используется только тестами; в production время реальное.
        out["pending"] = db.conn.execute("SELECT COUNT(*) FROM telegram_outbox").fetchone()[0]
        return out
    finally:
        _FLUSH_LOCK.release()
