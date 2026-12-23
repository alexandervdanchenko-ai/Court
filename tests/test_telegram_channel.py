"""Production Telegram-канал: Bot API, persistent outbox и iOS JSONL без сети."""
import base64
import hashlib
import json
import time
import uuid
from types import SimpleNamespace

import pytest
import requests

from courtmon import mobile, relay_channel, relay_client, relay_sync, sync
from courtmon import telegram_channel as tc
from courtmon import telegram_sync as ts
from courtmon.bot import Bot
from courtmon.db import Database
from courtmon.tg_api import TgApi, TgError

KEY = b"T" * 32
CHAT = "123456789"


class NoLimit:
    def wait(self):
        return 0


def configure(path, mode="telegram", telegram=True):
    db = Database(path)
    db.set_setting("sync_node", "pc-node")
    db.set_setting("sync_name", "PC")
    db.set_setting("sync_key", base64.b64encode(KEY).decode("ascii"))
    db.set_setting("sync_channel", mode)
    db.set_setting("tg_sync_enabled", "1" if telegram else "0")
    db.set_setting("tg_sync_chat_id", CHAT)
    db.set_setting("tg_token", "123456:" + "a" * 20)
    sync._set_flag(db.conn, "on", 1)
    sync.install(db.conn)
    db.conn.commit()
    return db


def case(db, url="https://court.example/telegram"):
    court = db.conn.execute("SELECT id FROM courts ORDER BY id LIMIT 1").fetchone()[0]
    return db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026",
                         "court_id": court, "url": url, "client": "Иванов", "monitored": 1})


def entry(node="phone", q=1, gid=None, values=None, eid=None, table="settings"):
    return {"t": table, "g": gid or uuid.uuid4().hex,
            "ts": int(time.time() * 1000), "n": node,
            "v": values if values is not None else {"key": "check_times", "value": "08:00"},
            "eid": str(eid or uuid.uuid4()), "q": q}


def receive(db, transfer):
    ts.receive_manifest(db.conn, transfer.transfer_id, transfer.manifest_bytes, now=10)
    for index in range(1, transfer.parts + 1):
        ts.receive_part(db.conn, transfer.transfer_id, index, transfer.document(index)[1], now=11)


def journal_transfer(entries, upload_id=None):
    payload = ("\n".join(sync.seal(KEY, item) for item in entries) + "\n").encode("ascii")
    return ts.make_transfer("journal", "phone", upload_id or str(uuid.uuid4()), payload)


class DownloadResponse:
    def __init__(self, body=b"", status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}
        self.body = body
        self.closed = False

    def iter_content(self, size):
        assert size == 64 * 1024
        for offset in range(0, len(self.body), 3):
            yield self.body[offset:offset + 3]

    def close(self):
        self.closed = True


def download_api(path="documents/file.bin", size=None, response=None):
    api = TgApi.__new__(TgApi)
    api.token = "123456:" + "a" * 20
    api.base = "https://telegram.test"
    response = response or DownloadResponse(b"encrypted")
    calls = []
    api.s = SimpleNamespace(get=lambda *a, **kw: calls.append((a, kw)) or response)
    api.call = lambda method, **kw: {"file_id": kw["file_id"], "file_path": path,
                                    **({"file_size": size} if size is not None else {})}
    return api, response, calls


def test_download_file_success_limit_path_redirect_and_http():
    api, response, calls = download_api(size=9)
    assert api.download_file("file-1", 9) == b"encrypted"
    assert response.closed and calls[0][1]["allow_redirects"] is False
    assert calls[0][1]["stream"] is True
    assert calls[0][0][0] == f"https://telegram.test/file/bot{api.token}/documents/file.bin"

    for bad in ("../secret", "/absolute", "folder\\file", "folder//file", "https://evil.test/x"):
        api, _response, calls = download_api(path=bad)
        with pytest.raises(TgError) as caught:
            api.download_file("file", 100)
        assert caught.value.code == "invalid_response" and calls == []

    for response in (DownloadResponse(status=302), DownloadResponse(status=503)):
        api, response, _calls = download_api(response=response)
        with pytest.raises(TgError):
            api.download_file("file", 100)
        assert response.closed


