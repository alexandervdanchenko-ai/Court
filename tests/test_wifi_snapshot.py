"""Локальные v2-снимки Wi-Fi: persistence, anti-rollback и applied q."""
import base64

from courtmon import mobile, relay_channel, relay_sync, wifi_snapshot
from courtmon.db import Database

KEY = bytes(range(32))


def _db(tmp_path, monkeypatch, mode="wifi"):
    db = Database(tmp_path / "wifi-snapshot.db")
    db.set_setting("sync_node", "pc-wifi")
    db.set_setting("sync_key", base64.b64encode(KEY).decode("ascii"))
    db.set_setting("sync_channel", mode)
    db.set_setting("wifi_enabled", "1")
    state = {"generated": "2026-12-21 20:00:00", "notes": "one"}
    monkeypatch.setattr(mobile, "build", lambda _db: {
        "v": 1, "generated": state["generated"], "node": "pc-wifi", "cases": [],
        "peers": {}, "notes": state["notes"],
    })
    return db, state


def test_opt_in_and_persistent_exact_bytes(tmp_path, monkeypatch):
    db, _state = _db(tmp_path, monkeypatch, mode="")
    try:
        assert wifi_snapshot.publish(db) is None
        assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='wifi_snapshots'").fetchone() is None
        db.set_setting("sync_channel", "wifi")
        first = wifi_snapshot.publish(db)
        assert first is not None and first.sequence == 1
        assert wifi_snapshot.latest(db).payload == first.payload
        assert wifi_snapshot.latest(db, after=first.sequence) is None
        assert wifi_snapshot.publish(db) is None
        sha = first.sha256
        db.conn.close()
        db = Database(tmp_path / "wifi-snapshot.db")
        restored = wifi_snapshot.latest(db)
        assert restored.payload == first.payload and restored.sha256 == sha
        plain = mobile.unpack(KEY, restored.payload)
        assert plain["v"] == 2 and plain["snapshot_seq"] == 1
        assert plain["node"] == "pc-wifi" and plain["relay_peers"] == {}
    finally:
        db.conn.close()


def test_shared_sequence_digest_and_applied_q(tmp_path, monkeypatch):
    db, state = _db(tmp_path, monkeypatch)
    try:
        relay_channel.next_snapshot_seq(db, "pc-wifi")
        first = wifi_snapshot.publish(db)
        assert first.sequence == 2
        relay_sync.install(db.conn)
        db.conn.execute(
            "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,0,3)",
            (wifi_snapshot.CHANNEL, "phone-wifi"))
        db.conn.execute(
            "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,0,9)",
            ("unrelated", "phone-wifi"))
        db.conn.commit()
        state["notes"] = "two"
        state["generated"] = "2026-12-21 20:01:00"
        second = wifi_snapshot.publish(db)
        assert second.sequence == 3 and second.payload != first.payload
        decoded = mobile.unpack(KEY, second.payload)
        assert decoded["relay_peers"] == {"phone-wifi": 3}
        assert wifi_snapshot.latest(db, after=2).payload == second.payload
        forced = wifi_snapshot.publish(db, force=True)
        assert forced.sequence == 4
    finally:
        db.conn.close()


def test_mobile_manual_wifi_needs_no_folder_or_relay(tmp_path, monkeypatch):
    db, _state = _db(tmp_path, monkeypatch)
    try:
        assert mobile.publish(db) is True
        local = wifi_snapshot.latest(db)
        assert local is not None
        assert mobile.publish(db) is None
        assert not (tmp_path / "CourtMonitor-sync").exists()
    finally:
        db.conn.close()


def test_wifi_pair_fields_and_optional_relay_bootstrap(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from courtmon import license as LIC
    db, _state = _db(tmp_path, monkeypatch)
    try:
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, "https://admin.test:8443/root")
        db.set_setting(LIC.SETTING_KEY, "activation+/=key")
        params = {"url": "https://192.168.1.20:47651", "code": "AAECAwQFBgcICQoLDA0ODw",
                  "fp": "ab" * 32, "node": "pc-wifi"}
        code = mobile.pair_code(db, wifi=params)
        query = parse_qs(urlsplit(code).query)
        assert query["v"] == ["2"]
        assert query["h"] == [params["url"]] and query["o"] == [params["code"]]
        assert query["fp"] == [params["fp"]] and query["n"] == ["pc-wifi"]
        assert query["r"] == ["https://admin.test:8443/root"]
        assert query["a"] == ["activation+/=key"]
        assert len(base64.urlsafe_b64decode(query["k"][0] + "==")) == 32
    finally:
        db.conn.close()


def test_wifi_pair_rejects_bad_host_code_and_fingerprint(tmp_path, monkeypatch):
    import pytest
    db, _state = _db(tmp_path, monkeypatch)
    try:
        good = {"url": "https://127.0.0.1:47651", "code": "AAECAwQFBgcICQoLDA0ODw",
                "fp": "ab" * 32, "node": "pc-wifi"}
        for field, value in [("url", "http://127.0.0.1:47651"), ("url", "https://0.0.0.0:47651"),
                             ("url", "https://127.0.0.1:47651/path"), ("code", "short"),
                             ("fp", "ab"), ("node", "bad node")]:
            bad = dict(good, **{field: value})
            with pytest.raises(ValueError):
                mobile.pair_code(db, wifi=bad)
    finally:
        db.conn.close()


def test_enable_local_without_onedrive(tmp_path):
    from courtmon import sync
    db = Database(tmp_path / "local-only.db")
    try:
        result = sync.enable_local(db, "общая фраза 123", "Локальный ПК")
        assert result == {"exported": 0, "applied": 0}
        assert sync.enabled(db) and sync.key_of(db) == sync.derive_key("общая фраза 123")
        assert db.get_setting("sync_channel") == "wifi"
        assert db.get_setting("sync_dir", "") == ""
        assert db.get_setting("sync_name") == "Локальный ПК"
        assert sync.node_id(db)
    finally:
        db.conn.close()


def test_auto_wifi_without_relay_does_not_require_legacy_root(tmp_path, monkeypatch):
    db, _state = _db(tmp_path, monkeypatch, mode="auto")
    try:
        assert mobile.publish(db) is True
        assert mobile.publish(db) is None
        assert wifi_snapshot.latest(db) is not None
    finally:
        db.conn.close()
