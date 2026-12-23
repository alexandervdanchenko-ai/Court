"""Прикладной Telegram-канал поверх persistent manifest/outbox.

Канал принимает документы только в существующем ``Bot._loop``: второй polling не
создаётся. Снимки остаются ciphertext ``mobile.pack``; журналы и команды — исходные
sealed ASCII-строки. Telegram ACK не является relay ACK и не назначает primary.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time

from . import license as LIC
from . import mobile, relay_channel, relay_client, relay_sync, sync, telegram_sync as ts

CHANNEL = "telegram-journal-v2"
COMMANDS_CHANNEL = "telegram-commands-v2"
FAILURES_SETTING = "tg_sync_relay_failures"
CHAT_RE = re.compile(r"[1-9][0-9]{0,18}\Z")
UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
MANIFEST_NAME = re.compile(rf"courtmon-({UUID})\.json\Z")
PART_NAME = re.compile(rf"courtmon-({UUID})-([0-9]{{4}})\.bin\Z")
SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_snapshot_meta (
    transfer_id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL,
    upload_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    generated TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(node_id, upload_id)
);
"""


def mode(db):
    value = (db.get_setting("sync_channel", "") or "").strip().lower()
    return value if value in ("auto", "relay", "wifi", "telegram") else "legacy"


def selected(db):
    from . import license as LIC
    return not LIC.COMMERCIAL_BUILD and mode(db) == "telegram"


def enabled(db):
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return False
    return selected(db) or (db.get_setting("tg_sync_enabled", "0") or "0") == "1"


def configured_chat_id(db):
    value = (db.get_setting("tg_sync_chat_id", "") or "").strip()
    if not CHAT_RE.fullmatch(value):
        raise relay_client.RelayError(
            "Укажите числовой ID приватного чата Telegram-резерва.", code="not_configured")
    return value


def ready(db):
    if LIC.COMMERCIAL_BUILD:
        raise relay_client.RelayError("Устаревшая синхронизация недоступна.", code="scoped_token_required")
    configured_chat_id(db)
    if not (db.get_setting("tg_token", "") or "").strip():
        raise relay_client.RelayError("Не настроен токен Telegram-бота.", code="not_configured")
    return True


def pair_bootstrap(db):
    """Только публичный user_id бота для TDLib pairing; токен в QR не попадает."""
    if not enabled(db):
        return {}
    token = "".join((db.get_setting("tg_token", "") or "").split())
    bot_id, separator, _secret = token.partition(":")
    if not separator or not re.fullmatch(r"[1-9][0-9]{0,18}", bot_id) or not _secret:
        raise ValueError("Некорректный токен Telegram-бота: невозможно определить публичный ID бота.")
    return {"tg": bot_id}


def install(db):
    """Установка вызывается только после явного выбора/включения Telegram."""
    relay_sync.install(db.conn)
    ts.install(db.conn)
    db.conn.executescript(SCHEMA)
    db.conn.commit()


def _flush_error(result):
    code = result.get("error") or "telegram_error"
    status = {"auth_required": 401, "unauthorized": 401, "access_denied": 403,
              "license_locked": 403, "rate_limited": 429}.get(code)
    messages = {
        "not_configured": "Telegram-резерв не настроен.",
        "auth_required": "Telegram не принял токен.",
        "unauthorized": "Telegram не принял токен.",
        "access_denied": "Telegram запретил отправку в указанный чат.",
        "license_locked": "Лицензия заблокирована.",
        "payload_too_large": "Зашифрованный объект превышает лимит Telegram.",
        "network_error": "Временно недоступен Telegram.",
        "proxy_error": "Временно недоступен прокси Telegram.",
        "rate_limited": "Telegram временно ограничил частоту документов.",
        "consent_required": "Обмен Telegram не разрешён или был отключён.",
    }
    return relay_client.RelayError(messages.get(code, f"Ошибка Telegram: {code}."),
                                   status=status, code=code)


