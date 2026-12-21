"""Первый срез Wi-Fi: реальные HTTPS, SQLite и v2-форматы без внешней сети."""
import base64
import hashlib
import http.client
import json
import logging
import ssl
import time
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from courtmon import mobile, relay_sync, sync, wifi_sync
from courtmon.db import Database

FIRM_KEY = b"W" * 32


def _request(server, method, path, body=None, token=None, idem=None, fingerprint=None,
             content_type="application/json", content_length=None):
    # Только тестовый pinned client: обычная CA-проверка заменена обязательной
    # проверкой SPKI до передачи Authorization и тела запроса.
    conn = http.client.HTTPSConnection(server.host, server.port, timeout=10,
                                       context=ssl._create_unverified_context())
    try:
        conn.connect()
        wifi_sync.verify_peer(conn.sock.getpeercert(binary_form=True),
                              fingerprint or server.certificate.fingerprint)
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if idem is not None:
            headers["Idempotency-Key"] = idem
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
            headers["Content-Type"] = content_type
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = content_type
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        result = SimpleNamespace(status=response.status, headers={k.lower(): v for k, v in response.getheaders()},
                                 data=raw)
        result.json = lambda: json.loads(raw.decode("utf-8")) if raw else None
        return result
    finally:
        conn.close()


def _pair(server, node="phone", name="Телефон"):
    query = parse_qs(urlsplit(server.pair_url()).query)
    response = _request(server, "POST", "/pair", {"code": query["o"][0], "node_id": node, "name": name})
    assert response.status == 200, response.data
    return query, response.json()


def _entry(node="phone", q=1, table="settings", gid=None, values=None, ts=None, eid=None):
    return {"t": table, "g": gid or uuid.uuid4().hex,
            "ts": int(time.time() * 1000) if ts is None else ts, "n": node,
            "v": values if values is not None else {"key": "check_times", "value": "08:00"},
            "eid": str(eid or uuid.uuid4()), "q": q}


def _journal(server, token, entries, idem=None):
    body = {"entries": [{"entry_id": entry["eid"], "data": sync.seal(FIRM_KEY, entry)} for entry in entries]}
    return _request(server, "POST", "/journal", body, token, idem or str(uuid.uuid4()))


def _command(server, token, command_id=None, body=None):
    command_id = command_id or uuid.uuid4().hex
    if body is None:
        entry = _entry(q=0, table="remote_commands", gid=command_id,
                       values={"kind": "check_all", "args": "{}", "status": "new", "result": "",
                               "origin": "phone", "created_at": "2026-12-22 12:00:00", "done_at": None})
        body = {"command_id": command_id, "entry": sync.seal(FIRM_KEY, entry)}
    return command_id, _request(server, "POST", "/commands", body, token, command_id), body


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "wifi.db"
    db = Database(path)
    db.set_setting("sync_node", "pc-wifi")
    db.set_setting("sync_name", "ПК")
    db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
    db.set_setting("sync_channel", "wifi")
    sync._set_flag(db.conn, "on", 1)
    db.conn.commit()
    db.conn.close()
    blob = mobile.pack(FIRM_KEY, {"v": 2, "node": "pc-wifi", "snapshot_seq": 7,
                                  "generated_utc": 1, "cases": []})
    server = wifi_sync.WifiServer(path, lambda _db: wifi_sync.Snapshot(blob, 7)).start()
    yield SimpleNamespace(path=path, server=server, blob=blob)
    server.close()


def test_pairing_qr_token_hash_single_use_and_snapshot_auth(env):
    server = env.server
    query, paired = _pair(server)
    assert query["v"] == ["2"] and query["n"] == ["pc-wifi"]
    assert query["h"] == [server.origin] and query["fp"] == [server.certificate.fingerprint]
    key = base64.urlsafe_b64decode(query["k"][0] + "=" * (-len(query["k"][0]) % 4))
    assert key == FIRM_KEY and len(query["o"][0]) >= 20
    token = paired["pair_token"]
    assert paired["pc_node"] == "pc-wifi" and paired["protocol"] == 2
    assert len(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) == 32
    db = Database(env.path)
    try:
        row = db.conn.execute("SELECT * FROM wifi_tokens").fetchone()
        assert row["token_hash"] == hashlib.sha256(token.encode("ascii")).hexdigest()
        assert token not in tuple(row)
    finally:
        db.conn.close()
    assert _request(server, "POST", "/pair", {"code": query["o"][0], "node_id": "other", "name": "x"}).status == 403
    assert _request(server, "GET", "/snapshot").status == 401
    assert _request(server, "GET", "/snapshot", token="wrong").status == 401
    assert _request(server, "GET", "/snapshot", token=token).status == 200


