"""Локальный Wi-Fi-канал CourtMonitor (HTTPS pairing, journal и commands).

Модуль не имеет сетевых side effects при импорте или создании объектов. Порт открывает
только ``WifiServer.start(enabled=True)``. Production-интеграция задаёт поставщика
снимков и выполняет forwarding из ``wifi_outbox``; этот модуль не вызывает mobile,
relay, admin-center, firewall или UPnP.

Поставщик снимков — callable со сигнатурой ``provider(after: int)``. Он возвращает
``None``, ``Snapshot(data, node, seq, sha256)`` либо tuple в порядке
``(exact_bytes: bytes, node: str, seq: int, sha256_lowercase_hex: str)``.
Поставщик должен только читать локальное состояние и не публиковать снимок/журнал.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from . import paths, relay_sync, secretstore, sync

CHANNEL = "wifi-journal-v2"
COMMANDS_CHANNEL = "wifi-commands-v2"
PAIR_TTL = 300
PAIR_MAX_FAILURES = 5
MAX_CONNECTIONS = 8
READ_TIMEOUT = 30
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
MAX_ENTRY_BYTES = 1024 * 1024
MAX_BATCH_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 1000
MAX_COMMAND_BYTES = 256 * 1024
MAX_PAIR_BODY = 16 * 1024
# JSON-конверт (UUID и имена полей) не входит в лимит суммарных sealed bytes.
MAX_JOURNAL_BODY = MAX_BATCH_BYTES + 1024 * 1024
MAX_COMMAND_BODY = MAX_COMMAND_BYTES + 16 * 1024
NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}\Z")
HEX256_RE = re.compile(r"[0-9a-f]{64}\Z")
ERROR_CODE_RE = re.compile(r"[a-z0-9_]{1,60}\Z")
PRIVATE_NETWORKS = {
    4: tuple(ipaddress.ip_network(value) for value in
             ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")),
    6: tuple(ipaddress.ip_network(value) for value in ("fc00::/7", "fe80::/10")),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_cursors (
    channel TEXT NOT NULL,
    node_id TEXT NOT NULL,
    cursor INTEGER NOT NULL DEFAULT 0,
    last_q INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (channel, node_id)
);
CREATE TABLE IF NOT EXISTS relay_entry_dedup (
    eid TEXT PRIMARY KEY,
    node TEXT NOT NULL,
    q INTEGER NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS relay_entry_dedup_author
    ON relay_entry_dedup(node, q);
CREATE TABLE IF NOT EXISTS relay_command_dedup (
    command_id TEXT PRIMARY KEY,
    author_node TEXT NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wifi_pairs (
    token_hash TEXT PRIMARY KEY,
    node TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wifi_pair_codes (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    code_hash TEXT NOT NULL,
    expires_at REAL NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0,
    used INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wifi_requests (
    idem_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    author TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS wifi_inbox (
    eid TEXT PRIMARY KEY,
    author TEXT NOT NULL,
    q INTEGER NOT NULL,
    gid TEXT NOT NULL,
    data TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    via_node TEXT NOT NULL,
    packet_id TEXT NOT NULL,
    received_at REAL NOT NULL,
    UNIQUE(author, q)
);
CREATE TABLE IF NOT EXISTS wifi_outbox (
    eid TEXT PRIMARY KEY,
    author TEXT NOT NULL,
    q INTEGER NOT NULL,
    gid TEXT NOT NULL,
    data TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    via_node TEXT NOT NULL,
    packet_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    received_at REAL NOT NULL,
    forwarded_at REAL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS wifi_outbox_forwarding
    ON wifi_outbox(status, received_at, eid);
"""


class WifiError(Exception):
    """Безопасная для HTTP-ответа ошибка без тела запроса и секретов."""

    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


def _invalid(message="Некорректный запрос."):
    raise WifiError(400, "invalid_request", message)


def _too_large(message="Превышен размер запроса."):
    raise WifiError(413, "payload_too_large", message)


def _node(value, field="node_id"):
    if not isinstance(value, str) or not NODE_RE.fullmatch(value):
        _invalid(f"Поле {field} имеет некорректный формат.")
    return value