def _allowed(db, kind):
    if not enabled(db):
        return False
    return kind == "snapshot" or (kind in ("journal", "command") and sync.enabled(db))


def _require_snapshot(db):
    if not _allowed(db, "snapshot"):
        raise sync.SyncError("Сначала включите обмен снимками Telegram на этом компьютере.")


def _require_shared(db):
    sync._require_legacy_export(db.conn)
    if not enabled(db):
        raise sync.SyncError("Сначала включите совместную работу через Telegram.")


def flush(db, sender=None, limiter=None, now=None, force=False, snapshot_only=False):
    # Snapshot publication is not permission to send a stale shared-work queue.
    if snapshot_only:
        _require_snapshot(db)
        kinds = {"snapshot"}
    else:
        _require_shared(db)
        kinds = {"journal", "command"}
    result = ts.flush(db, chat_id=configured_chat_id(db), sender=sender,
                      limiter=limiter, now=now, force=force, kinds=kinds,
                      authorize=lambda kind: kind in kinds and _allowed(db, kind))
    if result.get("error"):
        raise _flush_error(result)
    return result


def relay_failed(db, error):
    """Считать только временные сбои auto; 401/403/license lock не переключают канал."""
    if mode(db) != "auto" or not enabled(db) or not relay_channel._temporary(error):
        return int(db.get_setting(FAILURES_SETTING, "0") or 0)
    try:
        count = int(db.get_setting(FAILURES_SETTING, "0") or 0)
    except ValueError:
        count = 0
    count += 1
    db.set_setting(FAILURES_SETTING, str(count))
    db.set_setting("tg_sync_relay_error", str(getattr(error, "code", "relay_error"))[:60])
    return count


def relay_succeeded(db):
    if mode(db) == "auto":
        db.set_setting(FAILURES_SETTING, "0")
        db.set_setting("tg_sync_relay_error", "")


def should_fallback(db):
    if mode(db) != "auto" or not enabled(db):
        return False
    try:
        return int(db.get_setting(FAILURES_SETTING, "0") or 0) >= 2
    except ValueError:
        return False


def _journal_payload(row):
    items = relay_sync._packet_items(row)
    return ("\n".join(item["data"] for item in items) + "\n").encode("ascii")


def _enqueue_journals(db):
    _require_shared(db)
    count = 0
    rows = db.conn.execute(
        "SELECT * FROM relay_journal_packets WHERE telegram_confirmed=0 ORDER BY id").fetchall()
    for row in rows:
        transfer = ts.make_transfer("journal", row["node"], row["packet_id"], _journal_payload(row))
        count += int(ts.enqueue(db, transfer))
    return count


def _confirm_journals(db):
    """Отметить только полный Telegram ACK; relay_authors.confirmed_seq не меняется."""
    _require_shared(db)
    rows = db.conn.execute(
        "SELECT * FROM telegram_completed WHERE kind='journal' ORDER BY completed_at,transfer_id").fetchall()
    confirmed = 0
    for done in rows:
        packet = db.conn.execute("SELECT * FROM relay_journal_packets WHERE packet_id=?",
                                 (done["upload_id"],)).fetchone()
        if packet is None or packet["telegram_confirmed"]:
            continue
        if packet["node"] != done["node_id"]:
            raise relay_client.RelayError("Telegram ACK относится к другому узлу.", code="outbox_corrupted")
        raw = _journal_payload(packet)
        if len(raw) != done["size"] or not hmac.compare_digest(
                hashlib.sha256(raw).hexdigest(), done["sha256"]):
            raise relay_client.RelayError("Telegram ACK не совпадает с журнальным пакетом.",
                                          code="outbox_corrupted")
        db.conn.execute("UPDATE relay_journal_packets SET telegram_confirmed=1 WHERE id=?",
                        (packet["id"],))
        confirmed += len(relay_sync._packet_items(packet))
    db.conn.commit()
    return confirmed