def test_pairing_expires_and_five_wrong_codes_invalidate_qr(env):
    server = env.server
    query = parse_qs(urlsplit(server.pair_url()).query)
    db = Database(env.path)
    db.conn.execute("UPDATE wifi_pairing_state SET expires_at=?", (time.time() - 1,))
    db.conn.commit()
    db.conn.close()
    response = _request(server, "POST", "/pair", {"code": query["o"][0], "node_id": "phone", "name": "x"})
    assert response.status == 403 and response.json()["code"] == "pairing_denied"

    query = parse_qs(urlsplit(server.pair_url()).query)
    for _ in range(5):
        response = _request(server, "POST", "/pair", {"code": "wrong", "node_id": "phone", "name": "x"})
        assert response.status == 403
    response = _request(server, "POST", "/pair", {"code": query["o"][0], "node_id": "phone", "name": "x"})
    assert response.status == 403
    db = Database(env.path)
    try:
        assert db.conn.execute("SELECT COUNT(*) FROM wifi_pairing_state").fetchone()[0] == 0
    finally:
        db.conn.close()


def test_revoke_and_repair_replaces_old_token(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    db = Database(env.path)
    assert wifi_sync.revoke(db, "phone") == 1
    db.conn.close()
    assert _request(server, "GET", "/snapshot", token=token).status == 401

    _query, first = _pair(server)
    _query, second = _pair(server)
    assert _request(server, "GET", "/snapshot", token=first["pair_token"]).status == 401
    assert _request(server, "GET", "/snapshot", token=second["pair_token"]).status == 200


def test_snapshot_bytes_headers_and_after(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    response = _request(server, "GET", "/snapshot?after=6", token=token)
    assert response.status == 200 and response.data == env.blob
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-courtmon-node"] == "pc-wifi"
    assert response.headers["x-courtmon-snapshot-seq"] == "7"
    assert response.headers["x-courtmon-sha256"] == hashlib.sha256(env.blob).hexdigest()
    assert mobile.unpack(FIRM_KEY, response.data)["snapshot_seq"] == 7
    assert _request(server, "GET", "/snapshot?after=7", token=token).status == 204
    assert _request(server, "GET", "/snapshot?after=8", token=token).status == 204


def test_wrong_spki_is_rejected_before_request(env):
    other = wifi_sync.generate_certificate("127.0.0.1")
    assert other.fingerprint != env.server.certificate.fingerprint
    with pytest.raises(wifi_sync.WifiError) as caught:
        _request(env.server, "GET", "/snapshot", fingerprint=other.fingerprint)
    assert caught.value.code == "tls_pin_mismatch"


def test_journal_apply_idempotent_replay_and_shared_dedup(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    entry = _entry()
    idem = str(uuid.uuid4())
    body = {"entries": [{"entry_id": entry["eid"], "data": sync.seal(FIRM_KEY, entry)}]}
    first = _request(server, "POST", "/journal", body, token, idem)
    assert first.status == 200 and first.json() == {"accepted": [entry["eid"]], "duplicates": []}
    replay = _request(server, "POST", "/journal", body, token, idem)
    assert replay.status == 200 and replay.json() == first.json()
    duplicate = _request(server, "POST", "/journal", body, token, str(uuid.uuid4()))
    assert duplicate.status == 200 and duplicate.json() == {"accepted": [], "duplicates": [entry["eid"]]}
    db = Database(env.path)
    try:
        assert db.get_setting("check_times") == "08:00"
        assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 1
        assert db.conn.execute("SELECT COUNT(*) FROM wifi_journal").fetchone()[0] == 1
        assert db.conn.execute("SELECT last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                               (relay_sync.CHANNEL,)).fetchone()[0] == 1
        stored = db.conn.execute("SELECT data FROM wifi_journal").fetchone()[0]
        assert sync.unseal(FIRM_KEY, stored)["eid"] == entry["eid"]
    finally:
        db.conn.close()


def test_journal_conflict_gap_and_corruption_roll_back_packet(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    gap = _entry(q=2)
    assert _journal(server, token, [gap]).status == 409
    first = _entry(q=1)
    body = {"entries": [{"entry_id": first["eid"], "data": sync.seal(FIRM_KEY, first)}]}
    raw = bytearray(base64.b64decode(body["entries"][0]["data"]))
    raw[-1] ^= 1
    body["entries"][0]["data"] = base64.b64encode(raw).decode("ascii")
    corrupted = _request(server, "POST", "/journal", body, token, str(uuid.uuid4()))
    assert corrupted.status == 400 and corrupted.json()["code"] == "invalid_entry"
    db = Database(env.path)
    try:
        assert db.get_setting("check_times", "") == ""
        assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM wifi_journal").fetchone()[0] == 0
    finally:
        db.conn.close()
    assert _journal(server, token, [first]).status == 200
    other = _entry(q=1, gid="another-gid", values={"key": "summary_time", "value": "09:00"})
    replay = _journal(server, token, [other])
    assert replay.status == 409 and replay.json()["code"] == "journal_q_replay"


def test_idempotency_key_cannot_be_reused_for_other_body(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    idem = str(uuid.uuid4())
    assert _journal(server, token, [_entry(q=1)], idem).status == 200
    conflict = _journal(server, token, [_entry(q=2, values={"key": "summary_time", "value": "09:00"})], idem)
    assert conflict.status == 409 and conflict.json()["code"] == "idempotency_conflict"
    db = Database(env.path)
    try:
        assert db.get_setting("summary_time", "") == ""
    finally:
        db.conn.close()


def test_command_applied_once_and_binding_checked(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    command_id, first, body = _command(server, token)
    assert first.status == 200 and first.json() == {"command_id": command_id, "duplicate": False}
    _same, replay, _body = _command(server, token, command_id, body)
    assert replay.status == 200 and replay.json() == first.json()
    db = Database(env.path)
    try:
        rows = db.conn.execute("SELECT * FROM remote_commands WHERE gid=?", (command_id,)).fetchall()
        assert len(rows) == 1 and rows[0]["status"] == "new"
        assert db.conn.execute("SELECT COUNT(*) FROM relay_command_dedup").fetchone()[0] == 1
        assert db.conn.execute("SELECT COUNT(*) FROM wifi_commands").fetchone()[0] == 1
    finally:
        db.conn.close()
    bad_id = uuid.uuid4().hex
    entry = _entry(q=0, table="remote_commands", gid=uuid.uuid4().hex,
                   values={"kind": "check_all", "args": "{}", "status": "new"})
    response = _request(server, "POST", "/commands",
                        {"command_id": bad_id, "entry": sync.seal(FIRM_KEY, entry)}, token, bad_id)
    assert response.status == 400 and response.json()["code"] == "invalid_command"


def test_tombstone_is_not_resurrected_by_later_stale_wifi_entry(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    gid = uuid.uuid4().hex
    created = _entry(q=1, gid=gid, ts=1000)
    tombstone = {"t": "settings", "g": gid, "ts": 3000, "n": "phone", "d": 1,
                 "eid": str(uuid.uuid4()), "q": 2}
    stale = _entry(q=3, gid=gid, ts=2000, values={"key": "check_times", "value": "23:59"})
    assert _journal(server, token, [created]).status == 200
    assert _journal(server, token, [tombstone]).status == 200
    assert _journal(server, token, [stale]).status == 200
    db = Database(env.path)
    try:
        assert db.get_setting("check_times", "") == ""
        assert db.conn.execute("SELECT COUNT(*) FROM settings WHERE gid=?", (gid,)).fetchone()[0] == 0
    finally:
        db.conn.close()


def test_payload_content_type_and_missing_idempotency_limits(env):
    server = env.server
    _query, paired = _pair(server)
    token = paired["pair_token"]
    body = {"entries": [{"entry_id": str(uuid.uuid4()), "data": "x"}]}
    missing = _request(server, "POST", "/journal", body, token)
    assert missing.status == 400
    wrong_type = _request(server, "POST", "/journal", body, token, str(uuid.uuid4()), content_type="text/plain")
    assert wrong_type.status == 415
    # Клиент получает ранний 413 по объявленному Content-Length, не отправляя
    # многомегабайтное тело в уже закрытый сервером TLS-сокет.
    response = _request(server, "POST", "/journal", token=token, idem=str(uuid.uuid4()),
                        content_length=wifi_sync.MAX_JSON_BODY + 1)
    assert response.status == 413


def test_successful_requests_do_not_log_secrets(env, caplog):
    caplog.set_level(logging.DEBUG)
    query, paired = _pair(env.server)
    token = paired["pair_token"]
    entry = _entry()
    sealed = sync.seal(FIRM_KEY, entry)
    response = _request(env.server, "POST", "/journal",
                        {"entries": [{"entry_id": entry["eid"], "data": sealed}]}, token, str(uuid.uuid4()))
    assert response.status == 200
    for secret in (query["o"][0], query["k"][0], token, sealed, query["fp"][0]):
        assert secret not in caplog.text


def test_wifi_entry_is_duplicate_when_same_bytes_arrive_through_relay(env):
    server = env.server
    _query, paired = _pair(server)
    entry = _entry()
    data = sync.seal(FIRM_KEY, entry)
    body = {"entries": [{"entry_id": entry["eid"], "data": data}]}
    response = _request(server, "POST", "/journal", body, paired["pair_token"], str(uuid.uuid4()))
    assert response.status == 200
    db = Database(env.path)
    try:
        # Имитация следующего relay-цикла с seq того же автора. Wi-Fi не менял
        # серверный cursor, но поделился фактическим last_q и общим eid dedup.
        applied, stats = relay_sync._apply_journal_page(
            db.conn, FIRM_KEY, "phone", [{"entry_id": entry["eid"], "seq": 1, "data": data}], 0)
        assert applied == 0 and stats == {}
        assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 1
        cursor = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                 (relay_sync.CHANNEL,)).fetchone()
        assert tuple(cursor) == (1, 1)
    finally:
        db.conn.close()