def test_download_file_size_limits_and_token_scrub():
    api, _response, calls = download_api(size=100)
    with pytest.raises(TgError) as caught:
        api.download_file("file", 99)
    assert caught.value.code == "payload_too_large" and calls == []

    response = DownloadResponse(b"12345", headers={"Content-Length": "100"})
    api, response, _calls = download_api(response=response)
    with pytest.raises(TgError) as caught:
        api.download_file("file", 10)
    assert caught.value.code == "payload_too_large" and response.closed

    response = DownloadResponse(b"12345")
    api, response, _calls = download_api(response=response)
    with pytest.raises(TgError) as caught:
        api.download_file("file", 4)
    assert caught.value.code == "payload_too_large" and response.closed

    api = TgApi.__new__(TgApi)
    api.token = "123456:" + "a" * 20
    api.base = "https://telegram.test"
    api.call = lambda *_a, **_kw: {"file_id": "f", "file_path": "documents/f"}
    api.s = SimpleNamespace(get=lambda *_a, **_kw: (_ for _ in ()).throw(
        requests.RequestException("secret " + api.token)))
    with pytest.raises(TgError) as caught:
        api.download_file("f", 100)
    assert api.token not in str(caught.value) and caught.value.code == "network_error"


def test_manual_mobile_snapshot_exact_bytes_and_noop(tmp_path, monkeypatch):
    db = configure(tmp_path / "snapshot.db")
    sent = []
    monkeypatch.setattr(ts, "_sender", lambda db: lambda chat, name, raw: sent.append((chat, name, raw)))
    monkeypatch.setattr(ts, "DocumentRateLimiter", lambda *a, **kw: NoLimit())
    try:
        assert mobile.publish(db, force=True) is True
        assert len(sent) == 2 and all(item[0] == CHAT for item in sent)
        transfer_id = sent[0][1].split("courtmon-")[1].split(".json")[0]
        manifest = ts.parse_manifest(sent[0][2], transfer_id)
        assert manifest["kind"] == "snapshot" and manifest["node_id"] == "pc-node"
        snap = mobile.unpack(KEY, sent[1][2])
        assert snap["v"] == 2 and snap["snapshot_seq"] == 1
        assert db.get_setting("mobile_digest") == tc._snapshot_digest_v2(snap)
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_completed").fetchone()[0] == 1
        assert mobile.publish(db) is None and len(sent) == 2
        assert mobile._relay_peers(db) == {}
    finally:
        db.conn.close()


def current_snapshot_transfer(db):
    snap = mobile.build(db)
    snap["relay_peers"] = mobile._relay_peers(db)
    digest = mobile._snapshot_digest(snap)
    snap.update(v=2, snapshot_seq=1, generated_utc=123)
    blob = mobile.pack(KEY, snap)
    return ts.make_transfer("snapshot", "pc-node", str(uuid.uuid4()), blob), digest


def test_snapshot_crash_restart_recovers_meta_and_does_not_duplicate(tmp_path):
    path = tmp_path / "snapshot-restart.db"
    db = configure(path)
    item, digest = current_snapshot_transfer(db)
    ts.enqueue(db, item)                     # crash до metadata/mobile_digest
    expected = [item.document(i) for i in range(item.document_count)]
    assert db.get_setting("mobile_digest", "") != digest
    db.conn.close()

    reopened = Database(path)
    sent = []
    try:
        assert tc.publish_snapshot(reopened, sender=lambda _c, n, b: sent.append((n, b)), limiter=NoLimit()) is None
        assert sent == expected
        assert reopened.get_setting("mobile_digest") == digest
        assert reopened.conn.execute("SELECT COUNT(*) FROM telegram_completed").fetchone()[0] == 1
        assert reopened.conn.execute("SELECT COUNT(*) FROM telegram_snapshot_meta").fetchone()[0] == 1
    finally:
        reopened.conn.close()


def test_existing_snapshot_outbox_is_flushed_before_build(tmp_path, monkeypatch):
    db = configure(tmp_path / "pending-snapshot.db")
    item, _digest = current_snapshot_transfer(db)
    try:
        ts.enqueue(db, item)
        db.conn.execute("UPDATE telegram_outbox SET next_attempt=?", (time.time() + 3600,))
        db.conn.commit()
        monkeypatch.setattr(mobile, "build", lambda _db: pytest.fail("новый снимок создан до старой очереди"))
        assert tc.publish_snapshot(db, sender=lambda *_a: None, limiter=NoLimit()) is None
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_outbox WHERE kind='snapshot'").fetchone()[0] == 1
    finally:
        db.conn.close()


