"""Telegram manifest/chunks, persistent outbox и pacing; внешняя сеть не используется."""
import hashlib
import json
import sqlite3
import uuid
from types import SimpleNamespace

import pytest

from courtmon import telegram_sync as ts
from courtmon.db import Database
from courtmon.tg_api import TgApi, TgError


class Clock:
    def __init__(self, value=1000.0):
        self.value = float(value)
        self.sleeps = []

    def __call__(self):
        return self.value

    def sleep(self, delay):
        assert delay > 0
        self.sleeps.append(delay)
        self.value += delay


def transfer(payload=b"encrypted", kind="snapshot", upload=None, transfer_id=None):
    return ts.make_transfer(kind, "pc-node", upload or str(uuid.uuid4()), payload, transfer_id)


def test_exact_manifest_parts_and_repeated_document_bytes(monkeypatch):
    monkeypatch.setattr(ts, "PART_SIZE", 4)
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 16)
    item = transfer(b"0123456789", transfer_id=str(uuid.uuid4()).upper())
    assert item.parts == 3 and item.document_count == 4
    assert item.manifest == {
        "v": 2, "kind": "snapshot", "node_id": "pc-node", "upload_id": item.upload_id,
        "size": 10, "sha256": hashlib.sha256(b"0123456789").hexdigest(), "parts": 3,
    }
    name, manifest = item.document(0)
    assert name == f"courtmon-{item.transfer_id}.json"
    assert ts.parse_manifest(manifest, item.transfer_id) == item.manifest
    assert [item.document(i) for i in range(4)] == [item.document(i) for i in range(4)]
    assert [item.document(i)[1] for i in range(1, 4)] == [b"0123", b"4567", b"89"]
    assert item.document(2)[0].endswith("-0002.bin")
    assert "0123456789" not in repr(item)


def test_manifest_rejects_unknown_fields_bad_numbers_node_and_ids(monkeypatch):
    item = transfer()
    good = item.manifest
    bad_values = [
        {"extra": 1}, {"v": 1}, {"v": True}, {"kind": "text"}, {"node_id": "bad node"},
        {"upload_id": "not-uuid"}, {"size": 0}, {"size": True}, {"parts": 0},
        {"parts": 2}, {"sha256": "AB" * 32}, {"sha256": "x"},
    ]
    for patch in bad_values:
        value = dict(good)
        value.update(patch)
        with pytest.raises(ts.TelegramError):
            ts.parse_manifest(json.dumps(value).encode())
    value = dict(good)
    value.pop("size")
    with pytest.raises(ts.TelegramError):
        ts.parse_manifest(json.dumps(value).encode())
    with pytest.raises(ts.TelegramError):
        ts.parse_manifest(b"not-json")


def test_object_limits_and_command_identifier(monkeypatch):
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 4)
    with pytest.raises(ts.TelegramError) as caught:
        transfer(b"12345")
    assert caught.value.code == "payload_too_large"
    with pytest.raises(ts.TelegramError):
        transfer(b"")
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 100)
    command_id = uuid.uuid4().hex
    command = transfer(b"sealed-command", kind="command", upload=command_id)
    assert command.upload_id == command_id
    with pytest.raises(ts.TelegramError):
        transfer(b"sealed", upload=uuid.uuid4().hex)


def test_assembly_dedup_missing_extra_conflict_digest_and_retention():
    item = transfer(b"complete-ciphertext")
    assembly = ts.Assembly(item.transfer_id, item.manifest_bytes, now=100)
    assert assembly.add_part(1, item.payload, now=101) is True
    assert assembly.add_part(1, item.payload, now=102) is False
    assert assembly.add_manifest(item.manifest_bytes, now=102) is False
    assert assembly.assemble() == item.payload
    with pytest.raises(ts.TelegramError):
        assembly.add_part(1, b"different-ciphertext")
    with pytest.raises(ts.TelegramError):
        assembly.add_part(2, b"extra")
    with pytest.raises(ts.TelegramError):
        assembly.add_manifest(b"{}")

    incomplete = ts.Assembly(str(uuid.uuid4()), transfer().manifest_bytes, now=100)
    with pytest.raises(ts.TelegramError) as caught:
        incomplete.assemble()
    assert caught.value.code == "incomplete_transfer"
    damaged = ts.Assembly(str(uuid.uuid4()), item.manifest_bytes, now=100)
    damaged.add_part(1, item.payload)
    damaged.manifest["sha256"] = "0" * 64
    with pytest.raises(ts.TelegramError) as caught:
        damaged.assemble()
    assert caught.value.code == "object_mismatch"

    values = {"old": incomplete, "fresh": assembly}
    incomplete.updated_at = 100
    assembly.updated_at = 200
    assert ts.cleanup(values, now=100 + ts.RETENTION_SECONDS + 1) == 1
    assert set(values) == {"fresh"}


