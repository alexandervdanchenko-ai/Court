"""Wi-Fi gateway: exact-lines recovery, persistent relay packet и per-channel ACK."""
import base64
import hashlib
import json
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from admincenter import create_app
from admincenter.relay import register_relay
from courtmon import relay_client, relay_sync, sync, wifi, wifi_gateway
from courtmon.db import Database

KEY = b"G" * 32


class Transport:
    def __init__(self, client):
        self.client = client
        self.calls = []
        self.drop_next_journal = False
        self.force_gateway_base_mismatch = False

    def __call__(self, method, url, **kwargs):
        parsed = urlsplit(url)
        query = urlencode(kwargs.get("params") or {})
        target = parsed.path + (("?" + query) if query else "")
        if method == "POST" and parsed.path == "/api/sync/journal" and (kwargs.get("json") or {}).get("paired_gateway"):
            self.calls.append(kwargs["json"])
            if self.force_gateway_base_mismatch:
                raise relay_client.RelayError("Конфликт base", status=409, code="journal_base_mismatch")
        response = self.client.open(target, method=method, json=kwargs.get("json"),
                                    headers=kwargs.get("headers"))
        if self.drop_next_journal and method == "POST" and parsed.path == "/api/sync/journal" \
                and (kwargs.get("json") or {}).get("paired_gateway"):
            self.drop_next_journal = False
            raise relay_client.RelayError("Потерян ответ после commit", code="network_error")
        return response


def configure(path, install_id, node, activation, root=None):
    db = Database(path)
    for key, value in {"install_id": install_id, "sync_node": node, "sync_name": node,
                       "sync_key": base64.b64encode(KEY).decode(), "sync_channel": "auto",
                       "license_server": "https://admin.test", "license_key": activation,
                       "wifi_enabled": "1"}.items():
        db.set_setting(key, value)
    if root is not None:
        db.set_setting("sync_dir", str(root))
    sync._set_flag(db.conn, "on", 1)
    db.conn.commit()
    return db


@pytest.fixture
def env(tmp_path):
    app = create_app(tmp_path / "server.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firm = store.create_firm("Фирма", seats=2)
    activation = store.issue_key(firm)
    client = app.test_client()
    for install in ("pc-install", "other-install"):
        assert client.post("/api/activate", json={"key": activation, "install_id": install}).status_code == 200
    a = configure(tmp_path / "a.db", "pc-install", "pc-a", activation, tmp_path / "cloud")
    b = configure(tmp_path / "b.db", "other-install", "pc-b", activation)
    transport = Transport(client)
    relay_sync.heartbeat(a, transport=transport, retries=0)
    relay_sync.heartbeat(b, transport=transport, retries=0)
    wifi.install(a.conn)
    wifi_gateway.install(a.conn)
    yield {"a": a, "b": b, "transport": transport, "store": store, "tmp": tmp_path}
    a.conn.close()
    b.conn.close()


def queue_entry(db, q=1, author="phone-wifi", value="08:15"):
    entry = {"t": "settings", "g": "check_times", "ts": int(time.time() * 1000), "n": author,
             "v": {"key": "check_times", "value": value}, "eid": str(uuid.uuid4()), "q": q}
    data = sync.seal(KEY, entry)
    eid = entry["eid"]
    db.conn.execute(
        "INSERT INTO wifi_outbox(eid,author,q,gid,data,sha256,via_node,packet_id,received_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (eid, author, q, entry["g"], data, hashlib.sha256(data.encode("ascii")).hexdigest(),
         "pc-a", str(uuid.uuid4()), time.time()))
    db.conn.commit()
    return entry, data


