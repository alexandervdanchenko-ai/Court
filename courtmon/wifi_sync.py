"""Локальный Wi-Fi канал синхронизации CourtMonitor.

Первый срез К4: self-signed HTTPS, QR pairing, отзыв Bearer-токенов,
снимок ``mobile.pack`` и применение v2-журналов/команд через общий ``sync.py``.
Модуль не имеет побочных эффектов при импорте. Схема создается только при
явном включении сервера или вызове ``install``.

Здесь нет mDNS, правил Windows Firewall, QR-UI и iOS pinned TLS. Их нельзя
считать готовыми на основании модульных тестов этого файла.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import ssl
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import license as LIC
from . import relay_sync, sync
from .db import Database

LOG = logging.getLogger(__name__)
PROTOCOL = 2
PAIR_TTL = 5 * 60
PAIR_ATTEMPTS = 5
TOKEN_BYTES = 32
MAX_CONNECTIONS = 8
READ_TIMEOUT = 30
MAX_SNAPSHOT = 64 * 1024 * 1024
MAX_ENTRIES = relay_sync.MAX_ENTRIES
MAX_ENTRY_BYTES = relay_sync.MAX_ENTRY_BYTES
MAX_BATCH_BYTES = relay_sync.MAX_BATCH_BYTES
MAX_COMMAND_BYTES = 256 * 1024
MAX_JSON_BODY = MAX_BATCH_BYTES + 1024 * 1024
FAILURE_LIMIT = 30
FAILURE_WINDOW = 300
NODE_RE = relay_sync.NODE_RE
COMMAND_RE = relay_sync.COMMAND_RE

SCHEMA = """
CREATE TABLE IF NOT EXISTS wifi_pairing_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    code_hash TEXT NOT NULL,
    expires_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wifi_tokens (
    token_hash TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    last_used REAL
);
CREATE INDEX IF NOT EXISTS wifi_tokens_node ON wifi_tokens(node_id);
CREATE TABLE IF NOT EXISTS wifi_requests (
    kind TEXT NOT NULL,
    author_node TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (kind, author_node, idempotency_key)
);
CREATE TABLE IF NOT EXISTS wifi_journal (
    node_id TEXT NOT NULL,
    q INTEGER NOT NULL,
    entry_id TEXT NOT NULL,
    data TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    received_at REAL NOT NULL,
    PRIMARY KEY (node_id, entry_id),
    UNIQUE (node_id, q)
);
CREATE TABLE IF NOT EXISTS wifi_commands (
    command_id TEXT PRIMARY KEY,
    author_node TEXT NOT NULL,
    entry TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    received_at REAL NOT NULL
);
"""


class WifiError(Exception):
    """Безопасная для HTTP-ответа ошибка без тела запроса и секретов."""

    def __init__(self, message, status=400, code="invalid_request"):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CertificateMaterial:
    cert_pem: bytes
    key_pem: bytes
    fingerprint: str


@dataclass(frozen=True)
class Snapshot:
    blob: bytes
    sequence: int


def install(conn):
    """Создать Wi-Fi и общие v2-таблицы только после явного opt-in."""
    conn.executescript(SCHEMA)
    relay_sync.install(conn)
    conn.commit()


def _hash_secret(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def _b64url(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _uuid(value, field="Idempotency-Key"):
    if not isinstance(value, str):
        raise WifiError(f"Поле {field} должно быть UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        raise WifiError(f"Поле {field} должно быть UUID.") from None
    if str(parsed) != value:
        raise WifiError(f"Поле {field} должно быть каноническим UUID.")
    return value


def _node(value):
    if not isinstance(value, str) or not NODE_RE.fullmatch(value):
        raise WifiError("Некорректный node_id.")
    return value


def _command_id(value):
    if not isinstance(value, str) or not COMMAND_RE.fullmatch(value):
        raise WifiError("Некорректный command_id.")
    return value


def _fingerprint_der(cert_der):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_der_x509_certificate(cert_der)
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return _b64url(hashlib.sha256(spki).digest())


def generate_certificate(host="127.0.0.1", now=None):
    """Создать недолговечный серверный сертификат и SHA-256 его SPKI."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CourtMonitor Wi-Fi")])
    try:
        san = x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        san = x509.DNSName(host)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=True)
            .add_extension(x509.SubjectAlternativeName([san]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    return CertificateMaterial(cert_pem, key_pem, _fingerprint_der(cert.public_bytes(serialization.Encoding.DER)))


def verify_peer(cert_der, expected_fingerprint, now=None):
    """Проверить pinned SPKI, срок и serverAuth для локального клиента.

    Имя хоста намеренно не проверяется: адрес DHCP может измениться. Проверка
    отпечатка обязательна и выполняется до отправки Authorization или тела.
    """
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID

    if not isinstance(cert_der, bytes) or not expected_fingerprint:
        raise WifiError("Сертификат ПК не прошел pinned-проверку.", 403, "tls_pin_mismatch")
    try:
        cert = x509.load_der_x509_certificate(cert_der)
        actual = _fingerprint_der(cert_der)
        before = getattr(cert, "not_valid_before_utc", None)
        after = getattr(cert, "not_valid_after_utc", None)
        if before is None:
            before = cert.not_valid_before.replace(tzinfo=timezone.utc)
            after = cert.not_valid_after.replace(tzinfo=timezone.utc)
        current = datetime.now(timezone.utc) if now is None else now
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        usages = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        valid = (hmac.compare_digest(actual, expected_fingerprint) and before <= current <= after
                 and ExtendedKeyUsageOID.SERVER_AUTH in usages)
    except Exception:
        valid = False
    if not valid:
        raise WifiError("Сертификат ПК не прошел pinned-проверку.", 403, "tls_pin_mismatch")
    return True


def new_pairing(db, https_origin, certificate, now=None):
    """Создать новый одноразовый код и вернуть секретный QR без его записи в лог."""
    install(db.conn)
    parsed = urlsplit(https_origin)
    try:
        _ = parsed.port
    except ValueError:
        raise WifiError("Некорректный адрес HTTPS.") from None
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.path not in ("", "/")):
        raise WifiError("Для pairing нужен HTTPS-origin без пути и учетных данных.")
    code = secrets.token_urlsafe(16)
    now = time.time() if now is None else float(now)
    conn = db.conn
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM wifi_pairing_state")
        conn.execute("INSERT INTO wifi_pairing_state(id,code_hash,expires_at,attempts,created_at) "
                     "VALUES (1,?,?,0,?)", (_hash_secret(code), now + PAIR_TTL, now))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    params = {"v": "2", "k": _b64url(sync.key_of(db)),
              "h": https_origin.rstrip("/"), "o": code,
              "fp": certificate.fingerprint, "n": sync.node_id(db)}
    return "courtmon://pair?" + urlencode(params)


def pair(db, code, node_id, name, now=None):
    """Погасить одноразовый код и вернуть новый 256-битный pair token."""
    _node(node_id)
    if not isinstance(code, str) or not code or len(code) > 128:
        raise WifiError("Код подключения недействителен.", 403, "pairing_denied")
    if not isinstance(name, str) or len(name) > 120 or any(ord(c) < 32 for c in name):
        raise WifiError("Некорректное имя узла.")
    now = time.time() if now is None else float(now)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    conn = db.conn
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        state = conn.execute("SELECT * FROM wifi_pairing_state WHERE id=1").fetchone()
        valid = (state is not None and now <= float(state["expires_at"])
                 and hmac.compare_digest(state["code_hash"], _hash_secret(code)))
        if not valid:
            if state is not None:
                attempts = int(state["attempts"]) + 1
                if attempts >= PAIR_ATTEMPTS or now > float(state["expires_at"]):
                    conn.execute("DELETE FROM wifi_pairing_state WHERE id=1")
                else:
                    conn.execute("UPDATE wifi_pairing_state SET attempts=? WHERE id=1", (attempts,))
            conn.commit()
            raise WifiError("Код подключения недействителен или истек.", 403, "pairing_denied")
        conn.execute("DELETE FROM wifi_tokens WHERE node_id=?", (node_id,))
        conn.execute("INSERT INTO wifi_tokens(token_hash,node_id,name,created_at) VALUES (?,?,?,?)",
                     (_hash_secret(token), node_id, name.strip(), now))
        conn.execute("DELETE FROM wifi_pairing_state WHERE id=1")
        conn.commit()
    except WifiError:
        if conn.in_transaction:
            conn.rollback()
        raise
    except BaseException:
        conn.rollback()
        raise
    return {"pair_token": token, "pc_node": sync.node_id(db), "protocol": PROTOCOL}


def authenticate(db, authorization):
    """Определить автора исключительно по Bearer token, не по полям тела."""
    if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
        raise WifiError("Требуется Bearer token.", 401, "auth_required")
    token = authorization[7:]
    if not token or len(token) > 128 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
                                           for c in token):
        raise WifiError("Требуется Bearer token.", 401, "auth_required")
    row = db.conn.execute("SELECT node_id FROM wifi_tokens WHERE token_hash=?",
                          (_hash_secret(token),)).fetchone()
    if row is None:
        raise WifiError("Доступ отозван или token неверен.", 401, "auth_required")
    db.conn.execute("UPDATE wifi_tokens SET last_used=? WHERE token_hash=?", (time.time(), _hash_secret(token)))
    db.conn.commit()
    return row["node_id"]