def _uuid(value, field="Idempotency-Key"):
    if not isinstance(value, str):
        _invalid(f"Поле {field} должно быть UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        _invalid(f"Поле {field} должно быть UUID.")
    if str(parsed).casefold() != value.casefold():
        _invalid(f"Поле {field} должно быть UUID с дефисами.")
    # iOS UUID(uuidString:) сохраняет регистр: не менять ни persisted eid, ни ключ идемпотентности.
    return value


def _digest(data: str):
    try:
        raw = data.encode("ascii")
    except (AttributeError, UnicodeEncodeError):
        _invalid("Зашифрованная запись должна быть ASCII-строкой.")
    return hashlib.sha256(raw).hexdigest(), len(raw)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _connect(path: Path):
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def install(conn):
    """Создать Wi-Fi-таблицы и только необходимые общие dedup/cursor-таблицы."""
    conn.executescript(SCHEMA)
    conn.commit()


def _atomic_text(path: Path, text: str, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if exclusive:
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            try:
                path.unlink()
            except OSError:
                pass
            raise
        return True
    fd, temporary = tempfile.mkstemp(prefix=".wifi-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return True


def _protected(value: str):
    # secretstore использует Windows DPAPI. Если Windows объявляет DPAPI доступным,
    # открытый fallback здесь не допускается: лучше явно потребовать разблокированный
    # профиль пользователя, чем незаметно сохранить TLS private key открытым.
    protected = secretstore.protect(value)
    if secretstore.available() and (
            not isinstance(protected, str) or not protected.startswith(secretstore.PREFIX)):
        raise RuntimeError("Windows DPAPI недоступен для приватного ключа Wi-Fi.")
    return protected


@dataclass(frozen=True)
class Identity:
    certificate_pem: str
    private_key_pem: str = field(repr=False)
    spki_sha256: str

    @property
    def certificate(self):
        return x509.load_pem_x509_certificate(self.certificate_pem.encode("ascii"))

    def ssl_context(self):
        """Загрузить ключ в OpenSSL; расшифрованные runtime-файлы сразу удаляются."""
        directory = None
        cert_path = key_path = None
        try:
            directory = Path(tempfile.mkdtemp(prefix="courtmon-wifi-tls-"))
            cert_path = directory / "cert.pem"
            key_path = directory / "key.pem"
            for path, text in ((cert_path, self.certificate_pem), (key_path, self.private_key_pem)):
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="ascii") as stream:
                    stream.write(text)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.options |= ssl.OP_NO_COMPRESSION
            context.load_cert_chain(str(cert_path), str(key_path))
            return context
        finally:
            for path in (key_path, cert_path):
                if path is not None:
                    try:
                        path.unlink()
                    except OSError:
                        pass
            if directory is not None:
                try:
                    directory.rmdir()
                except OSError:
                    pass


class CertificateStore:
    """Постоянный self-signed ECDSA P-256 сертификат в приватных данных пользователя."""

    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else paths.app_dir() / "private" / "wifi"
        self.path = self.directory / "identity.json"
        self._lock = threading.RLock()

    @staticmethod
    def _create():
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CourtMonitor")])
        certificate = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True, content_commitment=False, key_encipherment=False,
                    data_encipherment=False, key_agreement=False, key_cert_sign=False,
                    crl_sign=False, encipher_only=False, decipher_only=False,
                ), critical=True,
            )
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("CourtMonitor")]), critical=False)
            .sign(key, hashes.SHA256())
        )
        private_pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")
        cert_pem = certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
        spki = key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        return Identity(cert_pem, private_pem, hashlib.sha256(spki).hexdigest())

    @staticmethod
    def _validate(identity):
        try:
            certificate = identity.certificate
            key = serialization.load_pem_private_key(identity.private_key_pem.encode("ascii"), password=None)
            public = key.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
            if not hmac.compare_digest(hashlib.sha256(public).hexdigest(), identity.spki_sha256):
                raise ValueError("identity mismatch")
            eku = certificate.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
            if ExtendedKeyUsageOID.SERVER_AUTH not in eku:
                raise ValueError("serverAuth missing")
            if certificate.not_valid_after_utc <= datetime.now(timezone.utc) or \
                    certificate.not_valid_before_utc > datetime.now(timezone.utc):
                raise ValueError("certificate validity")
        except Exception as exc:
            raise RuntimeError("Сохранённый сертификат Wi-Fi повреждён или недоступен.") from exc
        return identity

    def load_or_create(self):
        with self._lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if raw.get("v") != 1:
                    raise ValueError("identity version")
                private = secretstore.unprotect(raw["private_key"])
                if not private:
                    raise ValueError("private key unavailable")
                return self._validate(Identity(raw["certificate"], private, raw["spki_sha256"]))
            except FileNotFoundError:
                pass
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                raise RuntimeError("Сохранённый сертификат Wi-Fi повреждён или недоступен.") from None
            identity = self._create()
            raw = json.dumps({
                "v": 1,
                "certificate": identity.certificate_pem,
                "private_key": _protected(identity.private_key_pem),
                "spki_sha256": identity.spki_sha256,
            }, ensure_ascii=True, separators=(",", ":"))
            if not _atomic_text(self.path, raw, exclusive=True):
                return self.load_or_create()
            return identity

    def rotate(self):
        """Сформировать новую пару и атомарно заменить identity; старый QR недействителен."""
        with self._lock:
            identity = self._create()
            raw = json.dumps({
                "v": 1,
                "certificate": identity.certificate_pem,
                "private_key": _protected(identity.private_key_pem),
                "spki_sha256": identity.spki_sha256,
            }, ensure_ascii=True, separators=(",", ":"))
            _atomic_text(self.path, raw)
            return identity