def test_part_size_must_match_manifest_even_before_whole_digest():
    item = transfer(b"1234")
    assembly = ts.Assembly(item.transfer_id, item.manifest_bytes)
    with pytest.raises(ts.TelegramError) as caught:
        assembly.add_part(1, b"123")
    assert caught.value.code == "part_mismatch"


def test_rate_limiter_one_per_second_twenty_per_minute_and_persistent_history(tmp_path):
    clock = Clock()
    limiter = ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep)
    for _ in range(22):
        limiter.wait()
    times = list(limiter.events)
    assert all(b - a >= 1 for a, b in zip(times, times[1:]))
    assert len([t for t in times if clock.value - t < 60]) <= 20
    assert max(clock.sleeps) >= 40

    db = Database(tmp_path / "rate.db")
    try:
        ts.install(db.conn)
        clock = Clock()
        first = ts.DocumentRateLimiter(db, "private-chat", clock, clock.sleep)
        for _ in range(20):
            first.wait()
        second = ts.DocumentRateLimiter(db, "private-chat", clock, clock.sleep)
        second.wait()
        assert clock.value >= 1060
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_send_times").fetchone()[0] <= 20
    finally:
        db.conn.close()


def test_outbox_survives_restart_and_resumes_same_documents(tmp_path):
    path = tmp_path / "outbox.db"
    db = Database(path)
    item = transfer()
    assert ts.enqueue(db, item, now=10) is True
    assert ts.enqueue(db, item, now=11) is False
    sent = []
    clock = Clock()
    limiter = ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep)
    first = ts.flush(db, "private", lambda chat, name, data: sent.append((chat, name, data)),
                     limiter, max_documents=1, now=20)
    assert first["sent"] == 1 and first["pending"] == 1
    assert db.conn.execute("SELECT next_document FROM telegram_outbox").fetchone()[0] == 1
    db.conn.close()

    reopened = Database(path)
    try:
        result = ts.flush(reopened, "private", lambda chat, name, data: sent.append((chat, name, data)),
                          limiter, max_documents=1, now=30)
        assert result["sent"] == 1 and result["transfers"] == 1 and result["pending"] == 0
        assert sent[0][1:] == item.document(0) and sent[1][1:] == item.document(1)
    finally:
        reopened.conn.close()


def test_lost_http_ack_repeats_same_name_and_bytes(tmp_path):
    db = Database(tmp_path / "lost.db")
    item = transfer()
    ts.enqueue(db, item, now=1)
    sent = []
    fail = [True]

    def sender(_chat, name, data):
        sent.append((name, data))
        if fail and fail.pop(0):
            raise TgError("timeout after Telegram commit", code="network_error")

    clock = Clock()
    limiter = ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep)
    failed = ts.flush(db, "private", sender, limiter, now=100)
    assert failed["error"] == "network_error" and failed["pending"] == 1
    recovered = ts.flush(db, "private", sender, limiter, max_documents=1, now=101)
    assert recovered["sent"] == 1
    assert sent[0] == sent[1] == item.document(0)
    db.conn.close()


def test_retry_after_and_flood_wait_block_head_without_tight_retry(tmp_path):
    db = Database(tmp_path / "retry.db")
    first, second = transfer(), transfer()
    ts.enqueue(db, first, now=1)
    ts.enqueue(db, second, now=2)
    calls = []

    def limited(_chat, name, _data):
        calls.append(name)
        raise TgError("Too Many Requests", status=429, code="rate_limited", retry_after=17)

    clock = Clock()
    limiter = ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep)
    result = ts.flush(db, "private", limited, limiter, now=100)
    assert result["error"] == "rate_limited" and result["retry_after"] == 17
    row = db.conn.execute("SELECT next_attempt,next_document FROM telegram_outbox ORDER BY id").fetchone()
    assert tuple(row) == (117, 0)
    assert ts.flush(db, "private", limited, limiter, now=116)["sent"] == 0
    assert len(calls) == 1 and second.upload_id not in calls[0]
    assert ts.retry_after(TgError("FLOOD_WAIT_9")) == 9
    db.conn.close()