def test_manual_journal_exact_ios_jsonl_ack_restart_and_backfill(tmp_path):
    path = tmp_path / "journal.db"
    db = configure(path)
    case(db)
    sent = []
    sender = lambda _chat, name, raw: sent.append((name, raw))
    try:
        result = tc.run_once(db, sender=sender, limiter=NoLimit())
        assert result["exported"] > 0
        packets = db.conn.execute("SELECT * FROM relay_journal_packets ORDER BY id").fetchall()
        assert len(packets) == 1
        original = packets[0]["entries_json"]
        manifest = ts.parse_manifest(sent[0][1])
        payload = b"".join(raw for name, raw in sent[1:] if name.endswith(".bin"))
        assert manifest["kind"] == "journal" and manifest["upload_id"] == packets[0]["packet_id"]
        assert payload == tc._journal_payload(packets[0])
        assert payload.endswith(b"\n") and not payload.startswith(b"[")
        assert packets[0]["telegram_confirmed"] == 1 and packets[0]["confirmed"] == 0
        assert db.conn.execute("SELECT confirmed_seq FROM relay_authors WHERE node='pc-node'").fetchone()[0] == 0
        packet_id = packets[0]["packet_id"]
    finally:
        db.conn.close()

    db = Database(path)
    try:
        case_id = db.conn.execute("SELECT id FROM cases WHERE url LIKE 'https://court.example/%'").fetchone()[0]
        db.update_case_fields(case_id, notes="второй пакет")
        tc.run_once(db, sender=sender, limiter=NoLimit())
        packets = db.conn.execute("SELECT * FROM relay_journal_packets ORDER BY id").fetchall()
        assert len(packets) == 2 and packets[0]["packet_id"] == packet_id
        assert packets[0]["entries_json"] == original
        assert all(row["telegram_confirmed"] == 1 for row in packets)
        first_items = relay_sync._packet_items(packets[0])
        second_items = relay_sync._packet_items(packets[1])
        assert second_items[0]["q"] == first_items[-1]["q"] + 1
        assert packets[1]["base_seq"] is None       # Telegram ACK не стал relay base_seq
        before = len(sent)
        tc.run_once(db, sender=sender, limiter=NoLimit())
        assert len(sent) == before
    finally:
        db.conn.close()


def test_receive_ios_journal_and_cross_channel_dedup(tmp_path, monkeypatch):
    db = configure(tmp_path / "incoming-journal.db")
    try:
        first = entry(q=1, values={"key": "summary_time", "value": "09:15"})
        item = journal_transfer([first])
        receive(db, item)
        assert tc.drain(db) == 1
        assert db.get_setting("summary_time") == "09:15"
        cursor = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                 (tc.CHANNEL,)).fetchone()
        assert tuple(cursor) == (1, 1)
        assert ts.apply_incoming(db.conn, item.transfer_id, lambda *_: pytest.fail("повтор")) is None

        other = entry(q=2, values={"key": "check_times", "value": "10:00"})
        sealed = sync.seal(KEY, other)
        db.conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES(?,?,?,?)",
                        (other["eid"], "phone", 2, hashlib.sha256(sealed.encode("ascii")).hexdigest()))
        db.conn.execute("INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES(?,?,?,?)",
                        (relay_sync.CHANNEL, "phone", 42, 2))
        db.conn.commit()
        monkeypatch.setattr(sync, "apply_entry", lambda *_: pytest.fail("кросс-канальный дубль применён"))
        duplicate = ts.make_transfer("journal", "phone", str(uuid.uuid4()), (sealed + "\n").encode("ascii"))
        receive(db, duplicate)
        assert tc.drain(db) == 0
        assert db.get_setting("check_times") != "10:00"
        assert tuple(db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                     (tc.CHANNEL,)).fetchone()) == (2, 2)
        assert tuple(db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                     (relay_sync.CHANNEL,)).fetchone()) == (42, 2)
    finally:
        db.conn.close()


