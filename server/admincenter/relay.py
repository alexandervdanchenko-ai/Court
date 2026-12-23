"""Интернет-ретранслятор CourtMonitor: только зашифрованные объекты, без ключа фирмы.

Подключение (координатор вызывает после создания приложения)::

    from .relay import register_relay
    register_relay(app, store)  # store также доступен как app.config["STORE"]

Blueprint имеет ``url_prefix="/api/sync"``. Для каждого запроса нужны заголовки
``Authorization: Bearer <ключ активации>`` и ``X-CourtMon-Install-Id: <install_id>``;
для PUT/POST дополнительно требуется ``Idempotency-Key``. Тело изменяющих запросов —
JSON. Сервер выводит ``firm_id`` из активированной установки и никогда не принимает его
от клиента. Ошибки имеют вид ``{code,message,request_id}``; 429 содержит Retry-After.

Эндпоинты и поля (docs/sync-channels.md, раздел 2):

* ``PUT /node``: ``{node_id,heartbeat}`` -> ``{node_id,received_at}``. Первый вызов
  привязывает узел к установке; установка и узел имеют взаимно однозначную привязку.
* ``GET /nodes`` -> ``{items:[{node_id,heartbeat,received_at,journal_tail,snapshot_tail}]}``.
* ``POST /snapshot``: Idempotency-Key — UUID ``upload_id``; тело
  ``{node_id,blob_b64,sha256}`` -> 201/200
  ``{upload_id,server_seq,received_at,duplicate}``. ``blob_b64`` содержит точные байты
  ``mobile.pack``; SHA-256 вычисляется по расшифрованному из base64 шифртексту, не по JSON.
* ``GET /snapshot[?node_id=...&after=...]`` -> ``{items:[{node_id,server_seq,upload_id,
  sha256,received_at,blob_b64}]}``. Без node_id возвращается последний снимок каждого
  узла фирмы; after применяется только вместе с node_id к его последнему снимку.
* ``POST /journal``: Idempotency-Key — UUID пакета; тело
  ``{node_id,base_seq,via_node?,entries:[{entry_id,data}]}`` ->
  ``{accepted:[{entry_id,seq}],next_cursor}``. Пакет атомарен. Для новых записей
  base_seq должен равняться текущему seq автора; повторный entry_id возвращается с
  прежним seq, а тот же entry_id с другим шифртекстом отклоняется конфликтом.
* ``GET /journal?node_id=...&after=0&limit=200`` -> ``{entries:[{entry_id,seq,data}],
  next_cursor,has_more}``, записи упорядочены по seq; максимальный limit — 1000.
* ``POST /commands``: Idempotency-Key равен ``command_id``; тело
  ``{node_id,command_id,via_node?,entry}`` -> 201/200
  ``{command_id,seq,duplicate}``. ``entry`` — неизменная строка sync.seal записи
  remote_commands; сервер не извлекает и не проверяет зашифрованные kind/args.
* ``GET /commands?after=0&limit=200`` -> ``{commands:[{command_id,seq,author_node,entry}],
  next_cursor,has_more}`` для фирмы аутентифицированного узла.

``via_node`` разрешает зарегистрированному узлу пересылать неизменённые журнальные
записи/команды другого зарегистрированного автора той же фирмы. Обычная запись разрешена
только от собственного узла. Чужой/несуществующий узел при чтении и gateway-записи даёт
одинаковый 404. Неверные или отозванные учётные данные дают 403, их отсутствие — 401.

Лимиты по умолчанию: запрос 96 МиБ, снимок 64 МиБ, журнальная строка 1 МиБ, heartbeat
16 КиБ, команда 256 КиБ, пакет журнала 1000 строк/8 МиБ, 120 запросов и 64 МиБ в минуту
на install_id, хранилище 2 ГиБ на фирму. Их можно уменьшить через app.config:
``SYNC_MAX_BODY_BYTES``, ``SYNC_MAX_SNAPSHOT_BYTES``, ``SYNC_MAX_JOURNAL_ENTRY_BYTES``,
``SYNC_MAX_HEARTBEAT_BYTES``, ``SYNC_MAX_COMMAND_BYTES``, ``SYNC_MAX_JOURNAL_BATCH_BYTES``,
``SYNC_RATE_REQUESTS``, ``SYNC_RATE_BYTES``, ``SYNC_FIRM_QUOTA_BYTES``. In-memory лимитер
намеренно простой; для нескольких процессов нужен общий внешний лимитер.

Хранятся последние ``SYNC_SNAPSHOTS_KEEP`` (3) снимков узла; более старые помечаются при
замене и удаляются спустя ``SYNC_SNAPSHOT_GRACE_SECONDS`` (86400) при последующей записи.
Последний снимок никогда не удаляется. Журналы и команды автоматически не удаляются: для
их очистки сначала нужен протокол подтверждения курсоров всеми полными узлами фирмы.
"""
import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException

