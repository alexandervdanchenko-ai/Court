"""Telegram-ядро: точные bytes, persistent outbox и защищённая сборка."""
import hashlib
import json
import sqlite3
import uuid

import pytest

from courtmon import telegram_sync as ts
from courtmon import tg_api

UPLOAD = "11111111-1111-4111-8111-111111111111"
TRANSFER = "22222222-2222-4222-8222-222222222222"


@pytest.fixture(autouse=True)
def small_parts(monkeypatch):
    monkeypatch.setattr(ts, "PART_SIZE", 8)


@pytest.fixture()
def conn():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


def _enqueue(conn, payload=b"abcdefghijklmnopqrst", upload=UPLOAD, transfer=TRANSFER, now=0):
    return ts.enqueue(conn, "snapshot", "pc-node", upload, payload, transfer, now=now)


def _send_all(conn, documents, start=0):
    now = start
    while ts.pending(conn):
        now += 1
        result = ts.send_next(conn, lambda name, data: documents.append((name, data)), now=now)
        assert result.status == "sent", result
    return now


def test_manifest_chunking_names_and_hash(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    assert transfer.manifest == {
        "v": 2, "kind": "snapshot", "node_id": "pc-node", "upload_id": UPLOAD,
        "size": 20, "sha256": hashlib.sha256(b"abcdefghijklmnopqrst").hexdigest(), "parts": 3,
    }
    assert [len(part) for part in transfer.parts] == [8, 8, 4]
    assert b"".join(transfer.parts) == b"abcdefghijklmnopqrst"
    assert transfer.manifest_name == f"courtmon-{TRANSFER}.json"
    assert transfer.part_name(3) == f"courtmon-{TRANSFER}-0003.bin"
    assert ts.transfer_id_from_name(transfer.manifest_name) == TRANSFER
    assert ts.transfer_id_from_name(transfer.part_name(1)) == TRANSFER
    assert ts.parse_manifest(transfer.manifest_bytes, TRANSFER) == transfer.manifest


def test_manifest_rejects_extra_fields_bad_parts_and_oversize():
    transfer = ts.create_transfer("journal", "phone", UPLOAD, b"ciphertext", TRANSFER)
    bad = dict(transfer.manifest, plaintext="case name")
    with pytest.raises(ts.TelegramError) as caught:
        ts.parse_manifest(bad)
    assert caught.value.code == "invalid_manifest"
    bad = dict(transfer.manifest, parts=1)
    with pytest.raises(ts.TelegramError):
        ts.parse_manifest(bad)
    with pytest.raises(ts.TelegramError) as caught:
        ts.create_transfer("snapshot", "pc-node", UPLOAD, b"")
    assert caught.value.code == "payload_too_large"
    with pytest.raises(ts.TelegramError):
        ts.transfer_id_from_name("../courtmon-not-a-transfer.json")


def test_enqueue_survives_restart_and_reuses_upload(tmp_path):
    path = tmp_path / "telegram.db"
    first = sqlite3.connect(path)
    first.row_factory = sqlite3.Row
    transfer_id = _enqueue(first)
    assert _enqueue(first) == transfer_id
    assert ts.pending(first) == 1
    first.close()
    second = sqlite3.connect(path)
    second.row_factory = sqlite3.Row
    assert ts.pending(second) == 1
    documents = []
    result = ts.send_next(second, lambda name, data: documents.append((name, data)), now=1)
    assert result.status == "sent" and documents[0][0] == f"courtmon-{TRANSFER}.json"
    row = second.execute("SELECT payload,manifest_sent FROM telegram_outbox").fetchone()
    assert bytes(row["payload"]) == b"abcdefghijklmnopqrst" and row["manifest_sent"] == 1
    with pytest.raises(ts.TelegramError) as caught:
        ts.enqueue(second, "snapshot", "pc-node", UPLOAD, b"different", TRANSFER)
    assert caught.value.code == "idempotency_conflict"
    second.close()


def test_outbox_sends_manifest_then_exact_parts_and_completed_is_idempotent(conn):
    documents = []
    _enqueue(conn)
    _send_all(conn, documents)
    assert [name for name, _ in documents] == [
        f"courtmon-{TRANSFER}.json",
        f"courtmon-{TRANSFER}-0001.bin",
        f"courtmon-{TRANSFER}-0002.bin",
        f"courtmon-{TRANSFER}-0003.bin",
    ]
    assert json.loads(documents[0][1])["upload_id"] == UPLOAD
    assert b"".join(data for _, data in documents[1:]) == b"abcdefghijklmnopqrst"
    assert ts.pending(conn) == 0
    assert conn.execute("SELECT COUNT(*) FROM telegram_completed").fetchone()[0] == 1
    assert _enqueue(conn) == TRANSFER
    assert ts.pending(conn) == 0


def test_restart_resumes_after_manifest_without_repeating_it(tmp_path):
    path = tmp_path / "telegram.db"
    first = sqlite3.connect(path)
    first.row_factory = sqlite3.Row
    _enqueue(first)
    documents = []
    assert ts.send_next(first, lambda n, d: documents.append((n, d)), now=1).status == "sent"
    first.close()
    second = sqlite3.connect(path)
    second.row_factory = sqlite3.Row
    result = ts.send_next(second, lambda n, d: documents.append((n, d)), now=2)
    assert result.filename == f"courtmon-{TRANSFER}-0001.bin"
    assert [name for name, _ in documents] == [f"courtmon-{TRANSFER}.json", f"courtmon-{TRANSFER}-0001.bin"]
    second.close()


def test_temporary_failure_repeats_same_part_and_bytes(conn):
    _enqueue(conn)
    documents = []
    ts.send_next(conn, lambda n, d: documents.append((n, d)), now=1)

    def fail(_name, _data):
        raise ts.TelegramError("network down", code="network_error")

    failure = ts.send_next(conn, fail, now=2)
    assert failure.status == "retry" and failure.retry_after == 1
    assert ts.send_next(conn, lambda n, d: documents.append((n, d)), now=2.5).status == "empty"
    assert ts.send_next(conn, lambda n, d: documents.append((n, d)), now=3).status == "sent"
    assert documents[-1] == (f"courtmon-{TRANSFER}-0001.bin", b"abcdefgh")


def test_rate_limit_is_persistent_and_429_retry_after_has_priority(conn):
    conn.execute("PRAGMA foreign_keys=ON")
    _enqueue(conn)
    documents = []
    assert ts.send_next(conn, lambda n, d: documents.append((n, d)), now=1).status == "sent"

    def flood(_name, _data):
        raise ts.TelegramError("secret-token-and-ciphertext", status=429, code="rate_limited", retry_after=17)

    limited = ts.send_next(conn, flood, now=2)
    assert limited.status == "retry" and limited.retry_after == 17
    assert ts.send_next(conn, lambda n, d: documents.append((n, d)), now=18.9).status == "empty"
    assert ts.send_next(conn, lambda n, d: documents.append((n, d)), now=19).status == "sent"
    row = conn.execute("SELECT * FROM telegram_outbox").fetchone()
    assert row["attempts"] == 0
    assert "secret" not in row["last_error"] and "ciphertext" not in row["last_error"]


def test_permanent_auth_failure_blocks_until_explicit_force(conn):
    _enqueue(conn)

    def denied(_name, _data):
        raise ts.TelegramError("token must not be logged", status=401, code="auth_required")

    result = ts.send_next(conn, denied, now=1)
    assert result.status == "blocked"
    assert ts.send_next(conn, lambda n, d: None, now=1000).status == "empty"
    row = conn.execute("SELECT * FROM telegram_outbox").fetchone()
    assert row["available_at"] is None and "token" not in row["last_error"]
    documents = []
    forced = ts.send_next(conn, lambda n, d: documents.append((n, d)), now=1001, force=True)
    assert forced.status == "sent" and documents[0][0].endswith(".json")


def test_one_per_second_and_twenty_per_minute(conn, monkeypatch):
    monkeypatch.setattr(ts, "RATE_LIMIT", 2)
    _enqueue(conn)
    documents = []
    sender = lambda n, d: documents.append((n, d))
    assert ts.send_next(conn, sender, now=1).status == "sent"
    waiting = ts.send_next(conn, sender, now=1.2)
    assert waiting.status == "waiting" and waiting.retry_after == pytest.approx(0.8)
    assert ts.send_next(conn, sender, now=2).status == "sent"
    limited = ts.send_next(conn, sender, now=3)
    assert limited.status == "waiting" and limited.retry_after == 58
    assert len(documents) == 2


def _receive_all(conn, payload=b"abcdefghijklmnopqrst"):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, payload, TRANSFER)
    assert ts.receive_manifest(conn, TRANSFER, transfer.manifest_bytes, now=0) == "created"
    for number in range(len(transfer.parts), 0, -1):
        ts.receive_part(conn, TRANSFER, number, transfer.parts[number - 1], now=1)
    return transfer