def pairings(db):
    return [dict(row) for row in db.conn.execute(
        "SELECT node_id,name,created_at,last_used FROM wifi_tokens ORDER BY name,node_id")]


def revoke(db, node_id):
    cur = db.conn.execute("DELETE FROM wifi_tokens WHERE node_id=?", (node_id,))
    db.conn.commit()
    return cur.rowcount


def revoke_all(db):
    cur = db.conn.execute("DELETE FROM wifi_tokens")
    db.conn.execute("DELETE FROM wifi_pairing_state")
    db.conn.commit()
    return cur.rowcount


# ---------------------------------------------------------------- v2-журналы и команды
def _request_digest(body):
    raw = json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _previous_response(conn, kind, author, key, digest):
    row = conn.execute("SELECT * FROM wifi_requests WHERE kind=? AND author_node=? AND idempotency_key=?",
                       (kind, author, key)).fetchone()
    if row is None:
        return None
    if row["request_sha256"] != digest:
        raise WifiError("Idempotency-Key уже использован с другим телом.", 409, "idempotency_conflict")
    return json.loads(row["response_json"])


def _save_response(conn, kind, author, key, digest, response):
    conn.execute("INSERT INTO wifi_requests(kind,author_node,idempotency_key,request_sha256,response_json,created_at) "
                 "VALUES (?,?,?,?,?,?)", (kind, author, key, digest,
                                        json.dumps(response, ensure_ascii=True, separators=(",", ":")), time.time()))