def test_order_is_strict_and_permanent_error_does_not_skip_head(tmp_path):
    db = Database(tmp_path / "order.db")
    first, second = transfer(), transfer()
    ts.enqueue(db, first, now=1)
    ts.enqueue(db, second, now=2)
    sent = []
    clock = Clock()
    ts.flush(db, "private", lambda _chat, name, data: sent.append((name, data)),
             ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep), now=100)
    assert sent == [first.document(0), first.document(1), second.document(0), second.document(1)]

    ts.enqueue(db, transfer(), now=3)
    denied = ts.flush(db, "private", lambda *_args: (_ for _ in ()).throw(
        TgError("Unauthorized", status=401, code="unauthorized")), now=200)
    assert denied["error"] == "unauthorized" and denied["retry_after"] is None
    row = db.conn.execute("SELECT next_attempt,next_document FROM telegram_outbox").fetchone()
    assert row["next_attempt"] is None and row["next_document"] == 0
    assert ts.flush(db, "private", lambda *_args: None, now=1000)["sent"] == 0
    db.conn.close()


def test_bot_api_exposes_retry_after_without_leaking_token():
    token = "123456:" + "a" * 20
    api = TgApi(token, api_base="https://telegram.test")
    response = SimpleNamespace(status_code=429, json=lambda: {
        "ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 23},
    })
    api.s = SimpleNamespace(post=lambda *_args, **_kwargs: response)
    with pytest.raises(TgError) as caught:
        api.call("sendDocument", chat_id="private")
    assert caught.value.status == 429 and caught.value.retry_after == 23
    assert caught.value.code == "rate_limited" and ts.retry_after(caught.value) == 23
    assert token not in str(caught.value)


def test_completed_transfer_is_not_enqueued_again(tmp_path):
    db = Database(tmp_path / "completed.db")
    item = transfer()
    try:
        assert ts.enqueue(db, item, now=1) is True
        clock = Clock()
        result = ts.flush(db, "private", lambda *_args: None,
                          ts.DocumentRateLimiter(clock=clock, sleep=clock.sleep), now=2)
        assert result["transfers"] == 1 and result["pending"] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_completed").fetchone()[0] == 1
        assert ts.enqueue(db, item, now=3) is False
        assert db.conn.execute("SELECT COUNT(*) FROM telegram_outbox").fetchone()[0] == 0
        changed = ts.make_transfer(item.kind, item.node_id, item.upload_id, b"changed", item.transfer_id)
        with pytest.raises(ts.TelegramError) as caught:
            ts.enqueue(db, changed, now=4)
        assert caught.value.code == "idempotency_conflict"
    finally:
        db.conn.close()


def test_persistent_incoming_reverse_order_restart_and_idempotent_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "PART_SIZE", 4)
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 16)
    path = tmp_path / "incoming.db"
    item = transfer(b"0123456789")
    conn = sqlite3.connect(path)
    ts.install(conn)
    assert ts.receive_manifest(conn, item.transfer_id, item.manifest_bytes, now=1) == "created"
    assert ts.receive_manifest(conn, item.transfer_id, item.manifest_bytes, now=2) == "duplicate"
    for index in range(item.parts, 0, -1):
        assert ts.receive_part(conn, item.transfer_id, index, item.document(index)[1], now=3) == "created"
    assert ts.receive_part(conn, item.transfer_id, 1, item.document(1)[1], now=4) == "duplicate"
    conn.close()

    conn = sqlite3.connect(path)
    ts.install(conn)
    try:
        assert ts.assemble_incoming(conn, item.transfer_id) == item.payload
        conn.execute("CREATE TABLE applied_marker(value TEXT)")
        conn.commit()
        applied = []
        manifest = ts.apply_incoming(
            conn, item.transfer_id,
            lambda raw, meta: (conn.execute("INSERT INTO applied_marker(value) VALUES(?)", (meta["upload_id"],)),
                               applied.append(raw)), now=5)
        assert manifest == item.manifest and applied == [item.payload]
        assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM applied_marker").fetchone()[0] == 1
        assert ts.apply_incoming(conn, item.transfer_id,
                                 lambda *_: pytest.fail("повторное применение"), now=6) is None
        with pytest.raises(ts.TelegramError) as caught:
            ts.assemble_incoming(conn, item.transfer_id)
        assert caught.value.code == "already_applied"
    finally:
        conn.close()