def test_incoming_reverse_order_duplicate_and_atomic_apply(conn):
    transfer = _receive_all(conn)
    assert ts.receive_manifest(conn, TRANSFER, transfer.manifest_bytes, now=2) == "duplicate"
    assert ts.receive_part(conn, TRANSFER, 1, transfer.parts[0], now=2) == "duplicate"
    assert ts.assemble(conn, TRANSFER) == b"abcdefghijklmnopqrst"
    applied = []
    manifest = ts.apply_incoming(conn, TRANSFER, lambda blob, meta: applied.append((blob, meta)), now=3)
    assert manifest["upload_id"] == UPLOAD and applied[0][0] == b"abcdefghijklmnopqrst"
    assert ts.apply_incoming(conn, TRANSFER, lambda *_: pytest.fail("повторное применение"), now=4) is None
    assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 0
    assert conn.execute("SELECT state FROM telegram_incoming").fetchone()[0] == "applied"


def test_missing_part_never_calls_application(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    ts.receive_manifest(conn, TRANSFER, transfer.manifest, now=0)
    ts.receive_part(conn, TRANSFER, 1, transfer.parts[0], now=0)
    ts.receive_part(conn, TRANSFER, 3, transfer.parts[2], now=0)
    called = []
    with pytest.raises(ts.TelegramError) as caught:
        ts.apply_incoming(conn, TRANSFER, lambda *args: called.append(args))
    assert caught.value.code == "incomplete_transfer" and not called


def test_changed_duplicate_part_is_rejected_without_replacing_original(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    ts.receive_manifest(conn, TRANSFER, transfer.manifest, now=0)
    ts.receive_part(conn, TRANSFER, 1, transfer.parts[0], now=0)
    with pytest.raises(ts.TelegramError) as caught:
        ts.receive_part(conn, TRANSFER, 1, b"XXXXXXXX", now=1)
    assert caught.value.code == "part_conflict"
    ts.receive_part(conn, TRANSFER, 2, transfer.parts[1], now=1)
    ts.receive_part(conn, TRANSFER, 3, transfer.parts[2], now=1)
    assert ts.assemble(conn, TRANSFER) == b"abcdefghijklmnopqrst"


def test_full_size_and_sha_are_checked_before_callback(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    manifest = dict(transfer.manifest, sha256="0" * 64)
    ts.receive_manifest(conn, TRANSFER, manifest, now=0)
    for number, part in enumerate(transfer.parts, 1):
        ts.receive_part(conn, TRANSFER, number, part, now=0)
    called = []
    with pytest.raises(ts.TelegramError) as caught:
        ts.apply_incoming(conn, TRANSFER, lambda *args: called.append(args))
    assert caught.value.code == "integrity_failed" and not called
    assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 3


def test_unexpected_part_number_and_wrong_size_are_rejected(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    ts.receive_manifest(conn, TRANSFER, transfer.manifest, now=0)
    with pytest.raises(ts.TelegramError) as caught:
        ts.receive_part(conn, TRANSFER, 4, b"1234", now=0)
    assert caught.value.code == "invalid_part"
    with pytest.raises(ts.TelegramError):
        ts.receive_part(conn, TRANSFER, 1, b"short", now=0)
    orphan = str(uuid.uuid4())
    with pytest.raises(ts.TelegramError) as caught:
        ts.receive_part(conn, orphan, 1, b"12345678", now=0)
    assert caught.value.code == "manifest_required"


def test_cleanup_removes_only_expired_incomplete_transfer(conn):
    transfer = ts.create_transfer("snapshot", "pc-node", UPLOAD, b"abcdefghijklmnopqrst", TRANSFER)
    ts.receive_manifest(conn, TRANSFER, transfer.manifest, now=0)
    ts.receive_part(conn, TRANSFER, 1, transfer.parts[0], now=0)
    assert ts.cleanup(conn, now=ts.PART_TTL - 1) == 0
    assert ts.cleanup(conn, now=ts.PART_TTL) == 1
    assert conn.execute("SELECT COUNT(*) FROM telegram_incoming").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 0


def test_callback_exception_rolls_back_application_and_keeps_parts(conn):
    _receive_all(conn)
    conn.execute("CREATE TABLE applied_marker(value TEXT)")
    conn.commit()

    def fail(_blob, _manifest):
        conn.execute("INSERT INTO applied_marker(value) VALUES ('must rollback')")
        raise RuntimeError("application failed")

    with pytest.raises(RuntimeError):
        ts.apply_incoming(conn, TRANSFER, fail, now=2)
    assert conn.execute("SELECT COUNT(*) FROM applied_marker").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM telegram_parts").fetchone()[0] == 3
    assert ts.assemble(conn, TRANSFER) == b"abcdefghijklmnopqrst"


def test_corrupted_outbox_is_blocked_without_network(conn):
    _enqueue(conn)
    conn.execute("UPDATE telegram_outbox SET payload=?", (sqlite3.Binary(b"corrupted"),))
    conn.commit()
    called = []
    result = ts.send_next(conn, lambda *args: called.append(args), now=1)
    assert result.status == "blocked" and result.error == "outbox_corrupted"
    assert not called


def test_tg_api_preserves_status_and_retry_after_and_bot_sender_maps_it():
    class Response:
        status_code = 429

        @staticmethod
        def json():
            return {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 23}}

    class Session:
        @staticmethod
        def post(*_args, **_kwargs):
            return Response()

    api = tg_api.TgApi.__new__(tg_api.TgApi)
    api.token = "123456:abcdefghijklmnopqrstuvwx"
    api.base = "https://api.telegram.org"
    api.s = Session()
    with pytest.raises(tg_api.TgError) as caught:
        api.call("sendDocument")
    assert caught.value.status == 429
    assert caught.value.code == "rate_limited"
    assert caught.value.retry_after == 23

    class DeniedApi:
        @staticmethod
        def document(*_args, **_kwargs):
            raise caught.value

    with pytest.raises(ts.TelegramError) as mapped:
        ts.BotSender(DeniedApi(), 123)("file.bin", b"ciphertext")
    assert mapped.value.status == 429 and mapped.value.retry_after == 23
