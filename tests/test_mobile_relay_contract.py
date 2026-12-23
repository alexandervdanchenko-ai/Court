"""Переносимый контракт iOS relay: постоянные fixtures, pairing и подтверждение applied q."""
import base64
import hashlib
import json
import sys
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from admincenter import create_app  # noqa: E402
from admincenter.relay import register_relay  # noqa: E402
from courtmon import license as LIC  # noqa: E402
from courtmon import mobile, mobile_gist, relay_client, relay_sync, sync  # noqa: E402
from courtmon.db import Database  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mobile_relay"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
FIRM_KEY = base64.b64decode(MANIFEST["firm_key"]["base64"])


class _FlaskTransport:
    def __init__(self, client):
        self.client = client
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        parsed = urlsplit(url)
        query = urlencode(kwargs.get("params") or {})
        target = parsed.path + (("?" + query) if query else "")
        return self.client.open(target, method=method, json=kwargs.get("json"),
                                headers=kwargs.get("headers"))


def _configure(path, install_id, node, activation):
    db = Database(path)
    db.set_setting("install_id", install_id)
    db.set_setting("sync_node", node)
    # Opt in via the public legacy sync action. The fixed fixture key and
    # relay channel below intentionally replace its derived local test key.
    sync.enable_local(db, "synthetic fixture passphrase", name=node)
    db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
    db.set_setting("sync_channel", "relay")
    db.set_setting(LIC.SETTING_SERVER, "https://admin.test")
    db.set_setting(LIC.SETTING_KEY, activation)
    return db


@pytest.fixture()
def relay_env(tmp_path):
    app = create_app(tmp_path / "mobile-relay-server.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firm_id = store.create_firm("Fixture firm", seats=2)
    activation = store.issue_key(firm_id)
    client = app.test_client()
    for install_id in ("install-pc-fixture", "install-phone-fixture"):
        response = client.post("/api/activate", json={"key": activation, "install_id": install_id})
        assert response.status_code == 200
    pc = _configure(tmp_path / "pc.db", "install-pc-fixture", "pc-fixture", activation)
    phone = _configure(tmp_path / "phone.db", "install-phone-fixture", "iphone-fixture", activation)
    transport = _FlaskTransport(client)
    relay_sync.heartbeat(pc, transport=transport, retries=0)
    relay_sync.heartbeat(phone, transport=transport, retries=0)
    yield {"pc": pc, "phone": phone, "transport": transport, "store": store,
           "activation": activation}
    pc.conn.close()
    phone.conn.close()


def _legacy_db(tmp_path):
    db = Database(tmp_path / "legacy.db")
    db.set_setting("sync_node", "pc-legacy")
    db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
    db.set_setting("sync_dir", str(tmp_path / "shared"))
    return db


def _base_pair():
    return mobile.PAIR_PREFIX + base64.urlsafe_b64encode(FIRM_KEY).decode("ascii").rstrip("=")


def _posted_snapshots(transport):
    return [base64.b64decode(kwargs["json"]["blob_b64"])
            for method, url, kwargs in transport.calls
            if method == "POST" and url.endswith("/api/sync/snapshot")]


def test_permanent_fixtures_decode_and_match_manifest():
    assert len(FIRM_KEY) == 32 and FIRM_KEY.hex() == MANIFEST["firm_key"]["hex"]
    snapshot_info = MANIFEST["snapshot"]
    blob = (FIXTURES / snapshot_info["file"]).read_bytes()
    assert hashlib.sha256(blob).hexdigest() == snapshot_info["sha256"]
    snapshot = mobile.unpack(FIRM_KEY, blob)
    assert snapshot == snapshot_info["plaintext"]
    assert snapshot["v"] == 2 and snapshot["node"] == "pc-fixture"
    assert isinstance(snapshot["snapshot_seq"], int) and isinstance(snapshot["generated_utc"], int)
    assert snapshot["relay_peers"] == {"iphone-fixture": 1}
    assert snapshot["peers"] == {"iphone-fixture": 4096}

    entry_info = MANIFEST["journal_entry"]
    sealed = (FIXTURES / entry_info["file"]).read_text(encoding="ascii")
    assert hashlib.sha256(sealed.encode("ascii")).hexdigest() == entry_info["sha256"]
    entry = sync.unseal(FIRM_KEY, sealed)
    assert entry == entry_info["plaintext"]
    assert str(uuid.UUID(entry["eid"])) == entry["eid"]
    assert {key: entry[key] for key in ("eid", "q", "n", "ts", "t", "g", "v")} == entry


def test_legacy_build_publish_and_pairing_are_unchanged(tmp_path):
    db = _legacy_db(tmp_path)
    try:
        # Сами по себе реквизиты лицензирования не включают relay.
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, "https://admin.test")
        db.set_setting(LIC.SETTING_KEY, "Aa" * 30)
        snap = mobile.build(db)
        assert snap["v"] == 1
        assert "relay_peers" not in snap and "snapshot_seq" not in snap and "generated_utc" not in snap
        target = mobile.publish(db, force=True)
        assert target is not None
        published = mobile.unpack(FIRM_KEY, target.read_bytes())
        assert published["v"] == 1 and "relay_peers" not in published
        assert mobile.pair_code(db) == _base_pair()
        assert db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name LIKE 'relay_%'"
        ).fetchone() is None
    finally:
        db.conn.close()