class Pairing:
    """Одноразовые коды и HMAC-хеши 256-битных pair token в локальной SQLite."""

    def __init__(self, db_path, pc_node, identity: Identity, secret_path=None, time_func=time.time):
        self.db_path = Path(db_path)
        self.pc_node = _node(pc_node, "pc_node")
        self.identity = identity
        self.time_func = time_func
        self.secret_path = Path(secret_path) if secret_path is not None else \
            self.db_path.parent / "wifi-pairing.secret"
        self._secret = self._load_secret()

    def _load_secret(self):
        try:
            protected = self.secret_path.read_text(encoding="ascii").strip()
            value = secretstore.unprotect(protected)
            decoded = base64.b64decode(value, validate=True)
            if len(decoded) != 32:
                raise ValueError("pairing HMAC key length")
            return decoded
        except FileNotFoundError:
            pass
        except (ValueError, TypeError):
            raise RuntimeError("Ключ хеширования Wi-Fi недоступен.") from None
        value = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
        if not _atomic_text(self.secret_path, _protected(value), exclusive=True):
            return self._load_secret()
        return base64.b64decode(value)

    def _hash(self, value):
        if not isinstance(value, str) or not value or len(value) > 256:
            return None
        return hmac.new(self._secret, value.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue_qr(self, host, firm_key, extra=None):
        """Сохранить только HMAC нового 128-битного кода, вернуть QR caller'у.

        ``host`` — origin ``https://IP:port``. ``firm_key`` — 32 байта общего ключа;
        он попадает только в возвращаемый QR. ``extra`` допускает только r/a для
        интегратора первичной активации.
        """
        if not isinstance(firm_key, bytes) or len(firm_key) != 32:
            raise ValueError("firm_key должен содержать 32 байта.")
        extra = extra or {}
        if any(key not in ("r", "a") or not isinstance(value, str) for key, value in extra.items()):
            raise ValueError("Дополнительные параметры QR ограничены r/a.")
        parsed = urlsplit(host)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or \
                parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise ValueError("host должен быть HTTPS origin без пути и учётных данных.")
        try:
            parsed.port
        except ValueError:
            raise ValueError("host содержит некорректный порт.") from None
        origin = host.rstrip("/")
        code = secrets.token_hex(16)
        code_hash = self._hash(code)
        now = float(self.time_func())
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO wifi_pair_codes(id,code_hash,expires_at,failures,used,created_at) "
                "VALUES(1,?,?,0,0,?) ON CONFLICT(id) DO UPDATE SET code_hash=excluded.code_hash,"
                "expires_at=excluded.expires_at,failures=0,used=0,created_at=excluded.created_at",
                (code_hash, now + PAIR_TTL, now),
            )
            conn.commit()
        finally:
            conn.close()
        values = [
            ("v", "2"),
            ("k", base64.urlsafe_b64encode(firm_key).decode("ascii").rstrip("=")),
            ("h", origin),
            ("o", code),
            ("fp", self.identity.spki_sha256),
            ("n", self.pc_node),
        ]
        for key, value in extra.items():
            values.append((key, value))
        return "courtmon://pair?" + urlencode(values)

    def pair(self, code, node_id, name):
        author = _node(node_id)
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80 or \
                any(ord(char) < 32 or ord(char) == 127 for char in name):
            _invalid("Имя узла должно содержать от 1 до 80 видимых символов.")
        name = name.strip()
        code_hash = self._hash(code)
        token = secrets.token_urlsafe(32)       # 256 бит; plaintext только в этом ответе
        token_hash = self._hash(token)
        now = float(self.time_func())
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM wifi_pair_codes WHERE id=1").fetchone()
            valid = row is not None and not row["used"] and int(row["failures"]) < PAIR_MAX_FAILURES and \
                float(row["expires_at"]) >= now and code_hash is not None and \
                hmac.compare_digest(row["code_hash"], code_hash)
            if not valid:
                if row is not None and not row["used"] and float(row["expires_at"]) >= now and \
                        int(row["failures"]) < PAIR_MAX_FAILURES:
                    failures = int(row["failures"]) + 1
                    conn.execute("UPDATE wifi_pair_codes SET failures=?,used=? WHERE id=1",
                                 (failures, int(failures >= PAIR_MAX_FAILURES)))
                    conn.commit()
                else:
                    conn.rollback()
                raise WifiError(401, "pair_failed", "Код сопряжения недействителен или истёк.")
            conn.execute("DELETE FROM wifi_pairs WHERE node=?", (author,))
            conn.execute("INSERT INTO wifi_pairs(token_hash,node,name,created_at) VALUES(?,?,?,?)",
                         (token_hash, author, name, now))
            conn.execute("UPDATE wifi_pair_codes SET used=1 WHERE id=1")
            conn.commit()
            return {"pair_token": token, "pc_node": self.pc_node, "protocol": 2}
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _authenticate(self, token):
        digest = self._hash(token)
        if digest is None:
            raise WifiError(401, "auth_required", "Требуется действительный Bearer token.")
        conn = _connect(self.db_path)
        try:
            rows = conn.execute("SELECT node,token_hash FROM wifi_pairs").fetchall()
        finally:
            conn.close()
        matched = None
        for row in rows:
            if hmac.compare_digest(row["token_hash"], digest):
                matched = row["node"]
        if matched is None:
            raise WifiError(401, "auth_required", "Требуется действительный Bearer token.")
        return matched, digest

    @staticmethod
    def _check_binding(conn, author, token_hash):
        row = conn.execute("SELECT token_hash FROM wifi_pairs WHERE node=?", (author,)).fetchone()
        if row is None or not hmac.compare_digest(row["token_hash"], token_hash):
            raise WifiError(401, "auth_required", "Сопряжение отозвано или токен недействителен.")

    def revoke(self, node_id):
        author = _node(node_id)
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("DELETE FROM wifi_pairs WHERE node=?", (author,)).rowcount
            conn.commit()
            return bool(count)
        finally:
            conn.close()

    def revoke_all(self):
        """Отозвать все токены и текущий QR; данные телефона не удаляются."""
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            count = conn.execute("SELECT COUNT(*) FROM wifi_pairs").fetchone()[0]
            conn.execute("DELETE FROM wifi_pairs")
            conn.execute("DELETE FROM wifi_pair_codes")
            conn.commit()
            return count
        finally:
            conn.close()

    def list_pairs(self):
        """Только отображаемые поля: token/hash/code в результат не попадают."""
        conn = _connect(self.db_path)
        try:
            rows = conn.execute("SELECT node,name,created_at FROM wifi_pairs ORDER BY created_at,node").fetchall()
            return [{"node": row["node"], "name": row["name"], "created_at": row["created_at"]}
                    for row in rows]
        finally:
            conn.close()


@dataclass(frozen=True)
class Snapshot:
    data: bytes
    node: str
    seq: int
    sha256: str


class MdnsAdvertiser:
    """Тонкий zeroconf adapter; отсутствие пакета не мешает HTTPS/QR fallback."""

    def __init__(self, node, port, host, zeroconf_loader=None):
        self.node = _node(node)
        self.port = int(port)
        self.host = host
        self.loader = zeroconf_loader
        self.status = "stopped"
        self._zc = self._info = None

    def start(self):
        if self._zc is not None:
            return self.status == "published"
        zc = None
        try:
            if self.loader is not None:
                module = self.loader()
            else:
                try:
                    import zeroconf
                except ImportError:
                    self.status = "unavailable"
                    return False
                module = zeroconf
            address = ipaddress.ip_address(self.host.split("%", 1)[0])
            packed = address.packed
            info = module.ServiceInfo(
                "_courtmon._tcp.local.",
                f"CourtMonitor-{self.node}._courtmon._tcp.local.",
                addresses=[packed],
                port=self.port,
                properties={b"v": b"2", b"node": self.node.encode("ascii"), b"path": b"/"},
            )
            zc = module.Zeroconf(interfaces=[self.host])
            zc.register_service(info)
            self._zc, self._info = zc, info
            self.status = "published"
            return True
        except Exception:
            if zc is not None:
                try:
                    zc.close()
                except Exception:
                    pass
            self.status = "unavailable"
            self._zc = self._info = None
            return False

    def stop(self):
        zc, info = self._zc, self._info
        self._zc = self._info = None
        if zc is not None:
            try:
                zc.unregister_service(info)
            except Exception:
                pass
            try:
                zc.close()
            except Exception:
                pass
        self.status = "stopped"