def test_q_gap_and_callback_failure_never_partially_apply(tmp_path, monkeypatch):
    db = configure(tmp_path / "q-gap.db")
    try:
        gid = uuid.uuid4().hex
        first = entry(q=1, gid=gid, values={"key": "summary_time", "value": "08:00"})
        second = entry(q=2, gid=gid, values={"key": "summary_time", "value": "09:00"})
        second["ts"] = first["ts"] + 1
        later = journal_transfer([second])
        receive(db, later)
        assert tc.drain(db) == 0
        assert db.get_setting("summary_time", "") == ""
        assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 0
        assert db.conn.execute("SELECT state FROM telegram_incoming WHERE transfer_id=?",
                               (later.transfer_id,)).fetchone()[0] == "collecting"

        earlier = journal_transfer([first])
        receive(db, earlier)
        tc.drain(db)
        tc.drain(db)                          # после q=1 сохранённый q=2 применяется отдельным проходом
        assert db.get_setting("summary_time") == "09:00"

        third = entry(q=3, values={"key": "check_times", "value": "10:00"})
        fourth = entry(q=4, values={"key": "summary_time", "value": "11:00"})
        both = journal_transfer([third, fourth])
        receive(db, both)
        original = sync.apply_entry
        seen = []

        def fail_second(conn, value):
            seen.append(value["q"])
            if len(seen) == 2:
                raise RuntimeError("injected")
            return original(conn, value)

        monkeypatch.setattr(sync, "apply_entry", fail_second)
        with pytest.raises(RuntimeError):
            tc.drain(db)
        assert db.get_setting("check_times") != "10:00" and db.get_setting("summary_time") == "09:00"
        assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup WHERE node='phone'").fetchone()[0] == 2
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_parts WHERE transfer_id=?",
                               (both.transfer_id,)).fetchone()[0] == both.parts
    finally:
        db.conn.close()


def test_incoming_command_and_rejected_snapshot(tmp_path):
    db = configure(tmp_path / "commands.db")
    command_id = uuid.uuid4().hex
    try:
        command = entry(q=1, gid=command_id, table="remote_commands", values={
            "kind": "check_all", "args": "{}", "status": "new", "result": "",
            "origin": "phone", "created_at": "2026-12-22 12:00:00", "done_at": None,
        })
        sealed = sync.seal(KEY, command)
        item = ts.make_transfer("command", "phone", command_id, sealed.encode("ascii"))
        receive(db, item)
        assert tc.drain(db) == 1
        assert db.conn.execute("SELECT COUNT(*) FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == 1
        assert db.conn.execute("SELECT COUNT(*) FROM relay_command_dedup").fetchone()[0] == 1

        snapshot = ts.make_transfer("snapshot", "phone", str(uuid.uuid4()), b"sealed-snapshot")
        receive(db, snapshot)
        assert tc.drain(db) == 0
        row = db.conn.execute("SELECT state FROM telegram_incoming WHERE transfer_id=?",
                              (snapshot.transfer_id,)).fetchone()
        assert row[0] == "rejected"
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_parts WHERE transfer_id=?",
                               (snapshot.transfer_id,)).fetchone()[0] == 1
        assert ts.receive_part(db.conn, snapshot.transfer_id, 1, snapshot.payload) == "rejected"
    finally:
        db.conn.close()


def test_bot_handle_document_same_polling_and_foreign_chat_ignored(tmp_path):
    db = configure(tmp_path / "bot.db")
    db.tg_add_user(123456789, "Владелец", "owner")
    item = journal_transfer([entry(q=1, values={"key": "summary_time", "value": "07:45"})])
    documents = {0: item.manifest_bytes, 1: item.payload}
    calls = []

    def download(file_id, limit):
        calls.append((file_id, limit))
        return documents[int(file_id)]

    bot = Bot.__new__(Bot)
    bot.db = db
    bot.api = SimpleNamespace(download_file=download,
                              send=lambda *_a, **_kw: pytest.fail("document не является командой"))
    bot.username = "courtbot"
    try:
        message = {"chat": {"id": int(CHAT), "type": "private"},
                   "from": {"id": int(CHAT)}, "document": {"file_id": "0", "file_name": item.document(0)[0]}}
        bot.handle({"message": message})
        message["document"] = {"file_id": "1", "file_name": item.document(1)[0]}
        bot.handle({"message": message})
        assert db.get_setting("summary_time") == "07:45"
        assert len(calls) == 2

        foreign = {"chat": {"id": 987654321, "type": "private"}, "from": {"id": 987654321},
                   "document": {"file_id": "0", "file_name": item.document(0)[0]}}
        bot.handle({"message": foreign})
        assert len(calls) == 2                 # ни getFile, ни второго getUpdates
        assert not hasattr(bot.api, "updates")
    finally:
        db.conn.close()