def _decode_journal(key, author, raw):
    if not isinstance(raw, dict):
        raise WifiError("Элемент entries должен быть объектом.")
    try:
        entry_id = relay_sync._uuid(raw.get("entry_id"))
        data = raw.get("data")
        entry = relay_sync._decode_v2(key, author, entry_id, data)
    except relay_sync.RelayError as ex:
        raise WifiError("Журнальная запись не прошла проверку.", 400, ex.code or "invalid_entry") from None
    if not isinstance(data, str) or len(data.encode("ascii")) > MAX_ENTRY_BYTES:
        raise WifiError("Запись журнала превышает лимит.", 413, "payload_too_large")
    return entry_id, data, relay_sync._digest(data), entry


def apply_journal(db, key, author, body, idempotency_key):
    """Атомарно применить пакет телефона и сохранить исходные sealed bytes.

    ``last_q`` находится в общей с relay строке автора. Поэтому повтор q с новым
    eid отклоняется независимо от канала, а повтор прежнего eid не применяется.
    """
    _node(author)
    _uuid(idempotency_key)
    if not isinstance(body, dict) or not isinstance(body.get("entries"), list):
        raise WifiError("Тело должно содержать массив entries.")
    raw_entries = body["entries"]
    if not raw_entries or len(raw_entries) > MAX_ENTRIES:
        raise WifiError("Пакет журнала пуст или превышает лимит записей.", 413, "payload_too_large")
    if sum(len(item.get("data", "")) for item in raw_entries
           if isinstance(item, dict) and isinstance(item.get("data"), str)) > MAX_BATCH_BYTES:
        raise WifiError("Пакет журнала превышает лимит.", 413, "payload_too_large")
    decoded = [_decode_journal(key, author, raw) for raw in raw_entries]
    digest = _request_digest(body)
    conn = db.conn
    install(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        previous_response = _previous_response(conn, "journal", author, idempotency_key, digest)
        if previous_response is not None:
            conn.commit()
            return previous_response
        state = relay_sync._cursor_row(conn, relay_sync.CHANNEL, author)
        last_q = int(state["last_q"])
        accepted, duplicates, pending = [], [], []
        now = time.time()
        sync._set_flag(conn, "applying", 1)
        for entry_id, data, data_hash, entry in decoded:
            q = int(entry["q"])
            previous = conn.execute("SELECT * FROM relay_entry_dedup WHERE eid=?", (entry_id,)).fetchone()
            if previous is not None and (previous["node"] != author or int(previous["q"]) != q
                                         or previous["sha256"] != data_hash):
                raise WifiError("Тот же eid получен с другим автором, q или hash.", 409, "eid_conflict")
            if q > last_q + 1:
                raise WifiError("Обнаружен пропуск q.", 409, "journal_q_gap")
            if previous is not None:
                duplicates.append(entry_id)
                continue
            if q <= last_q:
                raise WifiError("Повтор q с другим eid отклонен.", 409, "journal_q_replay")
            try:
                sync.apply_entry(conn, entry)
            except sync.Unresolved:
                pending.append(json.dumps(entry, ensure_ascii=False))
            conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES (?,?,?,?)",
                         (entry_id, author, q, data_hash))
            conn.execute("INSERT INTO wifi_journal(node_id,q,entry_id,data,sha256,received_at) VALUES (?,?,?,?,?,?)",
                         (author, q, entry_id, data, data_hash, now))
            last_q = q
            accepted.append(entry_id)
        if pending:
            conn.executemany("INSERT INTO sync_pending(entry,added,first) VALUES (?,?,?)",
                             [(raw, now, now) for raw in pending])
        conn.execute("UPDATE relay_cursors SET last_q=? WHERE channel=? AND node_id=?",
                     (last_q, relay_sync.CHANNEL, author))
        response = {"accepted": accepted, "duplicates": duplicates}
        _save_response(conn, "journal", author, idempotency_key, digest, response)
        sync._set_flag(conn, "applying", None)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    sync._retry_pending(conn)
    return response