def _decode_journal(key, payload, author):
    try:
        text = payload.decode("ascii")
    except (UnicodeDecodeError, AttributeError):
        raise relay_client.RelayError("Журнал Telegram должен содержать sealed ASCII JSONL.",
                                      code="invalid_entry") from None
    if not text.endswith("\n") or "\r" in text:
        raise relay_client.RelayError("Журнал Telegram должен заканчиваться переводом строки LF.",
                                      code="invalid_entry")
    lines = text.splitlines()
    if not lines or len(lines) > relay_sync.MAX_ENTRIES or any(not line for line in lines):
        raise relay_client.RelayError("Некорректный JSONL-пакет Telegram.", code="invalid_entry")
    decoded = []
    for data in lines:
        if len(data.encode("ascii")) > relay_sync.MAX_ENTRY_BYTES:
            raise relay_client.RelayError("Строка журнала Telegram превышает 1 МиБ.",
                                          code="payload_too_large")
        try:
            entry = relay_sync._unseal(key, data)
            entry_id = entry.get("eid") if isinstance(entry, dict) else None
            checked = relay_sync._decode_v2(key, author, entry_id, data)
        except relay_client.RelayError:
            raise
        decoded.append((entry_id, data, relay_sync._digest(data), checked))
    return decoded


def _apply_journal_tx(conn, key, payload, manifest):
    """Применить весь JSONL в транзакции apply_incoming, без commit/rollback."""
    author = manifest["node_id"]
    decoded = _decode_journal(key, payload, author)
    state = relay_sync._cursor_row(conn, CHANNEL, author)
    last_q = int(state["last_q"])
    pending, applied = [], 0
    now = time.time()
    sync._set_flag(conn, "applying", 1)
    for entry_id, data, digest, entry in decoded:
        q = int(entry["q"])
        old = conn.execute("SELECT * FROM relay_entry_dedup WHERE eid=?", (entry_id,)).fetchone()
        if old is not None and (old["node"] != author or int(old["q"]) != q or
                                not hmac.compare_digest(old["sha256"], digest)):
            raise relay_client.RelayError("Тот же eid получен с другим автором, q или hash.",
                                          code="eid_conflict")
        if q > last_q + 1:
            raise relay_client.RelayError("Обнаружен пропуск q; набор сохранён до недостающего пакета.",
                                          code="journal_q_gap")
        if old is not None:
            if q == last_q + 1:
                last_q = q
            continue
        if q <= last_q:
            raise relay_client.RelayError("Повтор q с другим eid отклонён.", code="journal_q_replay")
        try:
            applied += int(bool(sync.apply_entry(conn, entry)))
        except sync.Unresolved:
            pending.append(json.dumps(entry, ensure_ascii=False))
        conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES(?,?,?,?)",
                     (entry_id, author, q, digest))
        last_q = q
    if pending:
        conn.executemany("INSERT INTO sync_pending(entry,added,first) VALUES(?,?,?)",
                         [(raw, now, now) for raw in pending])
    conn.execute("UPDATE relay_cursors SET cursor=?,last_q=? WHERE channel=? AND node_id=?",
                 (last_q, last_q, CHANNEL, author))
    sync._set_flag(conn, "applying", None)
    return applied