MIB = 1024 * 1024
MAX_BODY_BYTES = 96 * MIB
MAX_SNAPSHOT_BYTES = 64 * MIB
MAX_JOURNAL_ENTRY_BYTES = MIB
MAX_HEARTBEAT_BYTES = 16 * 1024
MAX_COMMAND_BYTES = 256 * 1024
MAX_JOURNAL_BATCH_BYTES = 8 * MIB
MAX_JOURNAL_ENTRIES = 1000
RATE_REQUESTS = 120
RATE_BYTES = 64 * MIB
FIRM_QUOTA_BYTES = 2 * 1024 * MIB
SNAPSHOTS_KEEP = 3
SNAPSHOT_GRACE_SECONDS = 24 * 60 * 60

NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}\Z")
COMMAND_RE = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
_DB_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_nodes (
    firm_id       INTEGER NOT NULL,
    install_id    TEXT NOT NULL UNIQUE,
    node_id       TEXT NOT NULL,
    heartbeat     TEXT NOT NULL,
    heartbeat_size INTEGER NOT NULL,
    received_at   TEXT NOT NULL,
    PRIMARY KEY (firm_id, node_id)
);
CREATE TABLE IF NOT EXISTS sync_snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id       INTEGER NOT NULL,
    node_id       TEXT NOT NULL,
    server_seq    INTEGER NOT NULL,
    upload_id     TEXT NOT NULL,
    blob          BLOB NOT NULL,
    sha256        TEXT NOT NULL,
    size          INTEGER NOT NULL,
    received_at   TEXT NOT NULL,
    replaced_at   TEXT,
    UNIQUE (firm_id, node_id, upload_id),
    UNIQUE (firm_id, node_id, server_seq)
);
CREATE INDEX IF NOT EXISTS idx_sync_snapshots_latest
    ON sync_snapshots(firm_id, node_id, server_seq DESC);