def test_gateway_forwards_same_bytes_to_file_relay_and_other_pc(env):
    a, b, transport = env["a"], env["b"], env["transport"]
    entry, sealed = queue_entry(a)
    result = wifi_gateway.run_once(a, transport=transport, retries=0)
    assert result == {"file": 1, "relay": 1, "forwarded": 1, "pending": 0, "errors": []}
    journal = sync._journal(sync.root(a), "phone-wifi")
    assert journal.read_text(encoding="ascii") == sealed + "\n"
    row = env["store"].conn.execute("SELECT * FROM sync_journals WHERE entry_id=?", (entry["eid"],)).fetchone()
    assert row["node_id"] == "phone-wifi" and row["via_node"] == "pc-a" and row["data"] == sealed
    assert a.conn.execute("SELECT status FROM wifi_outbox WHERE eid=?", (entry["eid"],)).fetchone()[0] == "forwarded"
    assert {r[0] for r in a.conn.execute("SELECT channel FROM wifi_gateway_acks")} == {"file", "relay"}

    pulled = relay_sync.run_once(b, transport=transport, retries=0)
    assert pulled["applied"] >= 1
    assert b.get_setting("check_times") == "08:15"
    # Повтор не создаёт файловых строк или server seq.
    assert wifi_gateway.run_once(a, transport=transport, retries=0)["pending"] == 0
    assert journal.read_text(encoding="ascii") == sealed + "\n"


def test_lost_relay_ack_reuses_packet_and_reconciles_without_reencrypting(env):
    a, transport = env["a"], env["transport"]
    entry, sealed = queue_entry(a)
    transport.drop_next_journal = True
    failed = wifi_gateway.run_once(a, transport=transport, retries=0)
    assert failed["file"] == 1 and failed["relay"] == 0 and failed["pending"] == 1
    assert failed["errors"] == ["relay: network_error"]
    packet = a.conn.execute("SELECT * FROM wifi_gateway_packets").fetchone()
    original_body = transport.calls[-1]
    original_packet = packet["packet_id"]
    # Имитация потерянного server idempotency и явного base mismatch: тот же пакет сверяется по GET.
    env["store"].conn.execute("DELETE FROM sync_requests WHERE idem_key=?", (original_packet,))
    env["store"].conn.commit()
    transport.force_gateway_base_mismatch = True
    recovered = wifi_gateway.run_once(a, transport=transport, retries=0)
    assert recovered["relay"] == 1 and recovered["forwarded"] == 1 and recovered["pending"] == 0
    assert transport.calls[-1] == original_body
    assert transport.calls[-2] == original_body
    assert json.loads(packet["entries_json"])[0]["data"] == sealed
    assert a.conn.execute("SELECT COUNT(*) FROM wifi_gateway_packets").fetchone()[0] == 0
    assert env["store"].conn.execute("SELECT COUNT(*) FROM sync_journals WHERE entry_id=?",
                                     (entry["eid"],)).fetchone()[0] == 1


def test_file_exact_lines_recovers_overlap_and_partial_tail(tmp_path):
    root = tmp_path / "cloud"
    lines = ["first-sealed", "second-sealed", "third-sealed"]
    path = sync._journal(root, "phone-wifi")
    wifi_gateway.append_exact_lines(root, "phone-wifi", lines[:2])
    # commit файла произошёл, SQLite ACK нет: повтор пакета не дублирует overlap.
    wifi_gateway.append_exact_lines(root, "phone-wifi", lines)
    assert path.read_text(encoding="ascii") == "\n".join(lines) + "\n"
    path.write_bytes(("\n".join(lines[:2]) + "\nthird-se").encode("ascii"))
    wifi_gateway.append_exact_lines(root, "phone-wifi", lines)
    assert path.read_text(encoding="ascii") == "\n".join(lines) + "\n"
    path.write_bytes(b"unrelated-partial")
    with pytest.raises(OSError):
        wifi_gateway.append_exact_lines(root, "phone-wifi", lines)


def test_wifi_only_never_opens_external_channels(env):
    a, transport = env["a"], env["transport"]
    _entry, _sealed = queue_entry(a)
    a.set_setting("sync_channel", "wifi")
    before = len(transport.calls)
    result = wifi_gateway.run_once(a, transport=transport, retries=0)
    assert result["pending"] == 1 and result["forwarded"] == 0 and result["errors"] == []
    assert len(transport.calls) == before
    assert not sync.root(a).exists()
