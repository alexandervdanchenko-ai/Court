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


def install(conn):
    conn.executescript(SCHEMA)
    conn.commit()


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


def _claim(conn, now, force):
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM telegram_outbox ORDER BY id LIMIT 1").fetchone()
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


def flush(db, chat_id=None, sender=None, limiter=None, max_documents=20, now=None, force=False):
    """Последовательно отправить документы головы очереди; сбой не пропускает её."""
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
            row = _claim(db.conn, current, force)
            if row is None:
                break
            try:
                transfer = _transfer(row)
                name, payload = transfer.document(int(row["next_document"]))
                limiter.wait()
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