class _FailureLimiter:
    def __init__(self, maximum=20, window=300, retry_after=60):
        self.maximum = int(maximum)
        self.window = float(window)
        self.retry_after = int(retry_after)
        self._items = defaultdict(deque)
        self._lock = threading.Lock()

    def retry(self, address):
        now = time.monotonic()
        with self._lock:
            items = self._items[address]
            while items and items[0] <= now - self.window:
                items.popleft()
            if len(items) < self.maximum:
                return None
            return max(1, min(self.retry_after, int(items[0] + self.window - now) + 1))

    def failure(self, address):
        now = time.monotonic()
        with self._lock:
            items = self._items[address]
            while items and items[0] <= now - self.window:
                items.popleft()
            items.append(now)

    def success(self, address):
        with self._lock:
            self._items.pop(address, None)


def validate_bind_address(host, allow_lan=False):
    """Loopback по умолчанию; LAN только на явно частном IP, никогда wildcard."""
    if not isinstance(host, str) or not host or host != host.strip():
        raise ValueError("Адрес Wi-Fi должен быть IP-строкой.")
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        raise ValueError("Разрешены только числовые IPv4/IPv6 адреса.") from None
    if address.is_unspecified or address.is_multicast:
        raise ValueError("Wildcard и multicast-адреса запрещены.")
    if address.is_loopback:
        return host
    if not allow_lan:
        raise ValueError("LAN-прослушивание требует allow_lan=True.")
    if not any(address in network for network in PRIVATE_NETWORKS[address.version]):
        raise ValueError("LAN-прослушивание разрешено только на RFC1918/ULA/link-local IP.")
    return host