CREATE TABLE IF NOT EXISTS sync_journals (
    firm_id       INTEGER NOT NULL,
    node_id       TEXT NOT NULL,
    via_node      TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    entry_id      TEXT NOT NULL,
    data          TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    size          INTEGER NOT NULL,
    received_at   TEXT NOT NULL,
    UNIQUE (firm_id, node_id, entry_id),
    UNIQUE (firm_id, node_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_sync_journals_cursor
    ON sync_journals(firm_id, node_id, seq);
CREATE TABLE IF NOT EXISTS sync_commands (
    firm_id       INTEGER NOT NULL,
    seq           INTEGER NOT NULL,
    command_id    TEXT NOT NULL,
    author_node   TEXT NOT NULL,
    via_node      TEXT NOT NULL,
    entry         TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    size          INTEGER NOT NULL,
    received_at   TEXT NOT NULL,
    UNIQUE (firm_id, command_id),
    UNIQUE (firm_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_sync_commands_cursor
    ON sync_commands(firm_id, seq);
CREATE TABLE IF NOT EXISTS sync_counters (
    firm_id       INTEGER NOT NULL,
    node_id       TEXT NOT NULL,
    kind          TEXT NOT NULL,
    value         INTEGER NOT NULL,
    PRIMARY KEY (firm_id, node_id, kind)
);
CREATE TABLE IF NOT EXISTS sync_requests (
    firm_id       INTEGER NOT NULL,
    install_id    TEXT NOT NULL,
    idem_key      TEXT NOT NULL,
    request_hash  TEXT NOT NULL,
    response_json TEXT NOT NULL,
    status_code   INTEGER NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (firm_id, install_id, idem_key)
);
CREATE TABLE IF NOT EXISTS sync_gateway_nodes (
    firm_id            INTEGER NOT NULL,
    node_id            TEXT NOT NULL,
    gateway_install_id TEXT NOT NULL,
    gateway_node_id    TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    PRIMARY KEY (firm_id, node_id)
);
"""

bp = Blueprint("courtmon_relay", __name__)


class RelayApiError(Exception):
    """Ожидаемый отказ API без включения тела запроса или секретов в сообщение."""

    def __init__(self, status, code, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after


class _RateLimiter:
    """Скользящее минутное окно по install_id; состояние принадлежит одному app."""

    def __init__(self):
        self._items = {}
        self._lock = threading.Lock()

    def check(self, install_id, size, max_requests, max_bytes):
        if max_requests <= 0 or max_bytes <= 0:
            return
        now = time.monotonic()
        with self._lock:
            entries = self._items.setdefault(install_id, deque())
            while entries and now - entries[0][0] >= 60.0:
                entries.popleft()
            used_bytes = sum(item[1] for item in entries)
            if len(entries) >= max_requests or used_bytes + size > max_bytes:
                retry = max(1, math.ceil(60.0 - (now - entries[0][0]))) if entries else 60
                raise RelayApiError(429, "rate_limited", "Превышен лимит запросов синхронизации.", retry)
            entries.append((now, size))
            if not entries:
                self._items.pop(install_id, None)


def _utcnow():
    return datetime.now(timezone.utc)


def _iso(dt=None):
    return (dt or _utcnow()).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def init_db(conn):
    """Создать только таблицы ретранслятора; безопасно вызывать повторно."""
    conn.executescript(SCHEMA)
    conn.commit()


def register_relay(app, store):
    """Зарегистрировать Blueprint и инициализировать таблицы на ``store.conn``."""
    app.config["STORE"] = store
    app.config.setdefault("SYNC_RATE_LIMITER", _RateLimiter())
    init_db(store.conn)
    if bp.name not in app.blueprints:
        app.register_blueprint(bp, url_prefix="/api/sync")
    return bp


@bp.before_request
def _request_id():
    g.relay_request_id = uuid.uuid4().hex


@bp.after_request
def no_cache(response):
    response.headers["Cache-Control"]="no-store"
    return response


@bp.errorhandler(RelayApiError)
def _api_error(exc):
    response = jsonify({
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(g, "relay_request_id", uuid.uuid4().hex),
    })
    response.status_code = exc.status
    if exc.retry_after is not None:
        response.headers["Retry-After"] = str(exc.retry_after)
    return response


@bp.errorhandler(HTTPException)
def _http_error(exc):
    code = {
        400: "invalid_request", 401: "auth_required", 403: "access_denied",
        404: "not_found", 405: "invalid_request", 413: "payload_too_large",
        415: "unsupported_media_type", 429: "rate_limited",
    }.get(exc.code, "temporarily_unavailable" if (exc.code or 500) >= 500 else "invalid_request")
    return _api_error(RelayApiError(exc.code or 500, code, exc.description))


@bp.errorhandler(Exception)
def _unexpected_error(exc):
    # Не записываем traceback: в объекте исключения драйвера могут оказаться фрагменты SQL/данных.
    if isinstance(exc, (RelayApiError, HTTPException)):
        raise exc
    return _api_error(RelayApiError(503, "temporarily_unavailable",
                                    "Служба синхронизации временно недоступна."))


def _config(name, default):
    return current_app.config.get(name, default)


def _invalid(message="Некорректный запрос синхронизации."):
    raise RelayApiError(400, "invalid_request", message)


def _node_id(value):
    if not isinstance(value, str) or not NODE_RE.fullmatch(value):
        _invalid("Некорректный идентификатор узла.")
    return value


def _uuid(value, field):
    if not isinstance(value, str):
        _invalid(f"Поле {field} должно быть UUID.")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        _invalid(f"Поле {field} должно быть UUID.")
    if str(parsed).casefold() != value.casefold():
        _invalid(f"Поле {field} должно быть UUID с дефисами.")
    # Сохраняем исходную строку, включая регистр UUID, полученный от iOS.
    return value


def _nonnegative_int(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        _invalid(f"Поле {field} должно быть неотрицательным целым числом.")
    return value


def _query_int(name, default, maximum=None):
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        _invalid(f"Параметр {name} должен быть целым числом.")
    if value < 0 or (name == "limit" and value == 0) or (maximum is not None and value > maximum):
        _invalid(f"Некорректное значение параметра {name}.")
    return value


def _json_body(personal=False):
    if not request.is_json:
        raise RelayApiError(415, "unsupported_media_type", "Ожидалось тело application/json.")
    limit = int(_config("SYNC_MAX_BODY_BYTES", MAX_BODY_BYTES))
    if personal:
        limit=min(limit,6*MIB)
        request.max_content_length=limit
    if request.content_length is not None and request.content_length > limit:
        raise RelayApiError(413, "payload_too_large", "Превышен максимальный размер запроса.")
    raw = request.get_data(cache=True)
    if len(raw) > limit:
        raise RelayApiError(413, "payload_too_large", "Превышен максимальный размер запроса.")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        _invalid("Ожидался JSON-объект.")
    return data, len(raw)


def _authenticate():
    header = request.headers.get("Authorization", "")
    install_id = request.headers.get("X-CourtMon-Install-Id", "").strip()
    if not header.startswith("Bearer ") or not header[7:].strip() or not install_id:
        raise RelayApiError(401, "auth_required", "Требуются ключ активации и install_id.")
    key = header[7:].strip()
    store = current_app.config["STORE"]
    if key.startswith("ps1_"):
        from .personal_relay import TOKEN_RE,digest
        if not _config("PERSONAL_RELAY_ENABLED",False) or not TOKEN_RE.fullmatch(key):
            raise RelayApiError(403,"access_denied","Синхронизация не авторизована.")
        service=current_app.config["PERSONAL_RELAY"]
        try:
            context=service.authorize(digest(key),install_id,request.method,request.path)
        except PermissionError:
            raise RelayApiError(403,"access_denied","Синхронизация не авторизована.") from None
        return dict(context,store=store,conn=store.conn)
    inst = store.installation(install_id)
    kinfo = store.key_firm(key)
    if not inst or not kinfo or kinfo["firm_id"] != inst["firm_id"]:
        raise RelayApiError(403, "access_denied", "Установка не активирована или ключ не соответствует ей.")
    firm = store.firm(inst["firm_id"])
    if not firm:
        raise RelayApiError(403, "access_denied", "Доступ для установки запрещён.")
    if firm.get("status") != "active":
        raise RelayApiError(403, "license_locked", "Подписка фирмы заблокирована.")
    store.touch_installation(install_id)
    return {"store": store, "conn": store.conn, "install_id": install_id,
            "firm_id": inst["firm_id"], "key": key}


def _rate(ctx, size):
    limiter = _config("SYNC_RATE_LIMITER", None)
    if limiter is not None:
        limiter.check(ctx["install_id"], size,
                      int(_config("SYNC_RATE_REQUESTS", RATE_REQUESTS)),
                      int(_config("SYNC_RATE_BYTES", RATE_BYTES)))


def _read_context():
    ctx = _authenticate()
    _rate(ctx, 0)
    return ctx


def _write_context():
    ctx = _authenticate()
    body, size = _json_body(personal=bool(ctx.get("personal_scope")))
    _rate(ctx, size)
    return ctx, body


def _own_node(ctx):
    row = ctx["conn"].execute(
        "SELECT node_id FROM sync_nodes WHERE firm_id=? AND install_id=?",
        (ctx["firm_id"], ctx["install_id"])).fetchone()
    if not row:
        raise RelayApiError(403, "access_denied", "Сначала зарегистрируйте узел через PUT /api/sync/node.")
    return row[0]


def _author(ctx, body, gateway=False):
    own = _own_node(ctx)
    node_id = _node_id(body.get("node_id"))
    via = body.get("via_node")
    if via is None:
        if node_id != own:
            raise RelayApiError(403, "access_denied", "Установка может писать только от своего узла.")
        return node_id, own
    if not gateway:
        raise RelayApiError(403, "access_denied", "Пересылка снимков от другого узла не поддерживается.")
    via = _node_id(via)
    if via != own:
        raise RelayApiError(403, "access_denied", "via_node должен быть узлом аутентифицированной установки.")
    row = ctx["conn"].execute("SELECT 1 FROM sync_nodes WHERE firm_id=? AND node_id=?",
                              (ctx["firm_id"], node_id)).fetchone()
    if not row:
        # Wi-Fi-only телефон ещё не имеет activation install_id. Только явный
        # paired_gateway от уже зарегистрированного ПК создаёт авторский alias;
        # обычный relay-запрос по-прежнему получает одинаковый 404.
        alias = ctx["conn"].execute(
            "SELECT * FROM sync_gateway_nodes WHERE firm_id=? AND node_id=?",
            (ctx["firm_id"], node_id)).fetchone()
        if alias is not None and (alias["gateway_install_id"] != ctx["install_id"] or
                                  alias["gateway_node_id"] != own):
            raise RelayApiError(403, "access_denied", "Автор закреплён за другим Wi-Fi-gateway.")
        if alias is None and body.get("paired_gateway") is not True:
            raise RelayApiError(404, "not_found", "Узел не найден.")
    return node_id, via


def _ensure_gateway_alias(ctx, node_id, via, body):
    """Создать alias внутри общей транзакции первого accepted пакета, не раньше."""
    if body.get("paired_gateway") is not True:
        return
    conn = ctx["conn"]
    if conn.execute("SELECT 1 FROM sync_nodes WHERE firm_id=? AND node_id=?",
                    (ctx["firm_id"], node_id)).fetchone():
        return
    alias = conn.execute("SELECT * FROM sync_gateway_nodes WHERE firm_id=? AND node_id=?",
                         (ctx["firm_id"], node_id)).fetchone()
    if alias is not None:
        if alias["gateway_install_id"] != ctx["install_id"] or alias["gateway_node_id"] != via:
            raise RelayApiError(403, "access_denied", "Автор закреплён за другом Wi-Fi-gateway.")
        return
    conn.execute(
        "INSERT INTO sync_gateway_nodes(firm_id,node_id,gateway_install_id,gateway_node_id,created_at) "
        "VALUES(?,?,?,?,?)", (ctx["firm_id"], node_id, ctx["install_id"], via, _iso()))


def _readable_node(ctx, node_id):
    _own_node(ctx)
    _node_id(node_id)
    row = ctx["conn"].execute(
        "SELECT 1 FROM sync_nodes WHERE firm_id=? AND node_id=? "
        "UNION SELECT 1 FROM sync_gateway_nodes WHERE firm_id=? AND node_id=?",
        (ctx["firm_id"], node_id, ctx["firm_id"], node_id)).fetchone()
    if not row:
        raise RelayApiError(404, "not_found", "Узел не найден.")


def _idem_key(require_uuid=False):
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key or len(key) > 200:
        _invalid("Для изменяющего запроса нужен корректный Idempotency-Key.")
    return _uuid(key, "Idempotency-Key") if require_uuid else key


def _request_hash(body):
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(request.method.encode() + b"\n" + request.path.encode() +
                          b"\n" + canonical).hexdigest()


def _mutate(ctx, body, key, operation, mark_duplicate=False):
    """Выполнить операцию и запись ключа идемпотентности в одной транзакции."""
    conn = ctx["conn"]
    digest = _request_hash(body)
    with _DB_LOCK:
        try:
            conn.execute("BEGIN IMMEDIATE")
            if ctx.get("personal_scope"):
                try:
                    current=current_app.config["PERSONAL_RELAY"].authorize(
                        ctx["token_hash"],ctx["device_id"],request.method,request.path)
                    if any(current[k]!=ctx[k] for k in current):
                        raise PermissionError()
                except PermissionError:
                    raise RelayApiError(403,"access_denied","Синхронизация не авторизована.") from None
            previous = conn.execute(
                "SELECT * FROM sync_requests WHERE firm_id=? AND install_id=? AND idem_key=?",
                (ctx["firm_id"], ctx["install_id"], key)).fetchone()
            if previous:
                if not hmac.compare_digest(previous["request_hash"], digest):
                    conn.rollback()
                    raise RelayApiError(409, "idempotency_conflict",
                                        "Ключ идемпотентности уже использован с другим телом.")
                payload = json.loads(previous["response_json"])
                status = previous["status_code"]
                conn.rollback()
                if mark_duplicate:
                    payload["duplicate"] = True
                    status = 200
                return jsonify(payload), status
            payload, status = operation(conn)
            conn.execute(
                "INSERT INTO sync_requests(firm_id,install_id,idem_key,request_hash,response_json,status_code,created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (ctx["firm_id"], ctx["install_id"], key, digest,
                 json.dumps(payload, ensure_ascii=False, separators=(",", ":")), status, _iso()))
            conn.commit()
            return jsonify(payload), status
        except RelayApiError:
            if conn.in_transaction:
                conn.rollback()
            raise
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise RelayApiError(503, "temporarily_unavailable",
                                "Хранилище синхронизации временно недоступно.") from exc


def _next_seq(conn, firm_id, node_id, kind):
    conn.execute(
        "INSERT INTO sync_counters(firm_id,node_id,kind,value) VALUES (?,?,?,1) "
        "ON CONFLICT(firm_id,node_id,kind) DO UPDATE SET value=value+1",
        (firm_id, node_id, kind))
    return conn.execute(
        "SELECT value FROM sync_counters WHERE firm_id=? AND node_id=? AND kind=?",
        (firm_id, node_id, kind)).fetchone()[0]


def _current_seq(conn, firm_id, node_id, kind):
    row = conn.execute("SELECT value FROM sync_counters WHERE firm_id=? AND node_id=? AND kind=?",
                       (firm_id, node_id, kind)).fetchone()
    return row[0] if row else 0


def _sealed(value, field, limit):
    """Проверить контейнер sync.seal, не расшифровывая его; вернуть текст, sha и размер."""
    if not isinstance(value, str) or not value or "\n" in value or "\r" in value:
        _invalid(f"Поле {field} должно содержать одну строку зашифрованной записи.")
    if len(value) > 4 * ((limit + 2) // 3) + 4:
        raise RelayApiError(413, "payload_too_large", f"Превышен размер {field}.")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error):
        _invalid(f"Поле {field} содержит некорректный base64.")
    if not raw:
        _invalid(f"Поле {field} не должно быть пустым.")
    if len(raw) > limit:
        raise RelayApiError(413, "payload_too_large", f"Превышен размер {field}.")
    return value, hashlib.sha256(raw).hexdigest(), len(raw)


def _ensure_quota(conn, firm_id, additional):
    quota = int(_config("SYNC_FIRM_QUOTA_BYTES", FIRM_QUOTA_BYTES))
    used = 0
    for table, column in (("sync_nodes", "heartbeat_size"), ("sync_snapshots", "size"),
                          ("sync_journals", "size"), ("sync_commands", "size")):
        used += conn.execute(f"SELECT COALESCE(SUM({column}),0) FROM {table} WHERE firm_id=?",
                             (firm_id,)).fetchone()[0]
    if used + max(0, additional) > quota:
        raise RelayApiError(507, "storage_quota_exceeded",
                            "Исчерпана квота хранилища фирмы; обратитесь к администратору.")


def _prune_node_snapshots(conn, firm_id, node_id, now=None):
    now = now or _utcnow()
    keep = max(1, int(_config("SYNC_SNAPSHOTS_KEEP", SNAPSHOTS_KEEP)))
    grace = max(0, int(_config("SYNC_SNAPSHOT_GRACE_SECONDS", SNAPSHOT_GRACE_SECONDS)))
    rows = conn.execute(
        "SELECT id,replaced_at FROM sync_snapshots WHERE firm_id=? AND node_id=? "
        "ORDER BY server_seq DESC", (firm_id, node_id)).fetchall()
    removed = 0
    for index, row in enumerate(rows):
        if index < keep:
            if row["replaced_at"] is not None:
                conn.execute("UPDATE sync_snapshots SET replaced_at=NULL WHERE id=?", (row["id"],))
            continue
        replaced_at = row["replaced_at"]
        if not replaced_at:
            replaced_at = _iso(now)
            conn.execute("UPDATE sync_snapshots SET replaced_at=? WHERE id=?", (replaced_at, row["id"]))
        try:
            replaced_dt = datetime.fromisoformat(replaced_at.replace("Z", "+00:00"))
        except ValueError:
            replaced_dt = now
        if replaced_dt <= now - timedelta(seconds=grace):
            conn.execute("DELETE FROM sync_snapshots WHERE id=?", (row["id"],))
            removed += 1
    return removed


def prune_snapshots(conn, keep=None, grace_seconds=None):
    """Очистить заменённые снимки; параметры позволяют запускать обслуживание вне запроса."""
    if keep is not None:
        current_app.config["SYNC_SNAPSHOTS_KEEP"] = keep
    if grace_seconds is not None:
        current_app.config["SYNC_SNAPSHOT_GRACE_SECONDS"] = grace_seconds
    nodes = conn.execute("SELECT DISTINCT firm_id,node_id FROM sync_snapshots").fetchall()
    return sum(_prune_node_snapshots(conn, row["firm_id"], row["node_id"]) for row in nodes)


@bp.put("/node")
def put_node():
    ctx, body = _write_context()
    node_id = _node_id(body.get("node_id"))
    if ctx.get("personal_scope") and node_id!=ctx["bound_node"]:
        raise RelayApiError(403,"access_denied","Недопустимый узел.")
    heartbeat, _digest, size = _sealed(body.get("heartbeat"), "heartbeat",
                                      int(_config("SYNC_MAX_HEARTBEAT_BYTES", MAX_HEARTBEAT_BYTES)))
    key = _idem_key()

    def operation(conn):
        node = conn.execute("SELECT * FROM sync_nodes WHERE firm_id=? AND node_id=?",
                            (ctx["firm_id"], node_id)).fetchone()
        own = conn.execute("SELECT * FROM sync_nodes WHERE firm_id=? AND install_id=?",
                           (ctx["firm_id"], ctx["install_id"])).fetchone()
        if (node and node["install_id"] != ctx["install_id"]) or (own and own["node_id"] != node_id):
            raise RelayApiError(409, "node_binding_conflict",
                                "Узел уже привязан к другой установке или установка имеет другой узел.")
        old_size = own["heartbeat_size"] if own else 0
        _ensure_quota(conn, ctx["firm_id"], size - old_size)
        received = _iso()
        conn.execute(
            "INSERT INTO sync_nodes(firm_id,install_id,node_id,heartbeat,heartbeat_size,received_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(firm_id,node_id) DO UPDATE SET "
            "heartbeat=excluded.heartbeat,heartbeat_size=excluded.heartbeat_size,received_at=excluded.received_at",
            (ctx["firm_id"], ctx["install_id"], node_id, heartbeat, size, received))
        # Первый интернет-вход телефона превращает Wi-Fi alias в обычный узел.
        # Журнал и server seq сохраняются: это тот же автор, а не новый identity.
        conn.execute("DELETE FROM sync_gateway_nodes WHERE firm_id=? AND node_id=?",
                     (ctx["firm_id"], node_id))
        return {"node_id": node_id, "received_at": received}, 200

    return _mutate(ctx, body, key, operation)


@bp.get("/nodes")
def get_nodes():
    ctx = _read_context()
    _own_node(ctx)
    rows = ctx["conn"].execute(
        "SELECT n.node_id,n.heartbeat,n.received_at,"
        "COALESCE((SELECT MAX(j.seq) FROM sync_journals j WHERE j.firm_id=n.firm_id AND j.node_id=n.node_id),0) journal_tail,"
        "COALESCE((SELECT MAX(s.server_seq) FROM sync_snapshots s WHERE s.firm_id=n.firm_id AND s.node_id=n.node_id),0) snapshot_tail "
        "FROM sync_nodes n WHERE n.firm_id=? "
        "UNION ALL "
        "SELECT a.node_id,'' heartbeat,a.created_at received_at,"
        "COALESCE((SELECT MAX(j.seq) FROM sync_journals j WHERE j.firm_id=a.firm_id AND j.node_id=a.node_id),0),"
        "COALESCE((SELECT MAX(s.server_seq) FROM sync_snapshots s WHERE s.firm_id=a.firm_id AND s.node_id=a.node_id),0) "
        "FROM sync_gateway_nodes a WHERE a.firm_id=? "
        "AND NOT EXISTS (SELECT 1 FROM sync_nodes n WHERE n.firm_id=a.firm_id AND n.node_id=a.node_id) "
        "ORDER BY node_id", (ctx["firm_id"], ctx["firm_id"])).fetchall()
    return jsonify({"items": [dict(row) for row in rows]})


@bp.post("/snapshot")
def post_snapshot():
    ctx, body = _write_context()
    node_id, _via = _author(ctx, body)
    if ctx.get("personal_scope") and node_id!=ctx["bound_node"]:
        raise RelayApiError(403,"access_denied","Недопустимый узел.")
    upload_id = _idem_key(require_uuid=True)
    encoded = body.get("blob_b64")
    if not isinstance(encoded, str) or not encoded:
        _invalid("Поле blob_b64 должно содержать зашифрованный снимок в base64.")
    limit = int(_config("SYNC_MAX_SNAPSHOT_BYTES", MAX_SNAPSHOT_BYTES))
    if ctx.get("personal_scope")=="desktop_publish":
        limit=min(limit,4*MIB+28)
    if len(encoded) > 4 * ((limit + 2) // 3) + 4:
        raise RelayApiError(413, "payload_too_large", "Превышен максимальный размер снимка.")
    try:
        blob = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error):
        _invalid("Поле blob_b64 содержит некорректный base64.")
    if not blob:
        _invalid("Снимок не должен быть пустым.")
    if len(blob) > limit:
        raise RelayApiError(413, "payload_too_large", "Превышен максимальный размер снимка.")
    supplied_sha = body.get("sha256")
    if not isinstance(supplied_sha, str) or not SHA256_RE.fullmatch(supplied_sha):
        _invalid("Поле sha256 должно содержать 64 шестнадцатеричных символа.")
    digest = hashlib.sha256(blob).hexdigest()
    if not hmac.compare_digest(digest, supplied_sha.lower()):
        _invalid("SHA-256 не соответствует байтам снимка.")

    def operation(conn):
        existing = conn.execute(
            "SELECT * FROM sync_snapshots WHERE firm_id=? AND node_id=? AND upload_id=?",
            (ctx["firm_id"], node_id, upload_id)).fetchone()
        if existing:
            if existing["sha256"] != digest:
                raise RelayApiError(409, "idempotency_conflict",
                                    "upload_id уже использован с другим снимком.")
            return {"upload_id": upload_id, "server_seq": existing["server_seq"],
                    "received_at": existing["received_at"], "duplicate": True}, 200
        _ensure_quota(conn, ctx["firm_id"], len(blob))
        seq = _next_seq(conn, ctx["firm_id"], node_id, "snapshot")
        received = _iso()
        conn.execute(
            "INSERT INTO sync_snapshots(firm_id,node_id,server_seq,upload_id,blob,sha256,size,received_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (ctx["firm_id"], node_id, seq, upload_id, sqlite3.Binary(blob), digest, len(blob), received))
        _prune_node_snapshots(conn, ctx["firm_id"], node_id)
        return {"upload_id": upload_id, "server_seq": seq,
                "received_at": received, "duplicate": False}, 201

    return _mutate(ctx, body, upload_id, operation, mark_duplicate=True)


def _snapshot_item(row):
    return {"node_id": row["node_id"], "server_seq": row["server_seq"],
            "upload_id": row["upload_id"], "sha256": row["sha256"],
            "received_at": row["received_at"],
            "blob_b64": base64.b64encode(row["blob"]).decode("ascii")}


@bp.get("/snapshot")
def get_snapshot():
    ctx = _read_context()
    node_id = request.args.get("node_id")
    after = _query_int("after", 0)
    if ctx.get("personal_scope")=="mobile_read":
        if node_id not in (None,ctx["bound_node"]):
            raise RelayApiError(404,"not_found","Узел не найден.")
        rows=ctx["conn"].execute(
            "SELECT * FROM sync_snapshots WHERE firm_id=? AND node_id=? ORDER BY server_seq DESC LIMIT 1",
            (ctx["firm_id"],ctx["bound_node"])).fetchall()
        # Recheck after the read, before returning authorization status; a
        # concurrent account revoke must not be reported as a successful refresh.
        try:
            current=current_app.config["PERSONAL_RELAY"].authorize(
                ctx["token_hash"],ctx["device_id"],request.method,request.path)
            if any(current[k]!=ctx[k] for k in ("firm_id","bound_node","personal_scope","token_hash")):
                raise PermissionError()
        except PermissionError:
            raise RelayApiError(403,"access_denied","Синхронизация не авторизована.") from None
        return jsonify({"items":[_snapshot_item(row) for row in rows if row["server_seq"]>after],
                        "access":current["access"]})
    if node_id is None:
        if "after" in request.args:
            _invalid("Параметр after требует node_id.")
        _own_node(ctx)
        rows = ctx["conn"].execute(
            "SELECT s.* FROM sync_snapshots s JOIN ("
            "SELECT node_id,MAX(server_seq) max_seq FROM sync_snapshots WHERE firm_id=? GROUP BY node_id"
            ") latest ON latest.node_id=s.node_id AND latest.max_seq=s.server_seq "
            "WHERE s.firm_id=? ORDER BY s.node_id", (ctx["firm_id"], ctx["firm_id"])).fetchall()
    else:
        _readable_node(ctx, node_id)
        rows = ctx["conn"].execute(
            "SELECT * FROM sync_snapshots WHERE firm_id=? AND node_id=? ORDER BY server_seq DESC LIMIT 1",
            (ctx["firm_id"], node_id)).fetchall()
        if rows and rows[0]["server_seq"] <= after:
            rows = []
    return jsonify({"items": [_snapshot_item(row) for row in rows]})


@bp.post("/journal")
def post_journal():
    ctx, body = _write_context()
    node_id, via = _author(ctx, body, gateway=True)
    packet_id = _idem_key(require_uuid=True)
    base_seq = _nonnegative_int(body.get("base_seq"), "base_seq")
    entries = body.get("entries")
    if not isinstance(entries, list) or not entries or len(entries) > MAX_JOURNAL_ENTRIES:
        _invalid("entries должен содержать от 1 до 1000 записей.")
    checked = []
    seen = set()
    total = 0
    entry_limit = int(_config("SYNC_MAX_JOURNAL_ENTRY_BYTES", MAX_JOURNAL_ENTRY_BYTES))
    for item in entries:
        if not isinstance(item, dict):
            _invalid("Каждая запись entries должна быть объектом.")
        entry_id = _uuid(item.get("entry_id"), "entry_id")
        if entry_id in seen:
            _invalid("entry_id не должен повторяться внутри пакета.")
        seen.add(entry_id)
        data, digest, size = _sealed(item.get("data"), "data", entry_limit)
        total += size
        if total > int(_config("SYNC_MAX_JOURNAL_BATCH_BYTES", MAX_JOURNAL_BATCH_BYTES)):
            raise RelayApiError(413, "payload_too_large", "Превышен суммарный размер пакета журнала.")
        checked.append((entry_id, data, digest, size))

    def operation(conn):
        _ensure_gateway_alias(ctx, node_id, via, body)
        existing = {}
        for entry_id, _data, _digest, _size in checked:
            row = conn.execute(
                "SELECT * FROM sync_journals WHERE firm_id=? AND node_id=? AND entry_id=?",
                (ctx["firm_id"], node_id, entry_id)).fetchone()
            if row:
                existing[entry_id] = row
        new_entries = [item for item in checked if item[0] not in existing]
        current = _current_seq(conn, ctx["firm_id"], node_id, "journal")
        if new_entries and base_seq != current:
            raise RelayApiError(409, "journal_base_mismatch",
                                "base_seq не совпадает с текущим концом журнала автора.")
        for entry_id, _data, digest, _size in checked:
            row = existing.get(entry_id)
            if row and row["sha256"] != digest:
                raise RelayApiError(409, "idempotency_conflict",
                                    "entry_id уже использован с другим шифртекстом.")
        _ensure_quota(conn, ctx["firm_id"], sum(item[3] for item in new_entries))
        accepted = []
        received = _iso()
        for entry_id, data, digest, size in checked:
            row = existing.get(entry_id)
            if row:
                accepted.append({"entry_id": entry_id, "seq": row["seq"]})
                continue
            seq = _next_seq(conn, ctx["firm_id"], node_id, "journal")
            conn.execute(
                "INSERT INTO sync_journals(firm_id,node_id,via_node,seq,entry_id,data,sha256,size,received_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (ctx["firm_id"], node_id, via, seq, entry_id, data, digest, size, received))
            accepted.append({"entry_id": entry_id, "seq": seq})
        return {"accepted": accepted,
                "next_cursor": _current_seq(conn, ctx["firm_id"], node_id, "journal")}, 200

    return _mutate(ctx, body, packet_id, operation)


@bp.get("/journal")
def get_journal():
    ctx = _read_context()
    node_id = request.args.get("node_id")
    if node_id is None:
        _invalid("Для чтения журнала нужен node_id.")
    _readable_node(ctx, node_id)
    after = _query_int("after", 0)
    limit = _query_int("limit", 200, 1000)
    rows = ctx["conn"].execute(
        "SELECT entry_id,seq,data FROM sync_journals WHERE firm_id=? AND node_id=? AND seq>? "
        "ORDER BY seq LIMIT ?", (ctx["firm_id"], node_id, after, limit + 1)).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    cursor = rows[-1]["seq"] if rows else after
    return jsonify({"entries": [dict(row) for row in rows],
                    "next_cursor": cursor, "has_more": has_more})


@bp.post("/commands")
def post_command():
    ctx, body = _write_context()
    node_id, via = _author(ctx, body, gateway=True)
    command_id = body.get("command_id")
    if not isinstance(command_id, str) or not COMMAND_RE.fullmatch(command_id):
        _invalid("Некорректный command_id.")
    key = _idem_key()
    if key != command_id:
        _invalid("Idempotency-Key должен совпадать с command_id.")
    entry, digest, size = _sealed(body.get("entry"), "entry",
                                 int(_config("SYNC_MAX_COMMAND_BYTES", MAX_COMMAND_BYTES)))

    def operation(conn):
        _ensure_gateway_alias(ctx, node_id, via, body)
        existing = conn.execute("SELECT * FROM sync_commands WHERE firm_id=? AND command_id=?",
                                (ctx["firm_id"], command_id)).fetchone()
        if existing:
            if existing["sha256"] != digest or existing["author_node"] != node_id:
                raise RelayApiError(409, "idempotency_conflict",
                                    "command_id уже использован с другой записью.")
            return {"command_id": command_id, "seq": existing["seq"], "duplicate": True}, 200
        _ensure_quota(conn, ctx["firm_id"], size)
        seq = _next_seq(conn, ctx["firm_id"], "", "commands")
        conn.execute(
            "INSERT INTO sync_commands(firm_id,seq,command_id,author_node,via_node,entry,sha256,size,received_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (ctx["firm_id"], seq, command_id, node_id, via, entry, digest, size, _iso()))
        return {"command_id": command_id, "seq": seq, "duplicate": False}, 201

    return _mutate(ctx, body, key, operation, mark_duplicate=True)


@bp.get("/commands")
def get_commands():
    ctx = _read_context()
    _own_node(ctx)
    after = _query_int("after", 0)
    limit = _query_int("limit", 200, 1000)
    rows = ctx["conn"].execute(
        "SELECT command_id,seq,author_node,entry FROM sync_commands WHERE firm_id=? AND seq>? "
        "ORDER BY seq LIMIT ?", (ctx["firm_id"], after, limit + 1)).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    cursor = rows[-1]["seq"] if rows else after
    return jsonify({"commands": [dict(row) for row in rows],
                    "next_cursor": cursor, "has_more": has_more})