def _apply_command_tx(conn, key, payload, manifest):
    try:
        sealed = payload.decode("ascii")
    except (UnicodeDecodeError, AttributeError):
        raise relay_client.RelayError("Команда Telegram должна быть sealed ASCII-строкой.",
                                      code="invalid_command") from None
    if not sealed or "\n" in sealed or "\r" in sealed or len(payload) > 256 * 1024:
        raise relay_client.RelayError("Некорректный размер или формат команды Telegram.",
                                      code="invalid_command")
    command_id, author, data, entry = relay_sync._decode_command(key, {
        "command_id": manifest["upload_id"], "author_node": manifest["node_id"], "entry": sealed,
    })
    digest = relay_sync._digest(data)
    old = conn.execute("SELECT * FROM relay_command_dedup WHERE command_id=?", (command_id,)).fetchone()
    if old is not None:
        if old["author_node"] != author or not hmac.compare_digest(old["sha256"], digest):
            raise relay_client.RelayError("command_id повторён с другим автором или hash.",
                                          code="command_conflict")
        return 0
    now = time.time()
    sync._set_flag(conn, "applying", 1)
    try:
        if sync.apply_entry(conn, entry):
            applied = 1
        else:
            applied = 0
    except sync.Unresolved:
        conn.execute("INSERT INTO sync_pending(entry,added,first) VALUES(?,?,?)",
                     (json.dumps(entry, ensure_ascii=False), now, now))
        applied = 0
    conn.execute("INSERT INTO relay_command_dedup(command_id,author_node,sha256) VALUES(?,?,?)",
                 (command_id, author, digest))
    state = relay_sync._cursor_row(conn, COMMANDS_CHANNEL, author)
    cursor = int(state["cursor"]) + 1
    conn.execute("UPDATE relay_cursors SET cursor=? WHERE channel=? AND node_id=?",
                 (cursor, COMMANDS_CHANNEL, author))
    sync._set_flag(conn, "applying", None)
    return applied


def drain(db, key=None, now=None):
    """Разобрать все полные наборы; q-gap не отклоняет и не применяет часть пакета."""
    _require_shared(db)
    install(db)
    key = key or sync.key_of(db)
    sync._prepare(db.conn)
    applied = 0
    rows = db.conn.execute(
        "SELECT * FROM telegram_incoming WHERE state='collecting' ORDER BY created_at,transfer_id").fetchall()
    for row in rows:
        if row["parts"] != db.conn.execute(
                "SELECT COUNT(*) FROM telegram_parts WHERE transfer_id=?", (row["transfer_id"],)).fetchone()[0]:
            continue
        current = time.time() if now is None else float(now)
        box = []

        def callback(raw, manifest):
            _require_shared(db)
            if manifest["kind"] == "journal":
                box.append(_apply_journal_tx(db.conn, key, raw, manifest))
            elif manifest["kind"] == "command":
                box.append(_apply_command_tx(db.conn, key, raw, manifest))
            else:
                raise ts.TelegramError(
                    "Снимки Telegram на ПК сохранены, но бизнес-применение снимка телефона не поддерживается.",
                    "snapshot_unsupported")

        try:
            result = ts.apply_incoming(db.conn, row["transfer_id"], callback, now=current)
        except relay_client.RelayError as error:
            if error.code == "journal_q_gap":
                db.set_setting("tg_sync_q_gap", row["node_id"])
                continue
            ts.reject_incoming(db.conn, row["transfer_id"], now=current)
            db.set_setting("tg_sync_last_error", error.code)
            continue
        except ts.TelegramError as error:
            ts.reject_incoming(db.conn, row["transfer_id"], now=current)
            db.set_setting("tg_sync_last_error", error.code)
            continue
        if result is not None:
            applied += box[0] if box else 0
            db.set_setting("tg_sync_q_gap", "")
    return applied


