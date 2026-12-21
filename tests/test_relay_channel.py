"""Relay-выбор и постоянный outbox: только fake transport, реальной сети нет."""
import base64
import hashlib
from types import SimpleNamespace

import pytest

from courtmon import mobile, relay_channel, relay_client
from courtmon.db import Database

SNAPSHOT = {"v": 1, "generated": "2026-12-21 12:00:00", "node": "pc1", "cases": []}


class _Response:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data
        self.headers = {}

    def json(self):
        return self._data


class _FakeTransport:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes) or [201]
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        status, code = outcome if isinstance(outcome, tuple) else (outcome, None)
        if status in (200, 201):
            data = {"upload_id": kwargs["headers"]["Idempotency-Key"], "server_seq": 1,
                    "received_at": "2026-12-21T09:00:00Z", "duplicate": False}
        else:
            data = {"code": code or {401: "auth_required", 403: "access_denied",
                                     503: "temporarily_unavailable"}.get(status, "invalid_request"),
                    "message": "fake relay response", "request_id": "fake-request"}
        return _Response(status, data)

    @property
    def blobs(self):
        return [base64.b64decode(c["json"]["blob_b64"]) for c in self.calls]

    @property
    def upload_ids(self):
        return [c["headers"]["Idempotency-Key"] for c in self.calls]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = Database(tmp_path / "pc.db")
    db.set_setting("sync_node", "pc1")
    db.set_setting("sync_key", base64.b64encode(b"k" * 32).decode("ascii"))
    db.set_setting("sync_dir", str(tmp_path / "shared"))
    db.set_setting("license_server", "https://admin.test")
    db.set_setting("license_key", "Aa" * 30)
    db.set_setting("install_id", "install-1")
    monkeypatch.setattr(mobile, "build", lambda _db: dict(SNAPSHOT))
    yield db, tmp_path
    db.conn.close()


def _legacy_path(tmp_path):
    return tmp_path / "shared" / "CourtMonitor-sync" / "mobile" / "snapshot-pc1.bin"


def _outbox(db):
    return db.conn.execute("SELECT * FROM relay_outbox").fetchall()


def test_legacy_ignores_relay_credentials_and_keeps_v1(env):
    db, tmp_path = env
    transport = _FakeTransport(201)
    target = mobile.publish(db, transport=transport, relay_retries=0)
    assert target == _legacy_path(tmp_path) and target.exists()
    assert transport.calls == []
    assert db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'relay_outbox'"
    ).fetchone() is None
    snap = mobile.unpack(base64.b64decode(db.get_setting("sync_key")), target.read_bytes())
    assert snap["v"] == 1 and "snapshot_seq" not in snap and "generated_utc" not in snap


def test_auto_with_invalid_credentials_uses_legacy_without_relay(env):
    db, tmp_path = env
    db.set_setting("sync_channel", "auto")
    db.set_setting("license_key", "")
    transport = _FakeTransport(201)
    target = mobile.publish(db, transport=transport, relay_retries=0)
    assert target == _legacy_path(tmp_path) and target.exists()
    assert transport.calls == []


def test_manual_relay_with_invalid_credentials_does_not_fall_back(env):
    db, tmp_path = env
    db.set_setting("sync_channel", "relay")
    db.set_setting("license_key", "")
    transport = _FakeTransport(201)
    with pytest.raises(relay_client.RelayError) as caught:
        mobile.publish(db, transport=transport, relay_retries=0)
    assert caught.value.code == "activation_required"
    assert transport.calls == [] and not _legacy_path(tmp_path).exists()


def test_relay_success_sends_v2_once_and_acknowledges_queue(env):
    db, tmp_path = env
    db.set_setting("sync_channel", "relay")
    transport = _FakeTransport(201)
    assert mobile.publish(db, transport=transport, relay_retries=0) is True
    assert len(transport.calls) == 1 and _outbox(db) == []
    assert not _legacy_path(tmp_path).exists()
    call = transport.calls[0]
    blob = transport.blobs[0]
    assert hashlib.sha256(blob).hexdigest() == call["json"]["sha256"]
    snap = mobile.unpack(base64.b64decode(db.get_setting("sync_key")), blob)
    assert snap["v"] == 2 and snap["snapshot_seq"] == 1
    assert isinstance(snap["generated_utc"], int)
    assert mobile.publish(db, transport=transport, relay_retries=0) is None
    assert len(transport.calls) == 1