def test_relay_delivery_fallback_reuses_ciphertext_upload_id_and_ack(tmp_path):
    db = configure(tmp_path / "delivery.db", mode="auto")
    sent = []
    try:
        blob = b"exact-relay-ciphertext"
        item = relay_channel.Delivery("retry", str(uuid.uuid4()), "pc-node", blob,
                                      hashlib.sha256(blob).hexdigest(), "digest-1", "generated-1",
                                      relay_client.RelayError("down", status=503,
                                                             code="temporarily_unavailable"))
        assert tc.publish_delivery(db, item, key=KEY,
                                   sender=lambda _c, n, b: sent.append((n, b)), limiter=NoLimit()) is True
        manifest = ts.parse_manifest(sent[0][1])
        assert manifest["kind"] == "snapshot" and manifest["upload_id"] == item.upload_id
        assert sent[1][1] == blob
        assert db.get_setting("mobile_digest") == "digest-1"
        assert db.get_setting("mobile_last") == "generated-1"
        before = len(sent)
        assert tc.publish_delivery(db, item, key=KEY,
                                   sender=lambda _c, n, b: sent.append((n, b)), limiter=NoLimit()) is True
        assert len(sent) == before             # completed upload_id не отправляется заново
    finally:
        db.conn.close()


def test_auto_snapshot_first_relay_failure_legacy_second_telegram(tmp_path, monkeypatch):
    db = configure(tmp_path / "auto.db", mode="auto")
    item = None
    legacy, telegram = [], []
    try:
        blob = mobile.pack(KEY, {"v": 2, "node": "pc-node"})
        digest = hashlib.sha256(b"plain-digest").hexdigest()
        relay_channel.enqueue_snapshot(db, blob, "pc-node", digest, "2026-12-22 12:00:00")
        error = relay_client.RelayError("relay down", status=503, code="temporarily_unavailable")
        delivery = relay_channel.Delivery("retry", db.conn.execute(
            "SELECT upload_id FROM relay_outbox").fetchone()[0], "pc-node", blob,
            hashlib.sha256(blob).hexdigest(), digest, "2026-12-22 12:00:00", error)
        monkeypatch.setattr(relay_channel, "pending", lambda _db: True)
        monkeypatch.setattr(relay_channel, "flush", lambda *_a, **_kw: [delivery])
        monkeypatch.setattr(mobile, "_write_legacy", lambda *a: legacy.append(a) or True)
        monkeypatch.setattr(tc, "publish_delivery", lambda _db, value, key=None: telegram.append(value) or True)

        assert mobile._publish_relay(db, KEY, tmp_path, False, None, 0) is True
        assert len(legacy) == 1 and telegram == []
        assert db.get_setting(tc.FAILURES_SETTING) == "1"
        assert mobile._publish_relay(db, KEY, tmp_path, False, None, 0) is True
        assert len(legacy) == 1 and telegram == [delivery]
        assert db.get_setting(tc.FAILURES_SETTING) == "2"
    finally:
        db.conn.close()


def test_permanent_relay_errors_do_not_open_fallback(tmp_path):
    db = configure(tmp_path / "permanent.db", mode="auto")
    try:
        for error in (relay_client.RelayError("auth", status=401, code="auth_required"),
                      relay_client.RelayError("denied", status=403, code="access_denied"),
                      relay_client.RelayError("license", status=403, code="license_locked")):
            assert tc.relay_failed(db, error) == 0
            assert tc.should_fallback(db) is False
    finally:
        db.conn.close()