def test_relay_peers_helper_is_opt_in_read_only_and_channel_scoped(tmp_path):
    db = _legacy_db(tmp_path)
    try:
        assert mobile._relay_peers(db) == {}
        assert db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_cursors'"
        ).fetchone() is None
        relay_sync.install(db.conn)
        db.conn.execute(
            "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,?,?)",
            (relay_sync.CHANNEL, "iphone-fixture", 1, 1))
        db.conn.execute(
            "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,?,?)",
            ("unrelated-channel", "iphone-fixture", 99, 9))
        db.conn.execute(
            "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,?,?)",
            (relay_sync.CHANNEL, "stale-node", 0, 0))
        db.conn.execute("INSERT INTO sync_peers(node,offset) VALUES ('iphone-fixture',4096)")
        db.conn.commit()

        assert mobile._relay_peers(db) == {}
        db.set_setting("sync_channel", "relay")
        peers = mobile._relay_peers(db)
        assert peers["iphone-fixture"] == 1       # не 9 из другого канала и не 4096 из offsets
        assert peers.get("stale-node", 0) == 0   # нулевой q ничего не подтверждает
    finally:
        db.conn.close()


@pytest.mark.parametrize("channel", ["auto", "relay"])
def test_pair_code_relay_percent_encoding_and_gist_migration(tmp_path, monkeypatch, channel):
    db = _legacy_db(tmp_path)
    try:
        server = "https://admin.test:8443/реле й/папка"
        activation = "Aa+/=&? %:" + "x" * 50
        token = "tok+/=& ?"
        db.set_setting("sync_channel", channel)
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, server)
        db.set_setting(LIC.SETTING_KEY, activation)
        db.set_setting("mobile_gist", "gist1")
        db.set_setting("mobile_token", token)
        monkeypatch.setattr(mobile_gist, "enabled", lambda _db: True)

        expected = (_base_pair() + f"&g=gist1&t={quote(token, safe='')}" +
                    f"&v=2&r={quote(server, safe='')}&a={quote(activation, safe='')}")
        code = mobile.pair_code(db)
        assert code == expected
        query = parse_qs(urlsplit(code).query)
        assert query["v"] == ["2"] and query["r"] == [server] and query["a"] == [activation]
        assert query["g"] == ["gist1"] and query["t"] == [token]
        assert "install_id" not in query and "=" not in query["k"][0]
    finally:
        db.conn.close()


@pytest.mark.parametrize("missing", ["channel", "licensing", "server", "activation"])
def test_pair_code_omits_relay_until_fully_configured(tmp_path, missing):
    db = _legacy_db(tmp_path)
    try:
        db.set_setting("sync_channel", "relay")
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, "https://admin.test")
        db.set_setting(LIC.SETTING_KEY, "Aa" * 30)
        if missing == "channel":
            db.set_setting("sync_channel", "")
        elif missing == "licensing":
            db.set_setting(LIC.SETTING_ENABLED, "0")
        elif missing == "server":
            db.set_setting(LIC.SETTING_SERVER, "")
        else:
            db.set_setting(LIC.SETTING_KEY, "")
        assert mobile.pair_code(db) == _base_pair()
    finally:
        db.conn.close()


@pytest.mark.parametrize("server", [
    "http://admin.test/base",
    "https://admin.test/base?x=1",
    "https://admin.test/base#fragment",
    "https://user:pass@admin.test/base",
    "https://admin.test:bad/base",
], ids=["http", "query", "fragment", "userinfo", "broken-url"])
def test_pair_code_rejects_invalid_relay_base_url(tmp_path, server):
    db = _legacy_db(tmp_path)
    try:
        db.set_setting("sync_channel", "relay")
        db.set_setting(LIC.SETTING_ENABLED, "1")
        db.set_setting(LIC.SETTING_SERVER, server)
        db.set_setting(LIC.SETTING_KEY, "Aa" * 30)
        assert mobile.pair_code(db) == _base_pair()
    finally:
        db.conn.close()