def windows_firewall_plan(port):
    """Только проверяемый план; функция ничего не запускает и не меняет в системе."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Порт должен быть в диапазоне 1..65535.")
    name = f"CourtMonitor Wi-Fi TCP {port}"
    return {
        "name": name,
        "direction": "Inbound",
        "action": "Allow",
        "protocol": "TCP",
        "local_port": port,
        "profile": "Private",
        "remote_address": "LocalSubnet",
        "powershell": [
            "New-NetFirewallRule", "-DisplayName", name, "-Direction", "Inbound",
            "-Action", "Allow", "-Protocol", "TCP", "-LocalPort", str(port),
            "-Profile", "Private", "-RemoteAddress", "LocalSubnet",
        ],
    }


def _decode_relay_error(error):
    code = error.code or "invalid_entry"
    statuses = {
        "eid_conflict": 409,
        "journal_q_gap": 409,
        "journal_q_replay": 409,
        "command_conflict": 409,
        "idempotency_conflict": 409,
    }
    messages = {
        "eid_conflict": "Тот же eid получен с другим автором, q или содержимым.",
        "journal_q_gap": "Обнаружен пропуск q; пакет не применён.",
        "journal_q_replay": "Повтор q с другим eid отклонён.",
        "command_conflict": "command_id повторён с другим автором или содержимым.",
        "invalid_command": "Нарушена привязка команды или её статус не new.",
        "invalid_entry": "Запись не расшифрована или не прошла проверку v2.",
    }
    raise WifiError(statuses.get(code, 400), code, messages.get(code, "Запись отклонена."))


def _retry_pending_tx(conn, now):
    """Вариант sync._retry_pending внутри уже открытой внешней транзакции."""
    for _round in range(3):
        progress = False
        rows = conn.execute("SELECT id,entry FROM sync_pending ORDER BY id").fetchall()
        if not rows:
            break
        for row in rows:
            try:
                entry = json.loads(row["entry"])
            except (TypeError, ValueError):
                continue
            try:
                sync.apply_entry(conn, entry)
            except sync.Unresolved:
                conn.execute("UPDATE sync_pending SET added=?,first=COALESCE(first,added) WHERE id=?",
                             (now, row["id"]))
                continue
            conn.execute("DELETE FROM sync_pending WHERE id=?", (row["id"],))
            progress = True
        if not progress:
            break


class WifiServer:
    """HTTPS-сервер; создание объекта не открывает порт и не запускает mDNS."""

    def __init__(
        self, db, firm_key=None, snapshot_provider: Callable[[int], object] = lambda after: None,
        host="127.0.0.1", port=0, allow_lan=False, data_dir=None,
        advertiser_factory=MdnsAdvertiser, time_func=time.time,
        max_connections=MAX_CONNECTIONS, read_timeout=READ_TIMEOUT,
        failure_limit=20, failure_window=300,
    ):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            raise RuntimeError("Устаревший Wi-Fi-канал недоступен в коммерческой версии.")
        self.db_path = Path(db.path)
        validate_bind_address(host, allow_lan=allow_lan)
        if not isinstance(firm_key, bytes):
            firm_key = sync.key_of(db)
        if len(firm_key) != 32:
            raise ValueError("Ключ синхронизации Wi-Fi должен содержать 32 байта.")
        self._firm_key = firm_key
        self.snapshot_provider = snapshot_provider
        self.host = host
        self.requested_port = int(port)
        self.allow_lan = bool(allow_lan)
        self.pc_node = sync.node_id(db)
        self.certificates = CertificateStore(data_dir)
        self.identity = self.certificates.load_or_create()
        conn = _connect(self.db_path)
        try:
            install(conn)
        finally:
            conn.close()
        secret_path = Path(data_dir) / "pairing.secret" if data_dir is not None else \
            self.certificates.directory / "pairing.secret"
        self.pairing = Pairing(self.db_path, self.pc_node, self.identity, secret_path, time_func)
        self.time_func = time_func
        self.advertiser_factory = advertiser_factory
        self.advertiser = None
        self._advertiser_failed = False
        self.max_connections = int(max_connections)
        self.read_timeout = float(read_timeout)
        self.limiter = _FailureLimiter(failure_limit, failure_window)
        self._httpd = self._thread = None
        self._lifecycle_lock = threading.RLock()

    @property
    def running(self):
        return self._httpd is not None

    @property
    def port(self):
        return int(self._httpd.server_address[1]) if self._httpd is not None else self.requested_port

    @property
    def base_url(self):
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"https://{host}:{self.port}"

    @property
    def mdns_status(self):
        if self.advertiser is not None:
            return self.advertiser.status
        return "unavailable" if self._advertiser_failed else "stopped"

    def issue_qr(self, firm_key=None, host=None, extra=None):
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            raise RuntimeError("Устаревший Wi-Fi-канал недоступен в коммерческой версии.")
        return self.pairing.issue_qr(
            host or self.base_url, self._firm_key if firm_key is None else firm_key, extra=extra)

    def change_firm_key(self, new_key):
        """Смена ключа в остановленном сервере отзывает все сопряжения и текущий QR."""
        if self.running:
            raise RuntimeError("Сначала остановите Wi-Fi-сервер.")
        if not isinstance(new_key, bytes) or len(new_key) != 32:
            raise ValueError("Ключ синхронизации Wi-Fi должен содержать 32 байта.")
        self.pairing.revoke_all()
        self._firm_key = new_key

    def rotate_certificate(self, host=None, firm_key=None, extra=None):
        """Ротация в остановленном состоянии: новый SPKI, отзыв пар и новый QR."""
        if self.running:
            raise RuntimeError("Сначала остановите Wi-Fi-сервер.")
        identity = self.certificates.rotate()
        self.pairing.revoke_all()
        self.identity = self.pairing.identity = identity
        return self.issue_qr(host=host, firm_key=firm_key, extra=extra)

    def start(self, *, enabled=False, advertise=True):
        """Вернуть False без явного opt-in; при успехе запустить HTTPS и mDNS."""
        if enabled is not True:
            return False
        from . import license as LIC
        if LIC.COMMERCIAL_BUILD:
            raise RuntimeError("Устаревший Wi-Fi-канал недоступен в коммерческой версии.")
        with self._lifecycle_lock:
            if self._httpd is not None:
                return True
            context = self.identity.ssl_context()
            owner = self

            class LimitedServer(ThreadingHTTPServer):
                daemon_threads = True
                block_on_close = False
                request_queue_size = 16
                allow_reuse_address = True

                def process_request(self, request, client_address):
                    if not self._slots.acquire(blocking=False):
                        try:
                            request.close()
                        except OSError:
                            pass
                        return
                    thread = threading.Thread(target=self._tls_request, args=(request, client_address),
                                              name="CourtMonitor-Wifi-Request", daemon=True)
                    thread.start()

                def _tls_request(self, request, client_address):
                    wrapped = None
                    try:
                        request.settimeout(owner.read_timeout)
                        wrapped = context.wrap_socket(request, server_side=True)
                        self.finish_request(wrapped, client_address)
                    except (OSError, ssl.SSLError, TimeoutError):
                        pass
                    except Exception:
                        # Диагностика не выводит Authorization, QR, ciphertext или тело.
                        pass
                    finally:
                        try:
                            self.shutdown_request(wrapped if wrapped is not None else request)
                        except OSError:
                            pass
                        self._slots.release()

                def handle_error(self, request, client_address):
                    return

            if ":" in self.host:
                LimitedServer.address_family = socket.AF_INET6
            httpd = LimitedServer((self.host, self.requested_port), _Handler)
            httpd.owner = self
            httpd._slots = threading.BoundedSemaphore(self.max_connections)
            self._httpd = httpd
            self._thread = threading.Thread(target=httpd.serve_forever, name="CourtMonitor-Wifi", daemon=True)
            self._thread.start()
            self._advertiser_failed = False
            if advertise:
                try:
                    self.advertiser = self.advertiser_factory(self.pc_node, self.port, self.host)
                    self.advertiser.start()
                except Exception:
                    self.advertiser = None
                    self._advertiser_failed = True
            return True

    def stop(self):
        with self._lifecycle_lock:
            advertiser, httpd, thread = self.advertiser, self._httpd, self._thread
            self.advertiser = self._httpd = self._thread = None
            self._advertiser_failed = False
            if advertiser is not None:
                try:
                    advertiser.stop()
                except Exception:
                    pass
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            if thread is not None:
                thread.join(timeout=5)

    def forwarding_batch(self, limit=100):
        """Неизменные sealed entries для gateway; HTTP ACK их не удаляет."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit должен быть в диапазоне 1..1000.")
        conn = _connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT eid,author,q,gid,data,sha256,via_node,packet_id FROM wifi_outbox "
                "WHERE status='pending' ORDER BY received_at,eid LIMIT ?", (limit,)).fetchall()
            return [{"entry_id": row["eid"], "author": row["author"], "q": row["q"],
                     "gid": row["gid"], "data": row["data"], "sha256": row["sha256"],
                     "via_node": row["via_node"], "packet_id": row["packet_id"]} for row in rows]
        finally:
            conn.close()

    def mark_forwarded(self, entry_id):
        entry_id = _uuid(entry_id, "entry_id")
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = conn.execute(
                "UPDATE wifi_outbox SET status='forwarded',forwarded_at=?,attempts=attempts+1,last_error='' "
                "WHERE eid=? AND status IN ('pending','failed')", (float(self.time_func()), entry_id))
            conn.commit()
            return bool(result.rowcount)
        finally:
            conn.close()

    def retry_forwarding(self, entry_id):
        """Вернуть failed sealed entry в очередь без изменения bytes/packet_id."""
        entry_id = _uuid(entry_id, "entry_id")
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = conn.execute(
                "UPDATE wifi_outbox SET status='pending',last_error='' WHERE eid=? AND status='failed'",
                (entry_id,))
            conn.commit()
            return bool(result.rowcount)
        finally:
            conn.close()

    def mark_forwarding_failed(self, entry_id, code="forwarding_failed"):
        entry_id = _uuid(entry_id, "entry_id")
        if not isinstance(code, str) or not ERROR_CODE_RE.fullmatch(code):
            raise ValueError("Код ошибки forwarding имеет некорректный формат.")
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            result = conn.execute(
                "UPDATE wifi_outbox SET status='failed',attempts=attempts+1,last_error=? WHERE eid=?",
                (code, entry_id))
            conn.commit()
            return bool(result.rowcount)
        finally:
            conn.close()

    def _snapshot(self, after):
        try:
            value = self.snapshot_provider(after)
        except Exception:
            raise WifiError(503, "temporarily_unavailable", "Снимок временно недоступен.") from None
        if value is None:
            return None
        try:
            if isinstance(value, Snapshot):
                data, node, seq, digest = value.data, value.node, value.seq, value.sha256
            elif isinstance(value, tuple) and len(value) == 4:
                data, node, seq, digest = value
            else:
                raise ValueError("snapshot shape")
            if not isinstance(data, bytes) or isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
                raise ValueError("snapshot fields")
            if not isinstance(node, str) or not NODE_RE.fullmatch(node) or node != self.pc_node:
                raise ValueError("snapshot node")
            if not isinstance(digest, str) or not HEX256_RE.fullmatch(digest) or \
                    not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
                raise ValueError("snapshot digest")
        except (ValueError, TypeError, AttributeError):
            raise WifiError(503, "temporarily_unavailable", "Снимок имеет некорректный формат.") from None
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise WifiError(413, "payload_too_large", "Снимок превышает 64 MiB.")
        if seq <= after:
            return None
        return data, node, seq, digest

    @staticmethod
    def _idem_hash(kind, author, raw_body):
        return hashlib.sha256(kind.encode("ascii") + b"\0" + author.encode("ascii") + b"\0" + raw_body).hexdigest()

    @staticmethod
    def _previous_request(conn, key, kind, author, request_hash):
        row = conn.execute("SELECT * FROM wifi_requests WHERE idem_key=?", (key,)).fetchone()
        if row is None:
            return None
        if row["kind"] != kind or row["author"] != author or \
                not hmac.compare_digest(row["request_hash"], request_hash):
            raise WifiError(409, "idempotency_conflict",
                            "Ключ идемпотентности уже использован с другим телом или автором.")
        return json.loads(row["response_json"])

    @staticmethod
    def _store_request(conn, key, kind, author, request_hash, response, now):
        conn.execute(
            "INSERT INTO wifi_requests(idem_key,kind,author,request_hash,response_json,created_at) "
            "VALUES(?,?,?,?,?,?)", (key, kind, author, request_hash,
                                    json.dumps(response, ensure_ascii=False, separators=(",", ":")), now))

    def _apply_journal(self, author, token_hash, entries, idem_key, raw_body):
        idem_key = _uuid(idem_key)
        if not isinstance(entries, list) or not entries or len(entries) > MAX_ENTRIES:
            _invalid("entries должен содержать от 1 до 1000 записей.")
        checked = []
        seen = set()
        total = 0
        # Сначала форма и лимиты ВСЕХ записей, затем расшифровка всего пакета,
        # и только после этого единственная транзакция SQLite.
        shaped = []
        for item in entries:
            if not isinstance(item, dict) or set(item) != {"entry_id", "data"}:
                _invalid("Каждая запись должна содержать только entry_id и data.")
            entry_id = _uuid(item.get("entry_id"), "entry_id")
            if entry_id in seen:
                _invalid("entry_id не должен повторяться внутри пакета.")
            seen.add(entry_id)
            data = item.get("data")
            if not isinstance(data, str):
                _invalid("data должна быть sealed ASCII-строкой.")
            digest, size = _digest(data)
            if size > MAX_ENTRY_BYTES:
                _too_large("Строка журнала превышает 1 MiB.")
            total += size
            if total > MAX_BATCH_BYTES:
                _too_large("Пакет журнала превышает 8 MiB.")
            shaped.append((entry_id, data, digest))
        for entry_id, data, digest in shaped:
            try:
                entry = relay_sync._decode_v2(self._firm_key, author, entry_id, data)
            except relay_sync.RelayError as error:
                _decode_relay_error(error)
            checked.append((entry_id, data, digest, entry))
        request_hash = self._idem_hash("journal", author, raw_body)
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            Pairing._check_binding(conn, author, token_hash)
            previous = self._previous_request(conn, idem_key, "journal", author, request_hash)
            if previous is not None:
                conn.commit()
                return previous
            state = relay_sync._cursor_row(conn, CHANNEL, author)
            last_q = int(state["last_q"])
            accepted, duplicates, pending = [], [], []
            now = float(self.time_func())
            sync._set_flag(conn, "applying", 1)
            for entry_id, data, digest, entry in checked:
                q = int(entry["q"])
                old = conn.execute("SELECT * FROM relay_entry_dedup WHERE eid=?", (entry_id,)).fetchone()
                if old is not None and (old["node"] != author or int(old["q"]) != q or
                                        not hmac.compare_digest(old["sha256"], digest)):
                    raise WifiError(409, "eid_conflict", "Тот же eid получен с другим автором, q или содержимым.")
                if q > last_q + 1:
                    raise WifiError(409, "journal_q_gap", "Обнаружен пропуск q; пакет не применён.")
                if old is not None:
                    duplicates.append(entry_id)
                    if q == last_q + 1:
                        last_q = q
                    continue
                if q <= last_q:
                    raise WifiError(409, "journal_q_replay", "Повтор q с другим eid отклонён.")
                try:
                    sync.apply_entry(conn, entry)
                except sync.Unresolved:
                    pending.append(json.dumps(entry, ensure_ascii=False))
                conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES(?,?,?,?)",
                             (entry_id, author, q, digest))
                for table in ("wifi_inbox", "wifi_outbox"):
                    extra = ",status" if table == "wifi_outbox" else ""
                    value = ",'pending'" if table == "wifi_outbox" else ""
                    conn.execute(
                        f"INSERT INTO {table}(eid,author,q,gid,data,sha256,via_node,packet_id,received_at{extra}) "
                        f"VALUES(?,?,?,?,?,?,?,?,?{value})",
                        (entry_id, author, q, entry["g"], data, digest, self.pc_node, idem_key, now),
                    )
                accepted.append(entry_id)
                last_q = q
            if pending:
                conn.executemany("INSERT INTO sync_pending(entry,added,first) VALUES(?,?,?)",
                                 [(raw, now, now) for raw in pending])
            _retry_pending_tx(conn, now)
            # Wi-Fi cursor — локальный author q, не server seq ретранслятора.
            conn.execute("UPDATE relay_cursors SET cursor=?,last_q=? WHERE channel=? AND node_id=?",
                         (last_q, last_q, CHANNEL, author))
            sync._set_flag(conn, "applying", None)
            response = {"accepted": accepted, "duplicates": duplicates}
            self._store_request(conn, idem_key, "journal", author, request_hash, response, now)
            conn.commit()
            return response
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _apply_command(self, author, token_hash, command_id, sealed, idem_key, raw_body):
        if not isinstance(command_id, str) or not relay_sync.COMMAND_RE.fullmatch(command_id):
            _invalid("Некорректный command_id.")
        if idem_key != command_id:
            _invalid("Idempotency-Key команды должен совпадать с command_id.")
        if not isinstance(sealed, str):
            _invalid("entry должна быть sealed ASCII-строкой.")
        digest, size = _digest(sealed)
        if size > MAX_COMMAND_BYTES:
            _too_large("Команда превышает 256 KiB.")
        try:
            decoded_id, decoded_author, data, entry = relay_sync._decode_command(self._firm_key, {
                "command_id": command_id, "author_node": author, "entry": sealed,
            })
        except relay_sync.RelayError as error:
            _decode_relay_error(error)
        request_hash = self._idem_hash("command", author, raw_body)
        conn = _connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            Pairing._check_binding(conn, author, token_hash)
            previous = self._previous_request(conn, idem_key, "command", author, request_hash)
            if previous is not None:
                response = {"command_id": decoded_id, "duplicate": True}
                conn.commit()
                return response
            old = conn.execute("SELECT * FROM relay_command_dedup WHERE command_id=?", (decoded_id,)).fetchone()
            now = float(self.time_func())
            duplicate = old is not None
            if old is not None and (old["author_node"] != decoded_author or
                                    not hmac.compare_digest(old["sha256"], digest)):
                raise WifiError(409, "command_conflict", "command_id повторён с другим автором или содержимым.")
            sync._set_flag(conn, "applying", 1)
            if not duplicate:
                try:
                    sync.apply_entry(conn, entry)
                except sync.Unresolved:
                    conn.execute("INSERT INTO sync_pending(entry,added,first) VALUES(?,?,?)",
                                 (json.dumps(entry, ensure_ascii=False), now, now))
                conn.execute("INSERT INTO relay_command_dedup(command_id,author_node,sha256) VALUES(?,?,?)",
                             (decoded_id, decoded_author, digest))
                state = relay_sync._cursor_row(conn, COMMANDS_CHANNEL, author)
                cursor = int(state["cursor"]) + 1
                conn.execute("UPDATE relay_cursors SET cursor=? WHERE channel=? AND node_id=?",
                             (cursor, COMMANDS_CHANNEL, author))
            _retry_pending_tx(conn, now)
            sync._set_flag(conn, "applying", None)
            response = {"command_id": decoded_id, "duplicate": duplicate}
            self._store_request(conn, idem_key, "command", author, request_hash, response, now)
            conn.commit()
            return response
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CourtMonitor"
    sys_version = ""

    def log_message(self, fmt, *args):
        return                       # путь/Authorization/тело/QR не попадают в access log

    def send_error(self, code, message=None, explain=None):
        error = WifiError(code, "invalid_request" if code < 500 else "internal_error",
                          "Некорректный HTTP-запрос." if code < 500 else "Внутренняя ошибка.")
        self._send_error(error)

    @property
    def owner(self):
        return self.server.owner

    def _send_json(self, status, value, headers=None, close=False):
        raw = _json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        for key, item in (headers or {}).items():
            self.send_header(key, str(item))
        if close:
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _send_error(self, error):
        request_id = uuid.uuid4().hex
        headers = {"Retry-After": error.retry_after} if error.retry_after is not None else None
        try:
            self._send_json(error.status, {
                "code": error.code, "message": error.message, "request_id": request_id,
            }, headers=headers, close=True)
        except (OSError, ssl.SSLError):
            pass

    def _bearer(self):
        values = self.headers.get_all("Authorization") or []
        if len(values) != 1:
            raise WifiError(401, "auth_required", "Требуется действительный Bearer token.")
        value = values[0]
        if not value.startswith("Bearer ") or value.count(" ") != 1:
            raise WifiError(401, "auth_required", "Требуется действительный Bearer token.")
        return self.owner.pairing._authenticate(value[7:])

    def _content_type(self):
        values = self.headers.get_all("Content-Type") or []
        if len(values) != 1:
            raise WifiError(415, "unsupported_media_type", "Требуется Content-Type application/json.")
        parts = [part.strip().lower() for part in values[0].split(";")]
        if parts[0] != "application/json" or len(parts) > 2 or \
                any(part not in ("charset=utf-8", "charset=\"utf-8\"") for part in parts[1:]):
            raise WifiError(415, "unsupported_media_type", "Требуется Content-Type application/json.")

    def _body(self, maximum):
        self._content_type()
        if self.headers.get("Content-Encoding", "identity").lower() != "identity":
            _invalid("Content-Encoding не поддерживается.")
        if self.headers.get("Transfer-Encoding") is not None:
            _invalid("Chunked/Transfer-Encoding не поддерживается.")
        values = self.headers.get_all("Content-Length") or []
        if len(values) != 1 or not values[0].isdigit():
            _invalid("Требуется один корректный Content-Length.")
        length = int(values[0])
        if length > maximum:
            _too_large()
        try:
            raw = self.rfile.read(length)
        except (socket.timeout, TimeoutError):
            raise WifiError(408, "read_timeout", "Превышено время чтения запроса.") from None
        if len(raw) != length:
            _invalid("Тело запроса обрывается раньше Content-Length.")
        return raw

    @staticmethod
    def _no_duplicate_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def _json_body(self, maximum):
        raw = self._body(maximum)
        try:
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=self._no_duplicate_keys,
                               parse_constant=lambda value: (_ for _ in ()).throw(ValueError("non-finite")))
        except (UnicodeDecodeError, ValueError, TypeError):
            _invalid("Тело должно быть корректным UTF-8 JSON.")
        if not isinstance(value, dict):
            _invalid("JSON-тело должно быть объектом.")
        return raw, value

    def _dispatch(self):
        address = self.client_address[0]
        retry = self.owner.limiter.retry(address)
        if retry is not None:
            raise WifiError(429, "rate_limited", "Слишком много неуспешных запросов.", retry)
        parsed = urlsplit(self.path)
        if self.command == "POST" and parsed.path == "/pair" and not parsed.query:
            raw, body = self._json_body(MAX_PAIR_BODY)
            if set(body) != {"code", "node_id", "name"}:
                _invalid("Тело /pair должно содержать только code,node_id,name.")
            result = self.owner.pairing.pair(body.get("code"), body.get("node_id"), body.get("name"))
            self._send_json(200, result)
            return
        if self.command == "GET" and parsed.path == "/snapshot":
            author, _token_hash = self._bearer()       # author аутентифицирован, snapshot только его узлу
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                _invalid("Некорректная query-строка /snapshot.")
            if set(query) != {"after"} or len(query["after"]) != 1 or \
                    not query["after"][0].isdigit():
                _invalid("GET /snapshot требует один неотрицательный параметр after.")
            try:
                after = int(query["after"][0])
            except ValueError:
                _invalid("after имеет некорректный формат.")
            if after > 2 ** 63 - 1:
                _invalid("after слишком велик.")
            value = self.owner._snapshot(after)
            if value is None:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            data, node, seq, digest = value
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-CourtMon-Node", node)
            self.send_header("X-CourtMon-Snapshot-Seq", str(seq))
            self.send_header("X-CourtMon-SHA256", digest)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if self.command == "POST" and parsed.path == "/journal" and not parsed.query:
            author, token_hash = self._bearer()
            raw, body = self._json_body(MAX_JOURNAL_BODY)
            if set(body) != {"entries"}:
                _invalid("Тело /journal должно содержать только entries; base_seq запрещён.")
            values = self.headers.get_all("Idempotency-Key") or []
            if len(values) != 1:
                _invalid("Требуется один Idempotency-Key UUID.")
            response = self.owner._apply_journal(author, token_hash, body["entries"], values[0], raw)
            self._send_json(200, response)
            return
        if self.command == "POST" and parsed.path == "/commands" and not parsed.query:
            author, token_hash = self._bearer()
            raw, body = self._json_body(MAX_COMMAND_BODY)
            if set(body) != {"command_id", "entry"}:
                _invalid("Тело /commands должно содержать только command_id,entry.")
            values = self.headers.get_all("Idempotency-Key") or []
            if len(values) != 1:
                _invalid("Требуется один Idempotency-Key.")
            response = self.owner._apply_command(author, token_hash, body["command_id"], body["entry"], values[0], raw)
            self._send_json(200, response)
            return
        raise WifiError(404, "not_found", "Путь не найден.")

    def _run(self):
        address = self.client_address[0]
        try:
            from . import license as LIC
            if LIC.COMMERCIAL_BUILD:
                raise WifiError(403, "commercial_legacy_disabled",
                                "Устаревший Wi-Fi-канал недоступен.")
            self._dispatch()
        except WifiError as error:
            self.owner.limiter.failure(address)
            self._send_error(error)
        except relay_sync.RelayError as error:
            self.owner.limiter.failure(address)
            try:
                _decode_relay_error(error)
            except WifiError as safe:
                self._send_error(safe)
        except (socket.timeout, TimeoutError):
            self.owner.limiter.failure(address)
            self._send_error(WifiError(408, "read_timeout", "Превышено время чтения запроса."))
        except sqlite3.Error:
            self.owner.limiter.failure(address)
            self._send_error(WifiError(503, "temporarily_unavailable", "Локальная база временно недоступна."))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.owner.limiter.failure(address)
            self._send_error(WifiError(500, "internal_error", "Внутренняя ошибка Wi-Fi-канала."))
        else:
            self.owner.limiter.success(address)

    do_GET = _run
    do_POST = _run
    do_HEAD = _run
    do_PUT = _run
    do_DELETE = _run
    do_PATCH = _run
    do_OPTIONS = _run


__all__ = [
    "CHANNEL", "COMMANDS_CHANNEL", "PAIR_TTL", "PAIR_MAX_FAILURES",
    "MAX_CONNECTIONS", "READ_TIMEOUT", "MAX_SNAPSHOT_BYTES", "MAX_ENTRY_BYTES",
    "MAX_BATCH_BYTES", "MAX_ENTRIES", "MAX_COMMAND_BYTES",
    "WifiError", "Identity", "CertificateStore", "Pairing", "Snapshot",
    "MdnsAdvertiser", "WifiServer", "install", "validate_bind_address",
    "windows_firewall_plan", "SCHEMA",
]