def receive_document(bot, message):
    """Принять CourtMonitor-документ в уже работающем Bot.handle."""
    if not isinstance(message, dict) or not _allowed(bot.db, "journal"):
        return False
    chat, sender = message.get("chat") or {}, message.get("from") or {}
    try:
        expected_chat = configured_chat_id(bot.db)
    except relay_client.RelayError:
        return False
    if chat.get("type") != "private" or str(chat.get("id")) != expected_chat:
        return False
    if not bot.is_owner(sender.get("id")):
        return False
    document = message.get("document")
    if not isinstance(document, dict) or not isinstance(document.get("file_id"), str):
        return False
    name = document.get("file_name")
    if not isinstance(name, str):
        return False
    manifest_match = MANIFEST_NAME.fullmatch(name)
    part_match = PART_NAME.fullmatch(name)
    if manifest_match is None and part_match is None:
        return False
    transfer_id = (manifest_match or part_match).group(1)
    install(bot.db)
    existing = bot.db.conn.execute("SELECT * FROM telegram_incoming WHERE transfer_id=?",
                                   (transfer_id,)).fetchone()
    if existing is not None and existing["state"] in ("applied", "rejected"):
        return True
    if not _allowed(bot.db, "journal"):
        return False
    if manifest_match is not None:
        raw = bot.api.download_file(document["file_id"], ts.MAX_MANIFEST_BYTES)
        if not _allowed(bot.db, "journal"):
            return False
        ts.receive_manifest(bot.db.conn, transfer_id, raw)
    else:
        if existing is None or existing["state"] != "collecting":
            raise ts.TelegramError("Часть получена до manifest.", "manifest_required")
        index = int(part_match.group(2))
        manifest = ts.parse_manifest(bytes(existing["manifest"]), transfer_id)
        raw = bot.api.download_file(document["file_id"], ts.expected_part_size(manifest, index))
        if not _allowed(bot.db, "journal"):
            return False
        ts.receive_part(bot.db.conn, transfer_id, index, raw)
    drain(bot.db)
    return True


def _save_snapshot_meta(db, transfer, digest, generated):
    db.conn.execute(
        "INSERT INTO telegram_snapshot_meta(transfer_id,node_id,upload_id,digest,generated,created_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(node_id,upload_id) DO UPDATE SET digest=excluded.digest,"
        "generated=excluded.generated", (transfer.transfer_id, transfer.node_id, transfer.upload_id,
                                        digest, generated, time.time()))
    db.conn.commit()


def _snapshot_digest_v2(snap):
    """Digest вычислялся до добавления v2 transport-полей; generated игнорируется."""
    body = dict(snap)
    body["v"] = 1
    body.pop("snapshot_seq", None)
    body.pop("generated_utc", None)
    return mobile._snapshot_digest(body)


def _recover_snapshot_meta(db, key):
    rows = db.conn.execute(
        "SELECT o.* FROM telegram_outbox o LEFT JOIN telegram_snapshot_meta m "
        "ON m.transfer_id=o.transfer_id WHERE o.kind='snapshot' AND m.transfer_id IS NULL").fetchall()
    for row in rows:
        try:
            snap = mobile.unpack(key, bytes(row["payload"]))
        except Exception:
            raise relay_client.RelayError("Локальный Telegram-снимок повреждён.", code="outbox_corrupted") from None
        if not isinstance(snap, dict) or snap.get("v") != 2 or snap.get("node") != row["node_id"]:
            raise relay_client.RelayError("Локальный Telegram-снимок имеет неверный конверт.",
                                          code="outbox_corrupted")
        transfer = ts.Transfer(row["transfer_id"], row["kind"], row["node_id"], row["upload_id"],
                               bytes(row["payload"]), row["size"], row["sha256"], row["parts"])
        _save_snapshot_meta(db, transfer, _snapshot_digest_v2(snap), str(snap.get("generated") or ""))


def _record_completed_snapshots(db):
    rows = db.conn.execute(
        "SELECT c.upload_id,c.node_id,m.digest,m.generated FROM telegram_completed c "
        "JOIN telegram_snapshot_meta m ON m.transfer_id=c.transfer_id "
        "WHERE c.kind='snapshot' ORDER BY c.completed_at,c.transfer_id").fetchall()
    for row in rows:
        db.set_setting("mobile_digest", row["digest"])
        if row["generated"]:
            db.set_setting("mobile_last", row["generated"])


