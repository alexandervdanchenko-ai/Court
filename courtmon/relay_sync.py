"""Полный журнальный обмен CourtMonitor через интернет-ретранслятор.

Модуль включается только явной настройкой ``sync_channel=auto|relay`` из
:mod:`relay_channel`. Он не требует ``sync_dir``: зашифрованные v2-записи,
идентификаторы пакетов, счётчики и курсоры хранятся в локальной SQLite-базе.
Файловые ``sync_peers.offset`` здесь не используются как серверные sequence.

Исходящие пакеты неизменяемы после первой попытки: повтор выполняется с прежними
``packet_id``, ``base_seq`` и sealed bytes. По одному узлу сеть занимает только
первый пакет очереди; lease запрещает параллельную публикацию двумя процессами.
Временный сбой ``auto`` намеренно не вызывает ``sync.run_once``: тот создавал бы
новые v1-объекты. Безопасный файловый fallback здесь не заявляется, очередь
остаётся на диске. ``dual_write`` после подтверждения relay дописывает ровно те
же sealed lines в прежний JSONL-журнал.
"""
import hashlib
import json
import math
import re
import sqlite3
import time
import uuid

from . import license as LIC
from . import relay_channel, relay_client, sync

RelayError = relay_client.RelayError

CHANNEL = "relay-journal-v2"
COMMANDS_CHANNEL = "relay-commands-v2"
DUMP_FLAG = "relay_dumped"
PAGE_LIMIT = 200
MAX_PACKETS_PER_RUN = 20
MAX_ENTRIES = 1000
MAX_ENTRY_BYTES = 1024 * 1024
MAX_BATCH_BYTES = 8 * 1024 * 1024
LEASE_SECONDS = 900
MAX_BACKOFF = 300
NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}\Z")
COMMAND_RE = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")