def _decode_command(key, author, body):
    if not isinstance(body, dict):
        raise WifiError("Команда должна быть объектом.")
    command_id = _command_id(body.get("command_id"))
    raw = {"command_id": command_id, "author_node": author, "entry": body.get("entry")}
    try:
        _cid, _author, data, entry = relay_sync._decode_command(key, raw)
    except relay_sync.RelayError as ex:
        raise WifiError("Команда не прошла проверку.", 400, ex.code or "invalid_command") from None
    if not isinstance(data, str) or len(data.encode("ascii")) > MAX_COMMAND_BYTES:
        raise WifiError("Команда превышает лимит.", 413, "payload_too_large")
    return command_id, data, relay_sync._digest(data), entry


def apply_command(db, key, author, body, idempotency_key):
    _node(author)
    command_id, data, data_hash, entry = _decode_command(key, author, body)
    if idempotency_key != command_id:
        raise WifiError("Idempotency-Key команды должен совпадать с command_id.")
    digest = _request_digest(body)
    conn = db.conn
    install(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        previous_response = _previous_response(conn, "command", author, idempotency_key, digest)
        if previous_response is not None:
            conn.commit()
            return previous_response
        previous = conn.execute("SELECT * FROM relay_command_dedup WHERE command_id=?", (command_id,)).fetchone()
        duplicate = previous is not None
        if duplicate and (previous["author_node"] != author or previous["sha256"] != data_hash):
            raise WifiError("command_id повторен с другим автором или hash.", 409, "command_conflict")
        if not duplicate:
            now = time.time()
            sync._set_flag(conn, "applying", 1)
            try:
                sync.apply_entry(conn, entry)
            except sync.Unresolved:
                conn.execute("INSERT INTO sync_pending(entry,added,first) VALUES (?,?,?)",
                             (json.dumps(entry, ensure_ascii=False), now, now))
            conn.execute("INSERT INTO relay_command_dedup(command_id,author_node,sha256) VALUES (?,?,?)",
                         (command_id, author, data_hash))
            conn.execute("INSERT INTO wifi_commands(command_id,author_node,entry,sha256,received_at) VALUES (?,?,?,?,?)",
                         (command_id, author, data, data_hash, now))
        response = {"command_id": command_id, "duplicate": duplicate}
        _save_response(conn, "command", author, idempotency_key, digest, response)
        sync._set_flag(conn, "applying", None)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    sync._retry_pending(conn)
    return response


# ---------------------------------------------------------------- локальный HTTPS
class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, app):
        self.app = app
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # BaseHTTPRequestHandler по умолчанию печатает traceback, где могут быть
        # пути и параметры запроса. Здесь остается только тип сбоя без тела.
        LOG.error("Wi-Fi connection failed: %s", type(sys.exc_info()[1]).__name__)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CourtMonitor"
    sys_version = ""

    def setup(self):
        self.request.settimeout(READ_TIMEOUT)
        self.request = self.server.app.ssl_context.wrap_socket(self.request, server_side=True)
        super().setup()

    def log_message(self, _format, *_args):
        return

    @property
    def app(self):
        return self.server.app

    def _send(self, status, body=b"", content_type=None, headers=None):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            self.send_header(name, str(value))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if body:
            self.wfile.write(body)
        self.close_connection = True

    def _json(self, status, value, request_id=""):
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"X-CourtMon-Request-Id": request_id} if request_id else {}
        self._send(status, body, "application/json; charset=utf-8", headers)

    def _error(self, error, request_id):
        self.app.record_failure(self.client_address[0])
        self._json(error.status, {"code": error.code, "message": error.message,
                                  "request_id": request_id}, request_id)

    def _body(self):
        if self.headers.get("Transfer-Encoding"):
            raise WifiError("Transfer-Encoding не поддерживается.")
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            raise WifiError("Требуется корректный Content-Length.") from None
        if length < 0 or length > MAX_JSON_BODY:
            raise WifiError("Тело запроса превышает лимит.", 413, "payload_too_large")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise WifiError("Тело запроса получено не полностью.")
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise WifiError("Требуется application/json.", 415, "unsupported_media_type")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise WifiError("Некорректный JSON.") from None
        if not isinstance(value, dict):
            raise WifiError("JSON должен быть объектом.")
        return value

    def _license_allowed(self, db):
        if not LIC.background_allowed(db):
            raise WifiError("Синхронизация заблокирована лицензией.", 403, "license_locked")

    def do_POST(self):
        request_id = str(uuid.uuid4())
        try:
            if not self.app.failure_allowed(self.client_address[0]):
                raise WifiError("Слишком много неуспешных запросов.", 429, "rate_limited")
            path = urlsplit(self.path).path
            if path not in ("/pair", "/journal", "/commands") or urlsplit(self.path).query:
                raise WifiError("Endpoint не найден.", 404, "not_found")
            body = self._body()
            db = self.app.open_db()
            try:
                self._license_allowed(db)
                if path == "/pair":
                    result = pair(db, body.get("code"), body.get("node_id"), body.get("name", ""))
                    self._json(200, result, request_id)
                    return
                author = authenticate(db, self.headers.get("Authorization"))
                key = sync.key_of(db)
                idem = self.headers.get("Idempotency-Key")
                if path == "/journal":
                    result = apply_journal(db, key, author, body, idem)
                else:
                    result = apply_command(db, key, author, body, idem)
                self._json(200, result, request_id)
            finally:
                db.conn.close()
        except WifiError as error:
            self._error(error, request_id)
        except (ssl.SSLError, socket.timeout, ConnectionError):
            self.close_connection = True
        except Exception as ex:
            LOG.error("Wi-Fi request %s failed: %s", request_id, type(ex).__name__)
            self._error(WifiError("Внутренняя ошибка Wi-Fi канала.", 500, "internal_error"), request_id)

    def do_GET(self):
        request_id = str(uuid.uuid4())
        try:
            if not self.app.failure_allowed(self.client_address[0]):
                raise WifiError("Слишком много неуспешных запросов.", 429, "rate_limited")
            parsed = urlsplit(self.path)
            if parsed.path != "/snapshot":
                raise WifiError("Endpoint не найден.", 404, "not_found")
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                raise WifiError("Некорректные параметры snapshot.") from None
            if set(query) - {"after"} or len(query.get("after", [])) > 1:
                raise WifiError("Некорректные параметры snapshot.")
            raw_after = query.get("after", ["0"])[0]
            if not re.fullmatch(r"[0-9]{1,18}", raw_after):
                raise WifiError("Параметр after должен быть неотрицательным целым.")
            after = int(raw_after)
            db = self.app.open_db()
            try:
                self._license_allowed(db)
                authenticate(db, self.headers.get("Authorization"))
                snapshot = self.app.snapshot_provider(db)
                if snapshot is None:
                    self._send(204)
                    return
                if not isinstance(snapshot, Snapshot):
                    snapshot = Snapshot(*snapshot)
                if not isinstance(snapshot.blob, bytes) or len(snapshot.blob) > MAX_SNAPSHOT:
                    raise WifiError("Снимок превышает лимит.", 500, "invalid_snapshot")
                if isinstance(snapshot.sequence, bool) or not isinstance(snapshot.sequence, int) \
                        or snapshot.sequence < 0:
                    raise WifiError("Некорректный snapshot_seq.", 500, "invalid_snapshot")
                if snapshot.sequence <= after:
                    self._send(204)
                    return
                headers = {"X-CourtMon-Node": sync.node_id(db),
                           "X-CourtMon-Snapshot-Seq": snapshot.sequence,
                           "X-CourtMon-SHA256": hashlib.sha256(snapshot.blob).hexdigest()}
                self._send(200, snapshot.blob, "application/octet-stream", headers)
            finally:
                db.conn.close()
        except WifiError as error:
            self._error(error, request_id)
        except (ssl.SSLError, socket.timeout, ConnectionError):
            self.close_connection = True
        except Exception as ex:
            LOG.error("Wi-Fi request %s failed: %s", request_id, type(ex).__name__)
            self._error(WifiError("Внутренняя ошибка Wi-Fi канала.", 500, "internal_error"), request_id)