def publish_snapshot(db, key=None, force=False, sender=None, limiter=None):
    """Сначала отправить сохранённые снимки, затем создать не более одного снимка."""
    _require_snapshot(db)
    install(db)
    ready(db)
    key = key or sync.key_of(db)
    node = sync.node_id(db)
    _recover_snapshot_meta(db, key)
    result = flush(db, sender=sender, limiter=limiter, force=force, snapshot_only=True)
    _record_completed_snapshots(db)
    if db.conn.execute("SELECT 1 FROM telegram_outbox WHERE kind='snapshot' LIMIT 1").fetchone():
        return True if result["transfers"] else None
    snap = mobile.build(db)
    snap["relay_peers"] = mobile._relay_peers(db)
    digest = mobile._snapshot_digest(snap)
    if not force and db.get_setting("mobile_digest", "") == digest:
        return None
    snap["v"] = 2
    snap["snapshot_seq"] = relay_channel.next_snapshot_seq(db, node)
    snap["generated_utc"] = int(time.time() * 1000)
    blob = mobile.pack(key, snap)
    transfer = ts.make_transfer("snapshot", node, str(__import__("uuid").uuid4()), blob)
    _require_snapshot(db)
    ts.enqueue(db, transfer)
    _save_snapshot_meta(db, transfer, digest, snap["generated"])
    db.set_setting("mobile_digest", digest)
    result = flush(db, sender=sender, limiter=limiter, force=force, snapshot_only=True)
    _record_completed_snapshots(db)
    return True if result["transfers"] else None


def publish_delivery(db, item, key=None, sender=None, limiter=None):
    """Fallback теми же payload/upload_id, которые получены от relay Delivery."""
    _require_snapshot(db)
    install(db)
    ready(db)
    key = key or sync.key_of(db)
    _recover_snapshot_meta(db, key)
    result = flush(db, sender=sender, limiter=limiter, snapshot_only=True)
    _record_completed_snapshots(db)
    if db.conn.execute("SELECT 1 FROM telegram_outbox WHERE kind='snapshot' LIMIT 1").fetchone():
        return True if result["transfers"] else None
    transfer = ts.make_transfer("snapshot", item.node, item.upload_id, item.payload)
    _require_snapshot(db)
    ts.enqueue(db, transfer)
    _save_snapshot_meta(db, transfer, item.digest, item.generated)
    db.set_setting("mobile_digest", item.digest)
    result = flush(db, sender=sender, limiter=limiter, snapshot_only=True)
    _record_completed_snapshots(db)
    complete = db.conn.execute(
        "SELECT 1 FROM telegram_completed WHERE kind='snapshot' AND upload_id=? AND node_id=?",
        (item.upload_id, item.node)).fetchone()
    if complete is not None:
        if item.generated:
            db.set_setting("mobile_last", item.generated)
        return True
    return True if result["transfers"] else None


def run_once(db, sender=None, limiter=None, now=None, force=False):
    """Исходящий журнал и приём сохранённых документов без relay/legacy вызовов."""
    _require_shared(db)
    install(db)
    ready(db)
    key = sync.key_of(db)
    sync._prepare(db.conn)
    applied = drain(db, key=key, now=now)
    flush(db, sender=sender, limiter=limiter, now=now, force=force)
    _confirm_journals(db)
    exported = relay_sync._enqueue(db, key)
    _enqueue_journals(db)
    flush(db, sender=sender, limiter=limiter, now=now, force=force)
    _confirm_journals(db)
    applied += drain(db, key=key, now=now)
    _require_shared(db)
    done, _stats = sync._retry_pending(db.conn)
    applied += done
    pending = db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0]
    pending_old, _oldest = sync._pending_old(db.conn)
    if exported or applied:
        db.set_setting("sync_last", time.strftime("%Y-%m-%d %H:%M:%S"))
    return {"exported": exported, "applied": applied, "tables": {},
            "pending": pending, "pending_old": pending_old}


def claim(db, slot):
    """Без heartbeat lease выполняет команду только явно назначенный primary."""
    if not selected(db) or not _allowed(db, "journal"):
        return "wait"
    if LIC.enabled(db):
        from . import role as ROLE
        primary = ROLE.assigned_primary(db)
        if primary and primary == LIC.install_id(db):
            return "won"
    return "wait"