def test_retry_after_restart_preserves_exact_bytes_id_and_exponential_backoff(env, monkeypatch):
    db, tmp_path = env
    db.set_setting("sync_channel", "relay")
    monkeypatch.setattr(relay_channel, "time", SimpleNamespace(time=lambda: 1000.0))
    first = _FakeTransport(503)
    with pytest.raises(relay_client.RelayError):
        mobile.publish(db, transport=first, relay_retries=0)
    row = _outbox(db)[0]
    original = (bytes(row["payload"]), row["upload_id"], row["sha256"])
    assert row["attempts"] == 1 and row["next_attempt"] == 1001.0
    assert first.blobs[0] == original[0]
    db.conn.close()

    reopened = Database(tmp_path / "pc.db")
    try:
        monkeypatch.setattr(mobile, "build", lambda _db: (_ for _ in ()).throw(
            AssertionError("pending snapshot must not be rebuilt or encrypted again")))
        monkeypatch.setattr(relay_channel, "time", SimpleNamespace(time=lambda: 1001.0))
        second = _FakeTransport(503)
        with pytest.raises(relay_client.RelayError):
            mobile.publish(reopened, transport=second, relay_retries=0)
        row = _outbox(reopened)[0]
        assert (bytes(row["payload"]), row["upload_id"], row["sha256"]) == original
        assert row["attempts"] == 2 and row["next_attempt"] == 1003.0
        assert second.blobs == [original[0]] and second.upload_ids == [original[1]]

        early = _FakeTransport(201)
        monkeypatch.setattr(relay_channel, "time", SimpleNamespace(time=lambda: 1002.0))
        assert mobile.publish(reopened, transport=early, relay_retries=0) is None
        assert early.calls == []

        recovered = _FakeTransport(201)
        monkeypatch.setattr(relay_channel, "time", SimpleNamespace(time=lambda: 1003.0))
        assert mobile.publish(reopened, transport=recovered, relay_retries=0) is True
        assert recovered.blobs == [original[0]] and recovered.upload_ids == [original[1]]
        assert _outbox(reopened) == [] and not _legacy_path(tmp_path).exists()
    finally:
        reopened.conn.close()


def test_temporary_auto_failure_falls_back_with_same_blob_and_keeps_queue(env, monkeypatch):
    db, tmp_path = env
    db.set_setting("sync_channel", "auto")
    from courtmon import mobile_gist
    gist_blobs = []
    monkeypatch.setattr(mobile_gist, "enabled", lambda _db: True)
    monkeypatch.setattr(mobile_gist, "publish", lambda _db, blob: gist_blobs.append(blob))
    transport = _FakeTransport(503)
    target = mobile.publish(db, transport=transport, relay_retries=0)
    assert target == _legacy_path(tmp_path)
    assert target.read_bytes() == transport.blobs[0]
    assert gist_blobs == [transport.blobs[0]]
    rows = _outbox(db)
    assert len(rows) == 1 and rows[0]["attempts"] == 1
    assert rows[0]["next_attempt"] > rows[0]["created_at"]
    assert rows[0]["upload_id"] == transport.upload_ids[0]
    assert bytes(rows[0]["payload"]) == target.read_bytes()
    # Backoff предотвращает тесный цикл и повторный fallback на том же снимке.
    assert mobile.publish(db, transport=transport, relay_retries=0) is None
    assert len(transport.calls) == 1


@pytest.mark.parametrize("status,code", [
    (401, "auth_required"),
    (403, "access_denied"),
    (403, "license_locked"),
])
def test_auth_and_license_errors_never_fall_back_or_tightly_retry(env, status, code):
    db, tmp_path = env
    db.set_setting("sync_channel", "auto")
    transport = _FakeTransport((status, code))
    with pytest.raises(relay_client.RelayError) as caught:
        mobile.publish(db, transport=transport, relay_retries=0)
    assert caught.value.status == status and caught.value.code == code
    assert len(transport.calls) == 1 and not _legacy_path(tmp_path).exists()
    row = _outbox(db)[0]
    assert row["attempts"] == 1 and row["next_attempt"] is None
    assert mobile.publish(db, transport=transport, relay_retries=0) is None
    assert len(transport.calls) == 1


def test_dual_write_after_relay_uses_identical_bytes(env):
    db, tmp_path = env
    db.set_setting("sync_channel", "relay")
    db.set_setting("sync_dual_write", "1")
    transport = _FakeTransport(201)
    target = mobile.publish(db, transport=transport, relay_retries=0)
    assert target == _legacy_path(tmp_path)
    assert target.read_bytes() == transport.blobs[0]
    assert _outbox(db) == []


def test_dual_write_failure_cannot_undo_confirmed_relay_delivery(env, monkeypatch):
    db, _tmp_path = env
    db.set_setting("sync_channel", "relay")
    db.set_setting("sync_dual_write", "1")
    transport = _FakeTransport(201)

    def broken_fallback(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(mobile, "_write_legacy", broken_fallback)
    assert mobile.publish(db, transport=transport, relay_retries=0) is True
    assert len(transport.calls) == 1 and _outbox(db) == []
    assert db.get_setting("mobile_relay_error") == ""
    assert db.get_setting("mobile_relay_fallback_error") == "disk full"