class WifiServer:
    """Явно включаемый локальный HTTPS-сервер.

    ``database`` - путь к SQLite или factory, создающая Database в потоке запроса.
    По умолчанию сервер слушает только loopback. Для LAN вызывающий код должен
    отдельно выбрать частный интерфейс и настроить Firewall; это не делается здесь.
    """

    def __init__(self, database, snapshot_provider, host="127.0.0.1", port=0,
                 certificate=None, db_factory=None):
        self.db_path = Path(database) if db_factory is None else None
        self.db_factory = db_factory or (lambda: Database(self.db_path))
        self.snapshot_provider = snapshot_provider
        self.certificate = certificate or generate_certificate(host)
        self._tls_dir = tempfile.TemporaryDirectory(prefix="courtmon-wifi-")
        cert_path = Path(self._tls_dir.name) / "cert.pem"
        key_path = Path(self._tls_dir.name) / "key.pem"
        cert_path.write_bytes(self.certificate.cert_pem)
        key_path.write_bytes(self.certificate.key_pem)
        try:
            os.chmod(cert_path, 0o600)
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        self.ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.ssl_context.load_cert_chain(str(cert_path), str(key_path))
        self._failure_lock = threading.Lock()
        self._failures = {}
        self._closed = False
        self._thread = None
        db = self.open_db()
        try:
            install(db.conn)
        finally:
            db.conn.close()
        self.httpd = _HTTPServer((host, int(port)), _Handler, self)

    @property
    def host(self):
        return self.httpd.server_address[0]

    @property
    def port(self):
        return self.httpd.server_address[1]

    @property
    def origin(self):
        host = self.host
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"https://{host}:{self.port}"

    def open_db(self):
        return self.db_factory()

    def start(self):
        if self._thread is not None:
            return self
        self._thread = threading.Thread(target=self.httpd.serve_forever,
                                        kwargs={"poll_interval": 0.1},
                                        name="courtmon-wifi", daemon=True)
        self._thread.start()
        return self

    def pair_url(self, now=None):
        db = self.open_db()
        try:
            return new_pairing(db, self.origin, self.certificate, now=now)
        finally:
            db.conn.close()

    def failure_allowed(self, address):
        now = time.monotonic()
        with self._failure_lock:
            started, count = self._failures.get(address, (now, 0))
            if now - started >= FAILURE_WINDOW:
                started, count = now, 0
            self._failures[address] = (started, count)
            return count < FAILURE_LIMIT

    def record_failure(self, address):
        now = time.monotonic()
        with self._failure_lock:
            started, count = self._failures.get(address, (now, 0))
            if now - started >= FAILURE_WINDOW:
                started, count = now, 0
            self._failures[address] = (started, count + 1)
            if len(self._failures) > 1024:
                self._failures = {a: value for a, value in self._failures.items()
                                  if now - value[0] < FAILURE_WINDOW}

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._tls_dir.cleanup()

    def __enter__(self):
        return self.start()

    def __exit__(self, *_args):
        self.close()