def test_persistent_incoming_rejects_conflicts_missing_and_bad_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "PART_SIZE", 4)
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 16)
    conn = sqlite3.connect(tmp_path / "incoming-errors.db")
    ts.install(conn)
    item = transfer(b"0123456789")
    try:
        ts.receive_manifest(conn, item.transfer_id, item.manifest_bytes, now=1)
        changed_manifest = json.dumps(item.manifest, ensure_ascii=False, indent=2).encode()
        with pytest.raises(ts.TelegramError) as caught:
            ts.receive_manifest(conn, item.transfer_id, changed_manifest, now=2)
        assert caught.value.code == "manifest_conflict"
        with pytest.raises(ts.TelegramError):
            ts.receive_part(conn, item.transfer_id, item.parts + 1, b"extra", now=2)
        with pytest.raises(ts.TelegramError):
            ts.receive_part(conn, item.transfer_id, 1, b"bad", now=2)
        ts.receive_part(conn, item.transfer_id, 1, item.document(1)[1], now=2)
        with pytest.raises(ts.TelegramError) as caught:
            ts.receive_part(conn, item.transfer_id, 1, b"XXXX", now=3)
        assert caught.value.code == "part_conflict"
        called = []
        with pytest.raises(ts.TelegramError) as caught:
            ts.apply_incoming(conn, item.transfer_id, lambda *args: called.append(args), now=4)
        assert caught.value.code == "incomplete_transfer" and not called

        bad = dict(item.manifest, sha256="0" * 64)
        other = transfer(b"abcdefghij", upload=str(uuid.uuid4()), transfer_id=str(uuid.uuid4()))
        bad["upload_id"] = other.upload_id
        bad["sha256"] = "0" * 64
        raw = json.dumps(bad, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        other_id = other.transfer_id
        ts.receive_manifest(conn, other_id, raw, now=5)
        for index in range(1, other.parts + 1):
            ts.receive_part(conn, other_id, index, other.document(index)[1], now=5)
        with pytest.raises(ts.TelegramError) as caught:
            ts.apply_incoming(conn, other_id, lambda *args: called.append(args), now=6)
        assert caught.value.code == "object_mismatch" and not called
    finally:
        conn.close()


def test_persistent_cleanup_ttl_and_callback_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "PART_SIZE", 4)
    monkeypatch.setattr(ts, "MAX_OBJECT_BYTES", 16)
    conn = sqlite3.connect(tmp_path / "incoming-ttl.db")
    ts.install(conn)
    item = transfer(b"0123456789")
    try:
        ts.receive_manifest(conn, item.transfer_id, item.manifest_bytes, now=100)
        ts.receive_part(conn, item.transfer_id, 1, item.document(1)[1], now=200)
        assert ts.cleanup_incoming(conn, now=200 + ts.RETENTION_SECONDS - 1) == 0
        assert ts.cleanup_incoming(conn, now=200 + ts.RETENTION_SECONDS) == 1
        assert conn.execute("SELECT COUNT(*) FROM telegram_incoming").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 0

        ts.receive_manifest(conn, item.transfer_id, item.manifest_bytes, now=1000)
        for index in range(1, item.parts + 1):
            ts.receive_part(conn, item.transfer_id, index, item.document(index)[1], now=1001)
        conn.execute("CREATE TABLE rollback_marker(value TEXT)")
        conn.commit()

        def fail(_raw, _manifest):
            conn.execute("INSERT INTO rollback_marker(value) VALUES('must rollback')")
            raise RuntimeError("application failed")

        with pytest.raises(RuntimeError):
            ts.apply_incoming(conn, item.transfer_id, fail, now=1002)
        assert conn.execute("SELECT COUNT(*) FROM rollback_marker").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == item.parts
        assert ts.assemble_incoming(conn, item.transfer_id) == item.payload
    finally:
        conn.close()


def test_bot_api_maps_permanent_status_without_exposing_description():
    api = TgApi.__new__(TgApi)
    api.token = "123456:" + "a" * 20
    api.base = "https://telegram.test"
    response = SimpleNamespace(status_code=401, json=lambda: {
        "ok": False, "description": "Unauthorized " + api.token,
    })
    api.s = SimpleNamespace(post=lambda *_args, **_kwargs: response)
    with pytest.raises(TgError) as caught:
        api.call("sendDocument")
    assert caught.value.status == 401 and caught.value.code == "auth_required"
    assert caught.value.retry_after is None
    assert api.token not in caught.value.description