SCHEMA = """
CREATE TABLE IF NOT EXISTS relay_journal_packets (
    id INTEGER PRIMARY KEY,
    packet_id TEXT NOT NULL UNIQUE,
    node TEXT NOT NULL,
    base_seq INTEGER,
    entries_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL,
    lease_until REAL,
    last_error TEXT NOT NULL DEFAULT '',
    confirmed INTEGER NOT NULL DEFAULT 0,
    dual_written INTEGER NOT NULL DEFAULT 0,
    telegram_confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS relay_journal_packets_order
    ON relay_journal_packets(confirmed, id);
CREATE TABLE IF NOT EXISTS relay_authors (
    node TEXT PRIMARY KEY,
    last_q INTEGER NOT NULL DEFAULT 0,
    confirmed_seq INTEGER NOT NULL DEFAULT 0
);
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
CREATE TABLE IF NOT EXISTS relay_node_cache (
    node_id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""


def install(conn):
    """Создать только relay-журнальные таблицы; вызывается после явного opt-in."""
    conn.executescript(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(relay_journal_packets)")}
    if "telegram_confirmed" not in columns:
        conn.execute("ALTER TABLE relay_journal_packets "
                     "ADD COLUMN telegram_confirmed INTEGER NOT NULL DEFAULT 0")
    conn.commit()


def _telegram_history(db):
    """Telegram хранит свои ACK отдельно и сохраняет пакеты для relay backfill."""
    from . import telegram_channel
    return telegram_channel.enabled(db)


def _kwargs(transport, retries):
    out = {"transport": transport}
    if retries is not None:
        out["retries"] = retries
    return out


def _uuid(value):
    if not isinstance(value, str):
        raise RelayError("Идентификатор записи должен быть UUID.", code="invalid_entry")
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        raise RelayError("Идентификатор записи должен быть UUID.", code="invalid_entry") from None
    if str(parsed).casefold() != value.casefold():
        raise RelayError("Идентификатор записи должен быть UUID с дефисами.", code="invalid_entry")
    # Регистр не нормализуем: идентификатор связан с уже сохранёнными sealed bytes.
    return value


def _positive_int(value, field, code="invalid_response"):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RelayError(f"Поле {field} должно быть положительным целым.", code=code)
    return value


def _nonnegative_int(value, field, code="invalid_response"):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RelayError(f"Поле {field} должно быть неотрицательным целым.", code=code)
    return value


def _digest(data):
    try:
        raw = data.encode("ascii")
    except (AttributeError, UnicodeEncodeError):
        raise RelayError("Запись sync.seal должна быть ASCII-строкой.", code="invalid_entry") from None
    return hashlib.sha256(raw).hexdigest()


def _unseal(key, data):
    if not isinstance(data, str):
        raise RelayError("Ответ содержит некорректный ciphertext.", code="invalid_entry")
    try:
        value = sync.unseal(key, data)
    except Exception:  # noqa - AES-GCM/base64/JSON не раскрывают ciphertext в ошибке
        raise RelayError("Запись не расшифрована или повреждена.", code="invalid_entry") from None
    if not isinstance(value, dict):
        raise RelayError("Расшифрованная запись должна быть объектом.", code="invalid_entry")
    return value


def _error_label(error):
    code = error.code or "relay_error"
    return f"HTTP {error.status} {code}" if error.status is not None else code


# ---------------------------------------------------------------- исходящая очередь
def _enqueue(db, key):
    """Зашифровать и сохранить всю доступную порцию до первого сетевого вызова.

    Большой initial dump разбивается на несколько сохранённых пакетов. ``base_seq``
    присваивается только головному пакету; следующий получает подтверждённый cursor
    после удаления предыдущего и далее тоже остаётся неизменным.
    """
    conn = db.conn
    node = sync.node_id(db)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing = conn.execute(
            "SELECT confirmed,telegram_confirmed FROM relay_journal_packets ORDER BY id").fetchall()
        if existing and not (_telegram_history(db) and all(
                row["confirmed"] or row["telegram_confirmed"] for row in existing)):
            conn.commit()
            return 0
        backfill_pending = bool(existing)
        entries = sync._collect_entries(
            conn, node, skip_new_commands=True, dump_flag=DUMP_FLAG)
        if not entries:
            conn.commit()
            return 0
        row = conn.execute("SELECT last_q,confirmed_seq FROM relay_authors WHERE node=?", (node,)).fetchone()
        last_q, confirmed = (int(row[0]), int(row[1])) if row else (0, 0)
        if row is None:
            conn.execute("INSERT INTO relay_authors(node,last_q,confirmed_seq) VALUES (?,0,0)", (node,))
        sealed = []
        packet_entries = []
        packets = []
        batch_size = 0
        now = time.time()
        for entry in entries:
            last_q += 1
            entry = dict(entry, eid=str(uuid.uuid4()), q=last_q)
            data = sync.seal(key, entry)
            if len(data) > 4 * ((MAX_ENTRY_BYTES + 2) // 3) + 4:
                raise RelayError("Запись журнала превышает лимит ретранслятора.", code="payload_too_large")
            digest = _digest(data)
            item = {"entry_id": entry["eid"], "q": last_q, "data": data, "sha256": digest}
            if packet_entries and (len(packet_entries) >= MAX_ENTRIES or
                                   batch_size + len(data) > MAX_BATCH_BYTES):
                packets.append(packet_entries)
                packet_entries, batch_size = [], 0
            packet_entries.append(item)
            batch_size += len(data)
            sealed.append(item)
        if packet_entries:
            packets.append(packet_entries)
        for index, items in enumerate(packets):
            raw = json.dumps(items, ensure_ascii=True, separators=(",", ":"))
            conn.execute(
                "INSERT INTO relay_journal_packets(packet_id,node,base_seq,entries_json,sha256,"
                "created_at,next_attempt) VALUES (?,?,?,?,?,?,0)",
                (str(uuid.uuid4()), node,
                 None if backfill_pending else (confirmed if index == 0 else None), raw,
                 hashlib.sha256(raw.encode("ascii")).hexdigest(), now),
            )
        conn.executemany(
            "INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES (?,?,?,?)",
            [(x["entry_id"], node, x["q"], x["sha256"]) for x in sealed],
        )
        conn.execute("UPDATE relay_authors SET last_q=? WHERE node=?", (last_q, node))
        conn.commit()
        return len(sealed)
    except BaseException:
        conn.rollback()
        raise


def _packet_items(row):
    try:
        raw = row["entries_json"].encode("ascii")
    except UnicodeEncodeError:
        raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted") from None
    if hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted")
    try:
        items = json.loads(raw)
    except (ValueError, TypeError):
        raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted") from None
    if not isinstance(items, list) or not items or len(items) > MAX_ENTRIES:
        raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted")
    previous_q = 0
    for item in items:
        if not isinstance(item, dict):
            raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted")
        try:
            _uuid(item.get("entry_id"))
            q = _positive_int(item.get("q"), "q", code="outbox_corrupted")
            data = item.get("data")
            if not isinstance(data, str) or _digest(data) != item.get("sha256"):
                raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted")
        except (KeyError, TypeError):
            raise RelayError("Локальная очередь журнала повреждена.", code="outbox_corrupted") from None
        if previous_q and q != previous_q + 1:
            raise RelayError("В локальной очереди обнаружен пропуск q.", code="outbox_corrupted")
        previous_q = q
    return items


def _claim_packet(conn, now, skip_confirmed=False):
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        where = "WHERE confirmed=0" if skip_confirmed else ""
        row = conn.execute(
            f"SELECT * FROM relay_journal_packets {where} ORDER BY id LIMIT 1").fetchone()
        if row is None:
            conn.commit()
            return None
        if row["confirmed"]:
            if row["lease_until"] is not None and row["lease_until"] > now:
                conn.commit()
                return None
            conn.execute("UPDATE relay_journal_packets SET lease_until=? WHERE id=?",
                         (now + LEASE_SECONDS, row["id"]))
            conn.commit()
            return conn.execute("SELECT * FROM relay_journal_packets WHERE id=?", (row["id"],)).fetchone()
        if row["next_attempt"] is None or row["next_attempt"] > now or \
                (row["lease_until"] is not None and row["lease_until"] > now):
            conn.commit()
            return None
        base_seq = row["base_seq"]
        if base_seq is None:
            author = conn.execute("SELECT confirmed_seq FROM relay_authors WHERE node=?", (row["node"],)).fetchone()
            if author is None:
                raise RelayError("Для пакета отсутствует авторский cursor.", code="outbox_corrupted")
            base_seq = int(author[0])
        conn.execute(
            "UPDATE relay_journal_packets SET base_seq=?,attempts=attempts+1,lease_until=?,"
            "last_error='' WHERE id=?",
            (base_seq, now + LEASE_SECONDS, row["id"]),
        )
        conn.commit()
        return conn.execute("SELECT * FROM relay_journal_packets WHERE id=?", (row["id"],)).fetchone()
    except BaseException:
        conn.rollback()
        raise


def _finish_failure(conn, row, error, now):
    temporary = relay_channel._temporary(error)
    if temporary:
        attempts = max(1, int(row["attempts"]))
        next_attempt = now + min(MAX_BACKOFF, 2 ** min(attempts - 1, 8))
    else:
        next_attempt = None
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE relay_journal_packets SET next_attempt=?,lease_until=NULL,last_error=? WHERE id=?",
            (next_attempt, _error_label(error), row["id"]),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _push(db, row, items, transport, retries):
    # A user may revoke consent after this packet was claimed or between retries.
    # No SQLite transaction is held across the network call.
    sync._require_legacy_export(db.conn)
    return relay_client.push_journal(
        db, [{"entry_id": x["entry_id"], "data": x["data"]} for x in items],
        row["base_seq"], node_id=row["node"], packet_id=row["packet_id"],
        **_kwargs(transport, retries),
    )


def _ack_sequence(response, items, base_seq):
    if not isinstance(response, dict) or not isinstance(response.get("accepted"), list):
        raise RelayError("Некорректное подтверждение журнального пакета.", code="invalid_response")
    accepted = response["accepted"]
    if len(accepted) != len(items):
        raise RelayError("Сервер подтвердил не весь журнальный пакет.", code="journal_ack_unsafe")
    seqs = []
    for expected, actual in zip(items, accepted):
        if not isinstance(actual, dict) or actual.get("entry_id") != expected["entry_id"]:
            raise RelayError("Подтверждение не совпадает с отправленными eid.", code="journal_ack_unsafe")
        seqs.append(_positive_int(actual.get("seq"), "seq"))
    next_cursor = _nonnegative_int(response.get("next_cursor"), "next_cursor")
    if next_cursor < max([base_seq, *seqs]):
        raise RelayError("Серверный cursor меньше подтверждённых seq.", code="invalid_response")
    if all(seq <= base_seq for seq in seqs):
        return base_seq                         # пакет целиком состоял из старых дублей
    expected = list(range(base_seq + 1, base_seq + 1 + len(seqs)))
    if seqs != expected:
        # Нельзя перескочить неизвестные записи другого процесса. Все eid остаются
        # в очереди; повтор по Idempotency-Key/сверка не меняет базу молча.
        raise RelayError("Подтверждение содержит непоследовательные seq.", code="journal_ack_unsafe")
    return seqs[-1]


def _mark_confirmed(db, row, confirmed_seq):
    conn = db.conn
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        author = conn.execute("SELECT confirmed_seq FROM relay_authors WHERE node=?", (row["node"],)).fetchone()
        if author is None:
            raise RelayError("Для подтверждения отсутствует авторский cursor.", code="outbox_corrupted")
        current = int(author[0])
        if confirmed_seq > current:
            conn.execute("UPDATE relay_authors SET confirmed_seq=? WHERE node=?", (confirmed_seq, row["node"]))
        if relay_channel.dual_write(db) or _telegram_history(db):
            conn.execute(
                "UPDATE relay_journal_packets SET confirmed=1,next_attempt=NULL,"
                "last_error='' WHERE id=?", (row["id"],))
        else:
            conn.execute("DELETE FROM relay_journal_packets WHERE id=?", (row["id"],))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _release_dual_lease(conn, row_id, code):
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE relay_journal_packets SET lease_until=NULL,last_error=? WHERE id=?",
                     (code, row_id))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _write_dual(db, row, items, rootp):
    """Дописать прежние sealed bytes, затем атомарно отметить и удалить пакет."""
    sync._require_legacy_export(db.conn)
    if rootp is None:
        _release_dual_lease(db.conn, row["id"], "dual_write_root_required")
        raise RelayError("Для dual_write нужен доступный файловый root.", code="dual_write_root_required")
    try:
        path = sync._journal(rootp, row["node"])
        expected = [item["data"] for item in items]
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            raw = b""
        complete = not raw or raw.endswith(b"\n")
        existing = raw.decode("ascii").splitlines()
        partial = ""
        if not complete:
            partial = existing.pop() if existing else ""
        # Сбой после fsync файла, но до фиксации SQLite: полный пакет или его
        # префикс уже в хвосте — продолжаем с первой отсутствующей строки.
        overlap = 0
        for size in range(min(len(existing), len(expected)), 0, -1):
            if existing[-size:] == expected[:size]:
                overlap = size
                break
        if partial:
            next_data = expected[overlap] if overlap < len(expected) else None
            if next_data is None or not next_data.startswith(partial):
                raise OSError("unexpected partial journal line")
            with path.open("r+b") as stream:
                stream.truncate(len(raw) - len(partial.encode("ascii")))
                stream.flush()
                import os
                os.fsync(stream.fileno())
        if overlap < len(expected):
            with path.open("a", encoding="ascii", newline="\n") as stream:
                for data in expected[overlap:]:
                    stream.write(data + "\n")
                stream.flush()
                import os
                os.fsync(stream.fileno())
    except (OSError, UnicodeError):
        _release_dual_lease(db.conn, row["id"], "dual_write_failed")
        raise RelayError("Не удалось выполнить файловый dual_write.", code="dual_write_failed") from None
    conn = db.conn
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE relay_journal_packets SET dual_written=1 WHERE id=?", (row["id"],))
        conn.execute("DELETE FROM relay_journal_packets WHERE id=?", (row["id"],))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _reconcile(db, key, row, items, transport, retries):
    """После base mismatch принять только точный сохранённый пакет с base+1.

    Любая чужая, отсутствующая, изменённая или непоследовательная запись блокирует
    очередь. Мы не продвигаем подтверждённый cursor по одному лишь next_cursor.
    """
    after = int(row["base_seq"])
    position = 0
    while True:
        sync._require_legacy_export(db.conn)
        page = relay_client.pull_journal(
            db, row["node"], after=after, limit=PAGE_LIMIT, **_kwargs(transport, retries))
        raw_entries, next_cursor, has_more = _page_shape(page, "entries", after)
        for raw in raw_entries:
            if position >= len(items):
                raise RelayError("Сверка журнала встретила постороннюю запись.", code="journal_base_mismatch")
            entry_id = _uuid(raw.get("entry_id"))
            expected = items[position]
            data = raw.get("data")
            if entry_id != expected["entry_id"] or not isinstance(data, str) or data != expected["data"]:
                raise RelayError("Сверка eid не совпала с сохранённым пакетом.", code="journal_base_mismatch")
            decoded = _decode_v2(key, row["node"], entry_id, data)
            if decoded["q"] != expected["q"]:
                raise RelayError("Сверка q не совпала с сохранённым пакетом.", code="journal_base_mismatch")
            position += 1
            if position == len(items):
                return int(raw["seq"])
        if not has_more:
            break
        after = next_cursor
    raise RelayError("Сервер не подтвердил сохранённый пакет; очередь заблокирована для сверки.",
                     code="journal_base_mismatch")


def _flush(db, key, rootp, transport, retries):
    exported = 0
    for _ in range(MAX_PACKETS_PER_RUN):
        # Recheck between queued packets so a revoked consent stops later sends.
        # Leave unsent packets intact for explicit authorized recovery.
        sync._require_legacy_export(db.conn)
        now = time.time()
        row = _claim_packet(
            db.conn, now,
            skip_confirmed=_telegram_history(db) and not relay_channel.dual_write(db))
        if row is None:
            break
        try:
            items = _packet_items(row)
        except RelayError as error:
            _finish_failure(db.conn, row, error, now)
            raise
        if row["confirmed"]:
            _write_dual(db, row, items, rootp)
            continue
        try:
            try:
                response = _push(db, row, items, transport, retries)
            except RelayError as error:
                if error.code != "journal_base_mismatch":
                    raise
                # Потерянный ответ сначала проверяется тем же ключом и телом.
                response = _push(db, row, items, transport, retries)
            confirmed = _ack_sequence(response, items, int(row["base_seq"]))
        except RelayError as first_error:
            if first_error.code != "journal_base_mismatch":
                _finish_failure(db.conn, row, first_error, now)
                raise
            try:
                confirmed = _reconcile(db, key, row, items, transport, retries)
            except RelayError as error:
                _finish_failure(db.conn, row, error, now)
                raise
        _mark_confirmed(db, row, confirmed)
        exported += len(items)
        if relay_channel.dual_write(db):
            _write_dual(db, row, items, rootp)
    return exported


# ---------------------------------------------------------------- проверка и применение входящих
def _page_shape(page, field, after):
    if not isinstance(page, dict) or not isinstance(page.get(field), list) or \
            not isinstance(page.get("has_more"), bool):
        raise RelayError("Некорректная страница ответа ретранслятора.", code="invalid_response")
    entries = page[field]
    next_cursor = _nonnegative_int(page.get("next_cursor"), "next_cursor")
    expected_seq = after + 1
    for item in entries:
        if not isinstance(item, dict) or _positive_int(item.get("seq"), "seq") != expected_seq:
            raise RelayError("Нарушена последовательность серверных seq.", code="invalid_response")
        expected_seq += 1
    expected_cursor = entries[-1]["seq"] if entries else after
    if next_cursor != expected_cursor:
        raise RelayError("next_cursor не соответствует полученной странице.", code="invalid_response")
    if page["has_more"] and not entries:
        raise RelayError("Пустая страница не может иметь has_more=true.", code="invalid_response")
    if not entries and page["has_more"]:
        raise RelayError("Ответ не продвигает серверный cursor.", code="invalid_response")
    return entries, next_cursor, page["has_more"]


def _decode_v2(key, author, entry_id, data):
    _uuid(entry_id)
    entry = _unseal(key, data)
    if _uuid(entry.get("eid")) != entry_id or entry.get("n") != author:
        raise RelayError("Внутренние eid/автор не совпадают с конвертом.", code="invalid_entry")
    _positive_int(entry.get("q"), "q", code="invalid_entry")
    if not isinstance(entry.get("t"), str) or not isinstance(entry.get("g"), str) or \
            isinstance(entry.get("ts"), bool) or not isinstance(entry.get("ts"), int) or entry["ts"] < 0:
        raise RelayError("Некорректные поля v2-записи.", code="invalid_entry")
    if not entry.get("d") and not isinstance(entry.get("v"), dict):
        raise RelayError("Запись изменения должна содержать объект v.", code="invalid_entry")
    return entry


def _cursor_row(conn, channel, node):
    conn.execute("INSERT OR IGNORE INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,0,0)",
                 (channel, node))
    return conn.execute("SELECT * FROM relay_cursors WHERE channel=? AND node_id=?", (channel, node)).fetchone()


def _add_stats(stats, part):
    for table, count in part.items():
        stats[table] = stats.get(table, 0) + count


def _apply_journal_page(conn, key, author, raw_entries, after):
    decoded = []
    for raw in raw_entries:
        entry_id = _uuid(raw.get("entry_id"))
        data = raw.get("data")
        entry = _decode_v2(key, author, entry_id, data)
        decoded.append((raw, entry_id, data, _digest(data), entry))
    applied, stats = 0, {}
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        state = _cursor_row(conn, CHANNEL, author)
        if int(state["cursor"]) != after:
            raise RelayError("Курсор изменился параллельным читателем.", code="cursor_changed")
        last_q = int(state["last_q"])
        now = time.time()
        pending = []
        sync._set_flag(conn, "applying", 1)
        for raw, entry_id, data, digest, entry in decoded:
            q = entry["q"]
            previous = conn.execute("SELECT * FROM relay_entry_dedup WHERE eid=?", (entry_id,)).fetchone()
            if previous is not None and (previous["node"] != author or int(previous["q"]) != q or
                                         previous["sha256"] != digest):
                raise RelayError("Тот же eid получен с другим автором, q или hash.", code="eid_conflict")
            if q > last_q + 1:
                raise RelayError("Обнаружен пропуск q; курсор остановлен перед записью.", code="journal_q_gap")
            duplicate = previous is not None
            if q <= last_q and not duplicate:
                raise RelayError("Повтор q с другим eid отклонён.", code="journal_q_replay")
            if not duplicate:
                try:
                    if sync.apply_entry(conn, entry):
                        applied += 1
                        stats[entry["t"]] = stats.get(entry["t"], 0) + 1
                except sync.Unresolved:
                    pending.append(json.dumps(entry, ensure_ascii=False))
                conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES (?,?,?,?)",
                             (entry_id, author, q, digest))
                last_q = q
            elif q == last_q + 1:
                last_q = q
        if pending:
            conn.executemany("INSERT INTO sync_pending(entry,added,first) VALUES (?,?,?)",
                             [(raw, now, now) for raw in pending])
        cursor = raw_entries[-1]["seq"] if raw_entries else after
        conn.execute("UPDATE relay_cursors SET cursor=?,last_q=? WHERE channel=? AND node_id=?",
                     (cursor, last_q, CHANNEL, author))
        sync._set_flag(conn, "applying", None)
        conn.commit()
        return applied, stats
    except BaseException:
        conn.rollback()
        raise


def _node_envelopes(db, transport, retries):
    items = relay_client.pull_nodes(db, **_kwargs(transport, retries))
    if not isinstance(items, list):
        raise RelayError("Некорректный список узлов ретранслятора.", code="invalid_response")
    out = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("node_id"), str) or \
                not NODE_RE.fullmatch(item["node_id"]) or not isinstance(item.get("heartbeat"), str):
            raise RelayError("Некорректный heartbeat-конверт узла.", code="invalid_response")
        if item["node_id"] in seen:
            raise RelayError("Узел повторяется в ответе ретранслятора.", code="invalid_response")
        seen.add(item["node_id"])
        out.append(item)
    return out


def _pull_journals(db, key, transport, retries):
    applied, stats = 0, {}
    envelopes = _node_envelopes(db, transport, retries)
    for envelope in envelopes:
        author = envelope["node_id"]
        state = _cursor_row(db.conn, CHANNEL, author)
        db.conn.commit()
        after = int(state["cursor"])
        while True:
            page = relay_client.pull_journal(
                db, author, after=after, limit=PAGE_LIMIT, **_kwargs(transport, retries))
            entries, next_cursor, has_more = _page_shape(page, "entries", after)
            if entries:
                done, part = _apply_journal_page(db.conn, key, author, entries, after)
                applied += done
                _add_stats(stats, part)
            after = next_cursor
            if not has_more:
                break
    return applied, stats


def _decode_command(key, raw):
    command_id = raw.get("command_id")
    author = raw.get("author_node")
    if not isinstance(command_id, str) or not COMMAND_RE.fullmatch(command_id) or \
            not isinstance(author, str) or not NODE_RE.fullmatch(author):
        raise RelayError("Некорректный конверт команды.", code="invalid_entry")
    data = raw.get("entry")
    entry = _unseal(key, data)
    if entry.get("t") != "remote_commands" or entry.get("g") != command_id or entry.get("n") != author or \
            not isinstance(entry.get("v"), dict) or entry["v"].get("status") != "new":
        raise RelayError("Нарушена привязка команды или её статус не new.", code="invalid_command")
    return command_id, author, data, entry


def _apply_commands_page(conn, key, raw_entries, after):
    decoded = []
    for raw in raw_entries:
        command_id, author, data, entry = _decode_command(key, raw)
        decoded.append((raw, command_id, author, _digest(data), entry))
    applied, stats = 0, {}
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        state = _cursor_row(conn, COMMANDS_CHANNEL, "")
        if int(state["cursor"]) != after:
            raise RelayError("Курсор команд изменился параллельным читателем.", code="cursor_changed")
        now = time.time()
        pending = []
        sync._set_flag(conn, "applying", 1)
        for _raw, command_id, author, digest, entry in decoded:
            previous = conn.execute("SELECT * FROM relay_command_dedup WHERE command_id=?", (command_id,)).fetchone()
            if previous is not None:
                if previous["author_node"] != author or previous["sha256"] != digest:
                    raise RelayError("command_id повторён с другим автором или hash.", code="command_conflict")
                continue
            try:
                if sync.apply_entry(conn, entry):
                    applied += 1
                    stats["remote_commands"] = stats.get("remote_commands", 0) + 1
            except sync.Unresolved:
                pending.append(json.dumps(entry, ensure_ascii=False))
            conn.execute("INSERT INTO relay_command_dedup(command_id,author_node,sha256) VALUES (?,?,?)",
                         (command_id, author, digest))
        if pending:
            conn.executemany("INSERT INTO sync_pending(entry,added,first) VALUES (?,?,?)",
                             [(raw, now, now) for raw in pending])
        cursor = raw_entries[-1]["seq"] if raw_entries else after
        conn.execute("UPDATE relay_cursors SET cursor=? WHERE channel=? AND node_id=?",
                     (cursor, COMMANDS_CHANNEL, ""))
        sync._set_flag(conn, "applying", None)
        conn.commit()
        return applied, stats
    except BaseException:
        conn.rollback()
        raise


def _pull_commands(db, key, transport, retries):
    applied, stats = 0, {}
    state = _cursor_row(db.conn, COMMANDS_CHANNEL, "")
    db.conn.commit()
    after = int(state["cursor"])
    while True:
        page = relay_client.pull_commands(
            db, after=after, limit=PAGE_LIMIT, **_kwargs(transport, retries))
        entries, next_cursor, has_more = _page_shape(page, "commands", after)
        if entries:
            done, part = _apply_commands_page(db.conn, key, entries, after)
            applied += done
            _add_stats(stats, part)
        after = next_cursor
        if not has_more:
            break
    return applied, stats


# ---------------------------------------------------------------- публичный цикл
def _result(db):
    conn = db.conn
    pending = conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0]
    pending_old, oldest = sync._pending_old(conn)
    out = {"exported": 0, "applied": 0, "tables": {}, "pending": pending, "pending_old": pending_old}
    notice = sync.pending_notice(conn)
    if notice:
        out["pending_notice"] = notice
    return out


def run_once(db, rootp=None, transport=None, retries=None):
    """Выполнить исходящую и входящую синхронизацию ретранслятора.

    В legacy функция ничего не устанавливает и возвращает пустой результат. В auto
    временная сетевая ошибка сохраняет очередь и поднимается вызывающему: файловый
    fallback новыми объектами здесь намеренно не выполняется.
    """
    if not relay_channel.selected(db):
        return _result(db)
    # A configured transport/key is not consent. Enforce before heartbeat,
    # persisted packet flush or pull, not just when collecting fresh entries.
    sync._require_legacy_export(db.conn)
    install(db.conn)
    key = sync.key_of(db)
    if db.get_setting("relay_node_registered", "") != sync.node_id(db):
        # Служба исторически запускает run_once до первого heartbeat. Регистрируем
        # узел один раз, не превращая каждый журнальный цикл в heartbeat.
        heartbeat(db, rootp=rootp, transport=transport, retries=retries)
    out = _result(db)
    exported = _flush(db, key, rootp, transport, retries)
    sync._require_legacy_export(db.conn)
    _enqueue(db, key)
    exported += _flush(db, key, rootp, transport, retries)
    sync._require_legacy_export(db.conn)
    sync._prepare(db.conn)
    applied, stats = _pull_journals(db, key, transport, retries)
    done, part = _pull_commands(db, key, transport, retries)
    applied += done
    _add_stats(stats, part)
    done, part = sync._retry_pending(db.conn)
    applied += done
    _add_stats(stats, part)
    out.update(_result(db))
    out["exported"] = exported
    out["applied"], out["tables"] = applied, stats
    if out["exported"] or applied:
        db.set_setting("sync_last", time.strftime("%Y-%m-%d %H:%M:%S"))
    return out


# ---------------------------------------------------------------- heartbeat, роли, заявки
def _cache_nodes(conn, values):
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for value in values:
            data = dict(value)
            data.pop("alive", None)
            conn.execute("INSERT INTO relay_node_cache(node_id,data) VALUES (?,?) "
                         "ON CONFLICT(node_id) DO UPDATE SET data=excluded.data",
                         (value["node"], json.dumps(data, ensure_ascii=False)))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _cached_nodes(conn, now):
    out = []
    for (raw,) in conn.execute("SELECT data FROM relay_node_cache"):
        try:
            value = json.loads(raw)
            stamp = float(value.get("ts", 0))
            if not isinstance(value, dict) or not math.isfinite(stamp):
                continue
            value["alive"] = now - stamp < sync.ALIVE
            out.append(value)
        except (ValueError, TypeError, OverflowError, AttributeError):
            continue
    return sorted(out, key=lambda item: item.get("name") or "")


def nodes(db, transport=None, retries=None):
    """Расшифровать heartbeat; повреждённые чужие отметки, как плохие JSON-файлы, пропускаются."""
    if not relay_channel.selected(db):
        return []
    install(db.conn)
    key = sync.key_of(db)
    now = time.time()
    out = []
    for envelope in _node_envelopes(db, transport, retries):
        try:
            data = _unseal(key, envelope["heartbeat"])
            if data.get("node") != envelope["node_id"] or not isinstance(data.get("name"), str):
                continue
            stamp = float(data.get("ts", 0))
            if not math.isfinite(stamp):
                continue
            data["alive"] = now - stamp < sync.ALIVE
        except (RelayError, TypeError, ValueError, OverflowError):
            continue
        out.append(data)
    out = sorted(out, key=lambda item: item.get("name") or "")
    _cache_nodes(db.conn, out)
    return out


def heartbeat(db, rootp=None, bot_able=False, bot_since=None, started=None, version="",
              transport=None, retries=None):
    """Опубликовать один sealed heartbeat и вернуть расшифрованный список узлов."""
    if not relay_channel.selected(db):
        return []
    key = sync.key_of(db)
    try:
        before = nodes(db, transport=transport, retries=retries)
    except RelayError as error:
        if error.code != "access_denied":
            raise
        before = []                              # первая регистрация: GET /nodes пока запрещён сервером
    data = {"node": sync.node_id(db), "name": sync.node_name(db), "ts": time.time(),
            "bot": bool(bot_able), "bot_since": bot_since,
            "started": started or time.time(), "version": version}
    if LIC.enabled(db):
        from . import role as ROLE
        data.update(ROLE.heartbeat_info(db, before))
    sealed = sync.seal(key, data)
    publication_key = str(uuid.uuid4())          # один ключ на все retry этой публикации
    response = relay_client.register_node(
        db, sealed, idempotency_key=publication_key, **_kwargs(transport, retries))
    if response.get("node_id") != data["node"]:
        raise RelayError("Ответ регистрации относится к другому узлу.", code="invalid_response")
    db.set_setting("relay_node_registered", data["node"])
    return nodes(db, transport=transport, retries=retries)


def leave(db, rootp=None, transport=None, retries=None):
    """Опубликовать немедленно неживой sealed heartbeat; файловый root не требуется."""
    if not relay_channel.selected(db):
        return None
    key = sync.key_of(db)
    data = {"node": sync.node_id(db), "name": sync.node_name(db), "ts": 0,
            "bot": False, "bot_since": None, "started": time.time(), "version": ""}
    relay_client.register_node(
        db, sync.seal(key, data), idempotency_key=str(uuid.uuid4()), **_kwargs(transport, retries))
    if rootp is not None and relay_channel.dual_write(db):
        sync.leave(db, rootp)
    return None


def claim(db, slot, rootp=None, now=None):
    """Назначенная роль имеет приоритет; auto relay без неё безопасно ждёт."""
    if not relay_channel.selected(db):
        return sync.claim(db, slot, rootp, now) if rootp is not None else "wait"
    now = time.time() if now is None else now
    if LIC.enabled(db):
        from . import role as ROLE
        install(db.conn)
        install_id = LIC.install_id(db)
        primary = ROLE.assigned_primary(db)
        if relay_channel.dual_write(db) and rootp is not None:
            try:
                nodes_data = sync.nodes(rootp, now)
            except (OSError, sync.SyncError):
                nodes_data = []
        else:
            nodes_data = _cached_nodes(db.conn, now)
        if primary and primary != install_id and not any(
                n.get("install_id") == primary and n.get("role_nonce") for n in nodes_data):
            # Нет наблюдения primary в назначенной роли: это неизвестность, а не
            # доказательство отказа. Резерв не должен начать одноразовую работу.
            return "wait"
        verdict = ROLE.decision(db, install_id, nodes_data=nodes_data, now=now)
        if verdict != "auto":
            return verdict
    if relay_channel.dual_write(db) and rootp is not None:
        return sync.claim(db, slot, rootp, now)
    return "wait"