def test_fixture_api_dedup_and_relay_peers_follow_local_apply(relay_env):
    pc, phone = relay_env["pc"], relay_env["phone"]
    transport = relay_env["transport"]
    snapshot_info = MANIFEST["snapshot"]
    blob = (FIXTURES / snapshot_info["file"]).read_bytes()

    first_snapshot = relay_client.push_snapshot(
        pc, blob, upload_id=snapshot_info["upload_id"], transport=transport, retries=0)
    repeated_snapshot = relay_client.push_snapshot(
        pc, blob, upload_id=snapshot_info["upload_id"], transport=transport, retries=0)
    assert first_snapshot["duplicate"] is False and repeated_snapshot["duplicate"] is True
    assert repeated_snapshot["server_seq"] == first_snapshot["server_seq"]
    incoming = relay_client.pull_snapshot(
        phone, node_id="pc-fixture", after=0, transport=transport, retries=0)
    assert incoming[0]["blob"] == blob and incoming[0]["sha256"] == snapshot_info["sha256"]

    entry_info = MANIFEST["journal_entry"]
    entry = entry_info["plaintext"]
    sealed = (FIXTURES / entry_info["file"]).read_text(encoding="ascii")
    push = lambda: relay_client.push_journal(  # noqa: E731
        phone, [(entry["eid"], sealed)], entry_info["base_seq"],
        packet_id=entry_info["packet_id"], transport=transport, retries=0)
    first_packet = push()
    repeated_packet = push()
    assert first_packet == repeated_packet == {
        "accepted": [{"entry_id": entry["eid"], "seq": 1}], "next_cursor": 1}
    assert relay_env["store"].conn.execute(
        "SELECT COUNT(*) FROM sync_journals WHERE node_id='iphone-fixture'"
    ).fetchone()[0] == 1

    # Серверный ACK и независимый канал не подтверждают применение на ПК.
    pc.conn.execute(
        "INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES (?,?,?,?)",
        ("unrelated-channel", "iphone-fixture", 99, 9))
    pc.conn.execute("INSERT INTO sync_peers(node,offset) VALUES ('iphone-fixture',4096)")
    pc.conn.commit()
    assert mobile.publish(pc, transport=transport, relay_retries=0) is True
    before = mobile.unpack(FIRM_KEY, _posted_snapshots(transport)[-1])
    assert before["v"] == 2 and before["relay_peers"].get("iphone-fixture", 0) == 0
    assert before["peers"]["iphone-fixture"] == 4096

    result = relay_sync.run_once(pc, transport=transport, retries=0)
    assert result["applied"] >= 1
    assert pc.get_setting("summary_time", "") == "09:30"
    cursor = pc.conn.execute(
        "SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id=?",
        (relay_sync.CHANNEL, "iphone-fixture")).fetchone()
    assert tuple(cursor) == (1, 1)

    # settings не входят в видимые данные снимка: публикацию обязан вызвать сам новый last_q.
    assert mobile.publish(pc, transport=transport, relay_retries=0) is True
    after = mobile.unpack(FIRM_KEY, _posted_snapshots(transport)[-1])
    assert after["relay_peers"]["iphone-fixture"] == 1
    assert after["peers"]["iphone-fixture"] == 4096
    assert after["snapshot_seq"] > before["snapshot_seq"]
    for snap in (before, after):
        plaintext = json.dumps(snap, ensure_ascii=False)
        assert relay_env["activation"] not in plaintext
        assert "install-pc-fixture" not in plaintext
        assert "license_key" not in snap and "install_id" not in snap

@pytest.mark.parametrize("commercial", [False, True])
def test_relay_disabled_prevents_heartbeat_and_persisted_packet_transmission(relay_env, monkeypatch, commercial):
    pc, transport = relay_env["pc"], relay_env["transport"]
    pc.set_setting("summary_time", "10:15")
    assert relay_sync._enqueue(pc, sync.key_of(pc)) > 0
    before_queue = pc.conn.execute(
        "SELECT packet_id,entries_json,sha256,attempts FROM relay_journal_packets ORDER BY id"
    ).fetchall()
    assert before_queue
    if commercial:
        monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    else:
        sync.disable(pc)
    assert not sync.enabled(pc)
    # Even if the old transport settings still select relay and the node
    # needs a fresh heartbeat, revoked consent must stop before any dispatch.
    pc.set_setting("relay_node_registered", "")
    calls = len(transport.calls)
    with pytest.raises(sync.SyncError):
        relay_sync.run_once(pc, transport=transport, retries=0)
    assert len(transport.calls) == calls
    assert [tuple(row) for row in pc.conn.execute(
        "SELECT packet_id,entries_json,sha256,attempts FROM relay_journal_packets ORDER BY id"
    )] == [tuple(row) for row in before_queue]

def test_relay_revocation_after_claim_stops_packet_before_send(relay_env, monkeypatch):
    pc, transport = relay_env["pc"], relay_env["transport"]
    pc.set_setting("summary_time", "10:15")
    assert relay_sync._enqueue(pc, sync.key_of(pc)) > 0
    before_queue = pc.conn.execute(
        "SELECT packet_id,entries_json,sha256 FROM relay_journal_packets ORDER BY id"
    ).fetchall()
    packet_items = relay_sync._packet_items

    def revoke(row):
        items = packet_items(row)
        sync.disable(pc)
        return items

    monkeypatch.setattr(relay_sync, "_packet_items", revoke)
    calls = len(transport.calls)
    with pytest.raises(sync.SyncError):
        relay_sync.run_once(pc, transport=transport, retries=0)
    assert len(transport.calls) == calls
    assert [tuple(row) for row in pc.conn.execute(
        "SELECT packet_id,entries_json,sha256 FROM relay_journal_packets ORDER BY id"
    )] == [tuple(row) for row in before_queue]
