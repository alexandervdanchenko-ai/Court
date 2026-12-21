"""Пересылка неизменных Wi-Fi sealed entries в OneDrive и relay.

HTTP ACK телефона не означает доставку остальным компьютерам. Каждый канал имеет
собственное постоянное подтверждение; глобальный forwarded ставится только после
всех включённых каналов. Файл дописывается с recovery частичной строки/overlap,
relay-пакет сохраняет packet_id/base_seq/body до полного проверенного ACK.
"""
import hashlib
import json
import os
import sqlite3
import time
import uuid

from . import relay_channel, relay_client, relay_sync, sync

SCHEMA = """
CREATE TABLE IF NOT EXISTS wifi_gateway_acks (
    eid TEXT NOT NULL,
    channel TEXT NOT NULL,
    packet_id TEXT NOT NULL,
    response_json TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (eid, channel)
);
CREATE TABLE IF NOT EXISTS wifi_gateway_authors (
    author TEXT PRIMARY KEY,
    confirmed_seq INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS wifi_gateway_packets (
    packet_id TEXT PRIMARY KEY,
    author TEXT NOT NULL,
    base_seq INTEGER NOT NULL,
    entries_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT ''
);
"""


def install(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def channels(db, transport=None):
    """Вернуть только включённые и настроенные каналы; Wi-Fi-only ничего не шлёт наружу."""
    result = []
    mode = (db.get_setting("sync_channel", "") or "").strip().lower()
    if mode == "auto" and (db.get_setting("sync_dir", "") or "").strip():
        result.append("file")
    if relay_channel.selected(db) and relay_channel.ready(db, transport):
        result.append("relay")
    return result


def _pending(conn, limit=1000):
    return conn.execute(
        "SELECT eid,author,q,gid,data,sha256,via_node,packet_id FROM wifi_outbox "
        "WHERE status='pending' ORDER BY author,q,received_at,eid LIMIT ?", (limit,)).fetchall()


def _without_ack(rows, conn, channel):
    result = []
    for row in rows:
        if conn.execute("SELECT 1 FROM wifi_gateway_acks WHERE eid=? AND channel=?",
                        (row["eid"], channel)).fetchone() is None:
            result.append(row)
    return result


def append_exact_lines(rootp, author, expected):
    """Дописать sealed lines, восстановив fsync-before-SQLite ACK и оборванный хвост."""
    if not expected:
        return
    if any(not isinstance(line, str) or not line or "\n" in line or "\r" in line for line in expected):
        raise ValueError("Некорректная sealed line в Wi-Fi outbox.")
    path = sync._journal(rootp, author)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = b""
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise OSError("Wi-Fi gateway: журнал автора не ASCII.") from None
    complete = not raw or raw.endswith(b"\n")
    existing = text.splitlines()
    partial = ""
    if not complete and existing:
        partial = existing.pop()
    overlap = 0
    for size in range(min(len(existing), len(expected)), 0, -1):
        if existing[-size:] == expected[:size]:
            overlap = size
            break
    if partial:
        next_data = expected[overlap] if overlap < len(expected) else None
        if next_data is None or not next_data.startswith(partial):
            raise OSError("Wi-Fi gateway: неожиданная частичная строка журнала.")
        with path.open("r+b") as stream:
            stream.truncate(len(raw) - len(partial.encode("ascii")))
            stream.flush()
            os.fsync(stream.fileno())
    if overlap < len(expected):
        with path.open("a", encoding="ascii", newline="\n") as stream:
            for data in expected[overlap:]:
                stream.write(data + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def _ack_rows(conn, rows, channel, packet_id, response=""):
    now = time.time()
    conn.executemany(
        "INSERT INTO wifi_gateway_acks(eid,channel,packet_id,response_json,updated_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(eid,channel) DO UPDATE SET packet_id=excluded.packet_id,"
        "response_json=excluded.response_json,updated_at=excluded.updated_at",
        [(row["eid"], channel, packet_id, response, now) for row in rows])


def _finish(conn, required):
    if not required:
        return 0
    now = time.time()
    done = 0
    for row in conn.execute("SELECT eid FROM wifi_outbox WHERE status='pending'").fetchall():
        marks = [conn.execute("SELECT 1 FROM wifi_gateway_acks WHERE eid=? AND channel=?",
                              (row["eid"], channel)).fetchone() is not None for channel in required]
        if all(marks):
            done += conn.execute(
                "UPDATE wifi_outbox SET status='forwarded',forwarded_at=?,attempts=attempts+1,last_error='' "
                "WHERE eid=? AND status='pending'", (now, row["eid"])).rowcount
    return done


def _forward_file(db, conn, rows, rootp):
    sent = 0
    authors = sorted({row["author"] for row in rows})
    for author in authors:
        pending = _without_ack([r for r in rows if r["author"] == author], conn, "file")
        if not pending:
            continue
        expected = [row["data"] for row in pending]
        append_exact_lines(rootp, author, expected)
        packet_id = pending[0]["packet_id"]
        conn.execute("BEGIN IMMEDIATE")
        try:
            _ack_rows(conn, pending, "file", packet_id)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        sent += len(pending)
    return sent


def _new_packet(conn, author, rows):
    old = conn.execute("SELECT * FROM wifi_gateway_packets WHERE author=? ORDER BY created_at LIMIT 1",
                       (author,)).fetchone()
    if old is not None:
        return old
    pending = _without_ack(rows, conn, "relay")
    if not pending:
        return None
    selected, total = [], 0
    for row in pending:
        size = len(row["data"].encode("ascii"))
        if selected and (len(selected) >= relay_sync.MAX_ENTRIES or
                         total + size > relay_sync.MAX_BATCH_BYTES):
            break
        selected.append(row)
        total += size
    author_row = conn.execute("SELECT confirmed_seq FROM wifi_gateway_authors WHERE author=?",
                              (author,)).fetchone()
    base_seq = int(author_row[0]) if author_row else 0
    items = [{"entry_id": row["eid"], "q": int(row["q"]), "data": row["data"],
              "sha256": row["sha256"]} for row in selected]
    raw = json.dumps(items, ensure_ascii=True, separators=(",", ":"))
    packet_id = str(uuid.uuid4())
    now = time.time()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("INSERT OR IGNORE INTO wifi_gateway_authors(author,confirmed_seq) VALUES(?,0)", (author,))
        conn.execute(
            "INSERT INTO wifi_gateway_packets(packet_id,author,base_seq,entries_json,sha256,created_at) "
            "VALUES(?,?,?,?,?,?)", (packet_id, author, base_seq, raw,
                                    hashlib.sha256(raw.encode("ascii")).hexdigest(), now))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return conn.execute("SELECT * FROM wifi_gateway_packets WHERE packet_id=?", (packet_id,)).fetchone()


def _push_packet(db, packet, items, transport, retries):
    kwargs = {"transport": transport, "retries": retries}
    return relay_client.push_journal(
        db, [{"entry_id": item["entry_id"], "data": item["data"]} for item in items],
        int(packet["base_seq"]), node_id=packet["author"], via_node=sync.node_id(db),
        packet_id=packet["packet_id"], paired_gateway=True, **kwargs)


def _forward_relay(db, conn, rows, key, transport, retries):
    sent = 0
    for author in sorted({row["author"] for row in rows}):
        packet = _new_packet(conn, author, [r for r in rows if r["author"] == author])
        if packet is None:
            continue
        items = relay_sync._packet_items(packet)
        response = None
        try:
            try:
                response = _push_packet(db, packet, items, transport, retries)
            except relay_client.RelayError as error:
                if error.code != "journal_base_mismatch":
                    raise
                # Потерянный HTTP ACK: прежний packet_id и прежние bytes/body.
                response = _push_packet(db, packet, items, transport, retries)
            confirmed = relay_sync._ack_sequence(response, items, int(packet["base_seq"]))
        except relay_client.RelayError as first:
            if first.code != "journal_base_mismatch":
                raise
            reconcile_row = {"node": author, "base_seq": int(packet["base_seq"])}
            confirmed = relay_sync._reconcile(db, key, reconcile_row, items, transport, retries)
        raw_response = json.dumps(response if response is not None else {"reconciled_seq": confirmed},
                                  ensure_ascii=False, separators=(",", ":"))
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = conn.execute("SELECT confirmed_seq FROM wifi_gateway_authors WHERE author=?",
                                   (author,)).fetchone()
            if current is None:
                raise relay_client.RelayError("Отсутствует cursor Wi-Fi автора.", code="outbox_corrupted")
            if confirmed > int(current[0]):
                conn.execute("UPDATE wifi_gateway_authors SET confirmed_seq=? WHERE author=?",
                             (confirmed, author))
            by_eid = {row["eid"]: row for row in rows}
            _ack_rows(conn, [by_eid[item["entry_id"]] for item in items], "relay",
                      packet["packet_id"], raw_response)
            conn.execute("DELETE FROM wifi_gateway_packets WHERE packet_id=?", (packet["packet_id"],))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        sent += len(items)
    return sent


def run_once(db, rootp=None, transport=None, retries=0):
    """Сделать ограниченный проход; сбой канала не удаляет и не перешифровывает записи."""
    install(db.conn)
    conn = db.conn
    required = channels(db, transport)
    rows = _pending(conn)
    out = {"file": 0, "relay": 0, "forwarded": 0, "pending": len(rows), "errors": []}
    if not rows or not required:
        return out
    conn.commit()
    if "file" in required:
        try:
            out["file"] = _forward_file(db, conn, rows, rootp or sync.root(db))
        except (OSError, ValueError, sqlite3.Error) as ex:
            out["errors"].append("file: " + str(ex)[:240])
    if "relay" in required:
        try:
            out["relay"] = _forward_relay(db, conn, rows, sync.key_of(db), transport, retries)
        except (relay_client.RelayError, OSError, ValueError, sqlite3.Error) as ex:
            # В outbox не попадают ciphertext/токены; диагностика ограничена кодом канала.
            code = getattr(ex, "code", None) or "forwarding_failed"
            conn.execute("UPDATE wifi_outbox SET attempts=attempts+1,last_error=? WHERE status='pending'",
                         (str(code)[:60],))
            conn.commit()
            out["errors"].append("relay: " + str(code)[:60])
    conn.execute("BEGIN IMMEDIATE")
    try:
        out["forwarded"] = _finish(conn, required)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    out["pending"] = conn.execute("SELECT COUNT(*) FROM wifi_outbox WHERE status='pending'").fetchone()[0]
    if out["forwarded"]:
        db.set_setting("sync_last", time.strftime("%Y-%m-%d %H:%M:%S"))
    return out