def test_legacy_has_no_telegram_tables_or_calls(tmp_path, monkeypatch):
    db = configure(tmp_path / "legacy.db", mode="", telegram=False)
    try:
        monkeypatch.setattr(mobile, "_write_legacy", lambda *a: True)
        monkeypatch.setattr(tc, "publish_snapshot", lambda *_a, **_kw: pytest.fail("Telegram вызван в legacy"))
        assert mobile.publish(db, rootp=tmp_path, force=True) is True
        tables = {row[0] for row in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert not any(name.startswith("telegram_") for name in tables)
    finally:
        db.conn.close()


def test_settings_transitions_wifi_telegram_and_validation(tmp_path):
    from courtmon.ui_settings import SettingsTab

    class Widget:
        def __init__(self, value):
            self.value = value

        def isChecked(self):
            return bool(self.value)

        def text(self):
            return str(self.value)

    db = configure(tmp_path / "ui.db", mode="wifi")
    db.set_setting("wifi_enabled", "1")
    tab = SimpleNamespace(db=db, tg_sync_on=Widget(True), tg_sync_chat=Widget(CHAT),
                          wifi_on=Widget(True), sync_dir=Widget(""),
                          svc=SimpleNamespace(wifi_stop=lambda: None))
    try:
        SettingsTab._tg_sync_save(tab)
        SettingsTab._wifi_save(tab)
        assert db.get_setting("sync_channel") == "auto"
        assert sync.enabled(db)
        tab.wifi_on.value = False
        SettingsTab._tg_sync_save(tab)
        SettingsTab._wifi_save(tab)
        assert db.get_setting("sync_channel") == "telegram" and sync.enabled(db)

        tab.tg_sync_on.value = False
        SettingsTab._tg_sync_save(tab)
        SettingsTab._wifi_save(tab)
        assert db.get_setting("sync_channel") == "" and not sync.enabled(db)
        tab.tg_sync_on.value = True
        tab.tg_sync_chat.value = "group:-100"
        with pytest.raises(ValueError):
            SettingsTab._tg_sync_save(tab)
    finally:
        db.conn.close()


def test_telegram_claim_requires_explicit_primary(tmp_path, monkeypatch):
    from courtmon import license as LIC
    from courtmon import role as ROLE

    db = configure(tmp_path / "claim.db")
    try:
        assert tc.claim(db, "cmd_1") == "wait"
        monkeypatch.setattr(LIC, "enabled", lambda _db: True)
        monkeypatch.setattr(LIC, "install_id", lambda _db: "install-a")
        monkeypatch.setattr(ROLE, "assigned_primary", lambda _db: "install-b")
        assert tc.claim(db, "cmd_2") == "wait"
        monkeypatch.setattr(ROLE, "assigned_primary", lambda _db: "install-a")
        assert tc.claim(db, "cmd_3") == "won"
    finally:
        db.conn.close()


def test_relay_packet_schema_migrates_without_losing_bytes(tmp_path):
    db = configure(tmp_path / "migration.db")
    try:
        db.conn.execute("CREATE TABLE relay_journal_packets(id INTEGER PRIMARY KEY,packet_id TEXT UNIQUE,"
                        "node TEXT,base_seq INTEGER,entries_json TEXT,sha256 TEXT,created_at REAL,"
                        "attempts INTEGER DEFAULT 0,next_attempt REAL,lease_until REAL,last_error TEXT DEFAULT '',"
                        "confirmed INTEGER DEFAULT 0,dual_written INTEGER DEFAULT 0)")
        db.conn.execute("INSERT INTO relay_journal_packets(packet_id,node,entries_json,sha256,created_at) "
                        "VALUES('p','n','[]','h',1)")
        db.conn.commit()
        relay_sync.install(db.conn)
        row = db.conn.execute("SELECT packet_id,entries_json,telegram_confirmed FROM relay_journal_packets").fetchone()
        assert tuple(row) == ("p", "[]", 0)
    finally:
        db.conn.close()


@pytest.fixture
def telegram_service(tmp_path, monkeypatch):
    from PySide6.QtCore import QCoreApplication
    from courtmon import resources
    from courtmon.paths import db_path
    from courtmon.service import Service

    monkeypatch.setenv("COURTMON_HOME", str(tmp_path / "home"))
    QCoreApplication.instance() or QCoreApplication([])
    db = configure(db_path(), mode="auto")
    service = Service(db)
    service.timer.stop()
    results = []
    service.synced.connect(results.append)

    def immediate(key, fn, name=None, kind=None, on_hung=None, timeout=None):
        fn()
        return True

    monkeypatch.setattr(service, "_submit", immediate)
    monkeypatch.setattr(service, "start_bot", lambda: "courtbot")
    monkeypatch.setattr(resources, "need", lambda *a, **kw: True)
    monkeypatch.setattr(resources, "remark_if_unchanged", lambda *a: None)
    mobile_calls = []
    monkeypatch.setattr(mobile, "publish", lambda db, rootp=None: mobile_calls.append(rootp) or True)
    yield service, results, mobile_calls
    service.timer.stop()
    service.web_stop()
    assert service.shutdown_tasks(10), service.task_status()
    service.db.conn.close()
    service.deleteLater()


def test_service_auto_second_temporary_failure_uses_telegram(telegram_service, monkeypatch):
    service, results, mobile_calls = telegram_service
    service.db.set_setting("sync_node", "me")
    monkeypatch.setattr(relay_channel, "ready", lambda _db: True)
    telegram_calls = []
    monkeypatch.setattr(tc, "run_once", lambda db: telegram_calls.append(db) or {
        "exported": 2, "applied": 1, "tables": {}, "pending": 0, "pending_old": 0,
    })
    error = relay_client.RelayError("relay unavailable", status=503, code="temporarily_unavailable")
    monkeypatch.setattr(relay_sync, "run_once", lambda *_a, **_kw: (_ for _ in ()).throw(error))

    assert service.sync_now() is True
    assert results[-1]["error"] == "relay unavailable"
    assert telegram_calls == [] and mobile_calls == []
    assert service.db.get_setting(tc.FAILURES_SETTING) == "1"

    assert service.sync_now() is True
    assert results[-1]["telegram_fallback"] is True
    assert results[-1]["host"] == results[-1]["me"] == "me"
    assert results[-1]["may_host"] is True and len(telegram_calls) == 1
    assert mobile_calls == [None]
    assert service.db.get_setting(tc.FAILURES_SETTING) == "2"

    monkeypatch.setattr(relay_sync, "run_once", lambda *_a, **_kw: {
        "exported": 0, "applied": 0, "tables": {}, "pending": 0, "pending_old": 0,
    })
    monkeypatch.setattr(relay_sync, "heartbeat", lambda *_a, **_kw: [])
    monkeypatch.setattr(relay_sync, "nodes", lambda *_a, **_kw: [])
    monkeypatch.setattr(sync, "bot_decision", lambda *_a: (None, False))
    assert service.sync_now() is True
    assert service.db.get_setting(tc.FAILURES_SETTING) == "0"


def test_service_manual_telegram_never_calls_legacy_or_relay(telegram_service, monkeypatch):
    service, results, mobile_calls = telegram_service
    service.db.set_setting("sync_channel", "telegram")
    service.db.set_setting("sync_node", "me")
    calls = []
    monkeypatch.setattr(tc, "run_once", lambda db: calls.append("telegram") or {
        "exported": 0, "applied": 0, "tables": {}, "pending": 0, "pending_old": 0,
    })
    for module, name in ((sync, "run_once"), (sync, "root"), (relay_sync, "run_once")):
        monkeypatch.setattr(module, name, lambda *_a, **_kw: pytest.fail("запрещённый канал вызван"))
    monkeypatch.setattr(relay_channel, "ready", lambda *_a: pytest.fail("relay readiness не нужна"))

    assert service.sync_enabled() is True
    assert service.sync_now() is True
    assert calls == ["telegram"] and mobile_calls == [None]
    assert results[-1]["host"] == results[-1]["me"] == "me"
    assert results[-1]["may_host"] is True
    assert service._claim("cmd_test") == "wait"


def test_mobile_does_not_hide_permanent_telegram_failure(tmp_path, monkeypatch):
    db = configure(tmp_path / "telegram-denied.db", mode="auto")
    try:
        db.set_setting(tc.FAILURES_SETTING, "2")
        blob = b"sealed"
        digest = hashlib.sha256(b"digest").hexdigest()
        error = relay_client.RelayError("relay down", status=503, code="temporarily_unavailable")
        delivery = relay_channel.Delivery("retry", str(uuid.uuid4()), "pc-node", blob,
                                          hashlib.sha256(blob).hexdigest(), digest, "now", error)
        monkeypatch.setattr(relay_channel, "pending", lambda _db: True)
        monkeypatch.setattr(relay_channel, "flush", lambda *_a, **_kw: [delivery])
        monkeypatch.setattr(mobile, "_write_legacy", lambda *_a: pytest.fail("legacy обошёл запрет Telegram"))
        monkeypatch.setattr(tc, "publish_delivery", lambda *_a, **_kw: (_ for _ in ()).throw(
            relay_client.RelayError("denied", status=403, code="access_denied")))
        with pytest.raises(relay_client.RelayError) as caught:
            mobile._publish_relay(db, KEY, tmp_path, False, None, 0)
        assert caught.value.code == "access_denied"
    finally:
        db.conn.close()


def test_snapshot_scope_does_not_send_or_apply_stale_shared_work(tmp_path):
    db = configure(tmp_path / "revoked.db")
    try:
        # Existing encrypted queue rows predate revocation; no payload discarded.
        out = ts.make_transfer("journal", "pc-node", str(uuid.uuid4()), b"sealed-fixture\n")
        command = ts.make_transfer("command", "pc-node", uuid.uuid4().hex, b"sealed-command")
        ts.enqueue(db, out)
        ts.enqueue(db, command)
        incoming = journal_transfer([entry()])
        receive(db, incoming)
        sync._set_flag(db.conn, "on", None)
        db.conn.commit()
        sent = []
        sender = lambda _c, name, raw: sent.append((name, raw))
        with pytest.raises(sync.SyncError):
            tc.run_once(db, sender=sender, limiter=NoLimit(), force=True)
        with pytest.raises(sync.SyncError):
            tc.drain(db)
        assert not sent
        assert db.conn.execute("SELECT state FROM telegram_incoming WHERE transfer_id=?",
                               (incoming.transfer_id,)).fetchone()[0] == "collecting"
        assert tc.publish_snapshot(db, key=KEY, force=True, sender=sender, limiter=NoLimit()) is True
        assert len(sent) == 2
        assert ts.parse_manifest(sent[0][1])["kind"] == "snapshot"
        queued = db.conn.execute("SELECT kind,next_document,lease_until FROM telegram_outbox ORDER BY id").fetchall()
        assert [tuple(row) for row in queued] == [("journal", 0, None), ("command", 0, None)]
        sync._set_flag(db.conn, "on", 1)
        db.conn.commit()
        sent.clear()
        tc.flush(db, sender=sender, limiter=NoLimit(), force=True)
        assert [ts.parse_manifest(raw)["kind"] for name,raw in sent if name.endswith(".json")] == ["journal", "command"]
        assert tc.drain(db) == 1
    finally:
        db.conn.close()


def test_shared_revoke_during_rate_limit_stops_before_send(tmp_path):
    db = configure(tmp_path / "revoke-during-limit.db")
    try:
        out = ts.make_transfer("journal", "pc-node", str(uuid.uuid4()), b"sealed-fixture\n")
        ts.enqueue(db, out)
        class Revoke:
            def wait(self):
                sync._set_flag(db.conn, "on", None)
                db.conn.commit()
        sent = []
        with pytest.raises(relay_client.RelayError) as err:
            tc.flush(db, sender=lambda *_: sent.append(1), limiter=Revoke(), force=True)
        assert err.value.code == "consent_required"
        assert not sent
        row = db.conn.execute("SELECT next_document,attempts,lease_until FROM telegram_outbox").fetchone()
        assert tuple(row) == (0, 0, None)
    finally:
        db.conn.close()


def test_disabled_and_commercial_never_download_telegram_documents(tmp_path, monkeypatch):
    from courtmon import license as LIC
    db = configure(tmp_path / "no-download.db")
    try:
        downloads = []
        bot = SimpleNamespace(db=db, is_owner=lambda _: True,
                              api=SimpleNamespace(download_file=lambda *_: downloads.append(1)))
        message = {"chat": {"type": "private", "id": int(CHAT)}, "from": {"id": 1},
                   "document": {"file_id": "file", "file_name": f"courtmon-{uuid.uuid4()}.json"}}
        sync._set_flag(db.conn, "on", None)
        db.conn.commit()
        assert tc.receive_document(bot, message) is False
        assert not downloads
        sync._set_flag(db.conn, "on", 1)
        db.conn.commit()
        monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
        assert tc.receive_document(bot, message) is False
        with pytest.raises(sync.SyncError):
            tc.publish_snapshot(db, key=KEY, sender=lambda *_: downloads.append(1))
        with pytest.raises(sync.SyncError):
            tc.run_once(db, sender=lambda *_: downloads.append(1))
        assert not downloads
    finally:
        db.conn.close()
