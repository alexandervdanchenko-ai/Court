"""Реальный HTTPS loopback и постоянное состояние Wi-Fi v2; внешняя сеть не используется."""
import base64
import hashlib
import json
import logging
import socket
import ssl
import time
import uuid
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID

from courtmon import secretstore as SS
from courtmon import relay_sync, sync, wifi
from courtmon.db import Database

KEY = b"W" * 32


class _Advertiser:
    instances = []

    def __init__(self, node, port, host):
        self.node, self.port, self.host = node, port, host
        self.status = "stopped"
        self.starts = self.stops = 0
        self.__class__.instances.append(self)

    def start(self):
        self.starts += 1
        self.status = "published"
        return True

    def stop(self):
        self.stops += 1
        self.status = "stopped"


@pytest.fixture()
def env(tmp_path):
    db = Database(tmp_path / "wifi.db")
    db.set_setting("sync_node", "pc-wifi")
    db.set_setting("sync_key", base64.b64encode(KEY).decode("ascii"))
    clock = [1_800_000_000.0]
    blob = b"exact-wifi-snapshot-v2"
    holder = {"value": (blob, "pc-wifi", 7, hashlib.sha256(blob).hexdigest())}
    server = wifi.WifiServer(
        db, KEY, snapshot_provider=lambda after: holder["value"],
        data_dir=tmp_path / "private", advertiser_factory=_Advertiser,
        time_func=lambda: clock[0],
    )
    yield {"db": db, "server": server, "tmp": tmp_path, "clock": clock, "snapshot": holder}
    server.stop()
    db.conn.close()


def _start(env):
    server = env["server"]
    assert server.start(enabled=True, advertise=False) is True
    return server


def _ssl_context(server):
    # Не системное и не «доверять всем»: единственный trust root — этот cert.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False             # DHCP: проверяется pinned cert, не имя
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=server.identity.certificate_pem)
    return context


def _request(server, method, path, body=None, token=None, idem=None, headers=None, raw=None, timeout=5):
    headers = dict(headers or {})
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if idem is not None:
        headers["Idempotency-Key"] = idem
    if raw is None and body is not None:
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if raw is not None:
        headers.setdefault("Content-Type", "application/json")
    host = server.host
    connection = HTTPConnection(host, server.port, timeout=timeout)
    # HTTPConnection уже умеет корректно составить request; TLS socket создаём явно.
    connection.sock = _ssl_context(server).wrap_socket(
        socket.create_connection((host, server.port), timeout=timeout), server_hostname="CourtMonitor")
    try:
        connection.request(method, path, body=raw, headers=headers)
        response = connection.getresponse()
        data = response.read()
        return response.status, dict(response.getheaders()), data
    finally:
        connection.close()


def _json(response):
    status, headers, raw = response
    assert headers.get("Content-Type", "").startswith("application/json")
    return status, json.loads(raw)


def _qr(server, **kwargs):
    return parse_qs(urlsplit(server.issue_qr(**kwargs)).query)


def _pair(env, node="phone", name="iPhone"):
    server = env["server"]
    if not server.running:
        _start(env)
    query = _qr(server)
    response = _request(server, "POST", "/pair", {
        "code": query["o"][0], "node_id": node, "name": name,
    })
    status, payload = _json(response)
    assert status == 200
    return query, payload


def _entry(q=1, node="phone", table="settings", gid=None, values=None, ts=None, eid=None):
    return {
        "t": table,
        "g": gid or uuid.uuid4().hex,
        "ts": int(time.time() * 1000) if ts is None else ts,
        "n": node,
        "v": values if values is not None else {"key": "check_times", "value": "08:00"},
        "eid": str(eid or uuid.uuid4()),
        "q": q,
    }


def _packet(entries):
    return {"entries": [{"entry_id": entry["eid"], "data": sync.seal(KEY, entry)} for entry in entries]}


def _post_journal(server, token, body, key=None):
    return _request(server, "POST", "/journal", body, token=token, idem=key or str(uuid.uuid4()))


def test_explicit_opt_in_certificate_pairing_snapshot_and_real_https(env):
    server, db = env["server"], env["db"]
    assert server.start() is False
    assert server.running is False
    certificate = server.identity.certificate
    assert certificate.not_valid_before_utc < certificate.not_valid_after_utc
    assert ExtendedKeyUsageOID.SERVER_AUTH in certificate.extensions.get_extension_for_class(
        x509.ExtendedKeyUsage).value
    spki = certificate.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert server.identity.spki_sha256 == hashlib.sha256(spki).hexdigest()
    assert server.identity.spki_sha256 == server.identity.spki_sha256.lower()

    _start(env)
    assert _json(_request(server, "GET", "/snapshot?after=0"))[0] == 401
    query, paired = _pair(env)
    assert set(paired) == {"pair_token", "pc_node", "protocol"}
    assert paired["pc_node"] == "pc-wifi" and paired["protocol"] == 2
    assert query["v"] == ["2"] and query["n"] == ["pc-wifi"]
    assert query["fp"] == [server.identity.spki_sha256]
    assert query["h"] == [server.base_url]
    assert len(query["o"][0]) == 32 and int(query["o"][0], 16).bit_length() <= 128
    assert base64.urlsafe_b64decode(query["k"][0] + "=") == KEY

    token = paired["pair_token"]
    status, headers, raw = _request(server, "GET", "/snapshot?after=6", token=token)
    assert status == 200 and raw == env["snapshot"]["value"][0]
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["X-CourtMon-Node"] == "pc-wifi"
    assert headers["X-CourtMon-Snapshot-Seq"] == "7"
    assert headers["X-CourtMon-SHA256"] == hashlib.sha256(raw).hexdigest()
    status, headers, raw = _request(server, "GET", "/snapshot?after=7", token=token)
    assert status == 204 and raw == b""
    assert _request(server, "GET", "/snapshot?after=bad", token=token)[0] == 400
    for path in ("/", "/pair", "/journal/", "/redirect", "/snapshot/"):
        response = _request(server, "GET", path, token=token)
        assert response[0] == 404 and "Location" not in response[1]
    assert server.pairing.list_pairs() == [{
        "node": "phone", "name": "iPhone", "created_at": env["clock"][0],
    }]
    assert "token" not in json.dumps(server.pairing.list_pairs()).lower()
    raw_identity = server.certificates.path.read_text(encoding="utf-8")
    assert token not in raw_identity and query["o"][0] not in raw_identity


def test_tls_context_rejects_a_different_self_signed_certificate(env):
    server = _start(env)
    other = wifi.CertificateStore(env["tmp"] / "other-identity").load_or_create()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=other.certificate_pem)
    raw = socket.create_connection((server.host, server.port), timeout=2)
    with pytest.raises(ssl.SSLCertVerificationError):
        context.wrap_socket(raw, server_hostname="CourtMonitor")
    raw.close()
    # Неудачный чужой handshake не мешает доверенному pinned cert подключению.
    assert _request(server, "GET", "/not-found")[0] == 404


def test_pairing_five_failures_reuse_expiry_revoke_and_input_shape(env):
    server = env["server"]
    _start(env)
    query = _qr(server)
    code = query["o"][0]
    wrong = "0" * 32 if code != "0" * 32 else "1" * 32
    for attempt in range(5):
        status, payload = _json(_request(server, "POST", "/pair", {
            "code": wrong, "node_id": "phone", "name": "iPhone",
        }))
        assert status == 401 and payload["code"] == "pair_failed"
        assert wrong not in json.dumps(payload)
    assert _request(server, "POST", "/pair", {
        "code": code, "node_id": "phone", "name": "iPhone",
    })[0] == 401

    query, paired = _pair(env)
    token, code = paired["pair_token"], query["o"][0]
    assert _request(server, "POST", "/pair", {
        "code": code, "node_id": "other-phone", "name": "Другой телефон",
    })[0] == 401
    assert _request(server, "GET", "/snapshot?after=0", token=token)[0] == 200
    assert server.pairing.revoke("phone") is True
    assert server.pairing.revoke("phone") is False
    assert _request(server, "GET", "/snapshot?after=0", token=token)[0] == 401
    assert _post_journal(server, token, {"entries": []})[0] == 401
    assert _request(server, "POST", "/commands", {}, token=token, idem="any-command")[0] == 401
    assert server.pairing.list_pairs() == []

    expired = _qr(server)
    env["clock"][0] += wifi.PAIR_TTL + 1
    assert _request(server, "POST", "/pair", {
        "code": expired["o"][0], "node_id": "phone", "name": "iPhone",
    })[0] == 401
    fresh = _qr(server)
    for body in (
        {"code": fresh["o"][0], "node_id": "bad node", "name": "iPhone"},
        {"code": fresh["o"][0], "node_id": "phone", "name": "x" * 81},
        {"code": fresh["o"][0], "node_id": "phone", "name": "bad\nname"},
        {"code": fresh["o"][0], "node_id": "phone"},
    ):
        assert _request(server, "POST", "/pair", body)[0] == 400


def test_journal_idempotency_conflicts_duplicates_cursor_and_shared_dedup(env):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    first = _entry(1, gid="wifi-settings-gid", eid=str(uuid.uuid4()).upper())
    body = _packet([first])
    key = str(uuid.uuid4()).upper()
    status, response = _json(_post_journal(server, token, body, key))
    assert status == 200 and response == {"accepted": [first["eid"]], "duplicates": []}
    assert db.get_setting("check_times") == "08:00"
    assert _json(_post_journal(server, token, body, key)) == (200, response)
    assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 1
    assert db.conn.execute("SELECT idem_key FROM wifi_requests").fetchone()[0] == key
    assert sync.unseal(KEY, body["entries"][0]["data"])["eid"] == first["eid"]

    # Другой packet id, но тот же глобальный eid — duplicate, не второе применение.
    status, response = _json(_post_journal(server, token, body))
    assert status == 200 and response == {"accepted": [], "duplicates": [first["eid"]]}
    changed = _packet([_entry(2, gid="different-body")])
    assert _post_journal(server, token, changed, key)[0] == 409
    assert db.get_setting("summary_time", "") == ""

    second = _entry(2, values={"key": "summary_time", "value": "09:00"})
    status, response = _json(_post_journal(server, token, _packet([second])))
    assert status == 200 and response == {"accepted": [second["eid"]], "duplicates": []}
    assert set(response["accepted"] + response["duplicates"]) == {second["eid"]}
    row = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id=?",
                          (wifi.CHANNEL, "phone")).fetchone()
    assert tuple(row) == (2, 2)
    assert db.conn.execute("SELECT 1 FROM relay_cursors WHERE channel='relay-journal-v2' AND node_id='phone'"
                           ).fetchone() is None

    # Тот же eid с другим sealed bytes конфликтует даже при новом packet id.
    conflict = dict(first, ts=first["ts"] + 1)
    assert _post_journal(server, token, _packet([conflict]))[0] == 409
    assert db.conn.execute("SELECT COUNT(*) FROM wifi_inbox").fetchone()[0] == 2


def test_relay_dedup_is_shared_while_wifi_and_relay_cursors_stay_independent(env):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    first = _entry(1)
    body = _packet([first])
    sealed = body["entries"][0]["data"]
    db.conn.execute("INSERT INTO relay_entry_dedup(eid,node,q,sha256) VALUES(?,?,?,?)",
                    (first["eid"], "phone", 1, hashlib.sha256(sealed.encode("ascii")).hexdigest()))
    db.conn.execute("INSERT INTO relay_cursors(channel,node_id,cursor,last_q) VALUES(?,?,?,?)",
                    ("relay-journal-v2", "phone", 42, 1))
    db.conn.commit()
    status, response = _json(_post_journal(server, token, body))
    assert status == 200 and response == {"accepted": [], "duplicates": [first["eid"]]}
    assert db.conn.execute("SELECT COUNT(*) FROM wifi_inbox").fetchone()[0] == 0
    wifi_cursor = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                  (wifi.CHANNEL,)).fetchone()
    relay_cursor = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                   ("relay-journal-v2",)).fetchone()
    assert tuple(wifi_cursor) == (1, 1) and tuple(relay_cursor) == (42, 1)
    second = _entry(2, values={"key": "summary_time", "value": "09:30"})
    assert _json(_post_journal(server, token, _packet([second])))[1] == {
        "accepted": [second["eid"]], "duplicates": [],
    }
    assert tuple(db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                                 ("relay-journal-v2",)).fetchone()) == (42, 1)


def test_journal_gap_replay_bad_author_and_atomic_rollback(env, monkeypatch):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    gap = _entry(2)
    assert _post_journal(server, token, _packet([gap]))[0] == 409
    assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 0
    assert db.get_setting("check_times", "") == ""

    first = _entry(1)
    assert _post_journal(server, token, _packet([first]))[0] == 200
    replay = _entry(1, values={"key": "summary_time", "value": "10:00"})
    assert _post_journal(server, token, _packet([replay]))[0] == 409
    foreign = _entry(2, node="pc-wifi")
    assert _post_journal(server, token, _packet([foreign]))[0] == 400

    original = sync.apply_entry
    seen = []

    def fail_second(conn, entry):
        result = original(conn, entry)
        if entry.get("n") == "phone":
            seen.append(entry["q"])
            if len(seen) == 2:
                raise RuntimeError("injected apply failure")
        return result

    monkeypatch.setattr(sync, "apply_entry", fail_second)
    entries = [_entry(2, gid="rollback-one"), _entry(3, gid="rollback-two",
               values={"key": "summary_time", "value": "11:00"})]
    assert _post_journal(server, token, _packet(entries))[0] == 500
    assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM wifi_inbox").fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM wifi_requests WHERE author='phone'").fetchone()[0] == 1
    assert db.get_setting("summary_time", "") == ""
    row = db.conn.execute("SELECT last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
                          (wifi.CHANNEL,)).fetchone()
    assert row[0] == 1


def test_unresolved_pending_then_parent_and_tombstone_never_resurrects(env):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    court_gid = uuid.uuid4().hex
    case = _entry(1, table="cases", gid="wifi-case-gid", values={
        "category": "Гражданское дело (ГПК РФ)", "court_id": court_gid,
        "number": "А40-1/2026", "url": "https://court.example/wifi-pending",
    })
    assert _json(_post_journal(server, token, _packet([case])))[1]["accepted"] == [case["eid"]]
    assert db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0] == 1
    court = _entry(2, table="courts", gid=court_gid, values={"name": "Wi-Fi тестовый суд"})
    assert _post_journal(server, token, _packet([court]))[0] == 200
    assert db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0] == 0
    assert db.conn.execute("SELECT url FROM cases WHERE gid='wifi-case-gid'").fetchone()[0] == \
        "https://court.example/wifi-pending"

    stamp = int(time.time() * 1000)
    setting = _entry(3, gid="wifi-tombstone-gid", ts=stamp,
                     values={"key": "summary_time", "value": "12:00"})
    assert _post_journal(server, token, _packet([setting]))[0] == 200
    assert db.get_setting("summary_time") == "12:00"
    tombstone = {"t": "settings", "g": setting["g"], "ts": stamp + 10, "n": "phone", "d": 1,
                 "eid": str(uuid.uuid4()), "q": 4}
    assert _post_journal(server, token, _packet([tombstone]))[0] == 200
    assert db.get_setting("summary_time", "") == ""
    older = _entry(5, gid=setting["g"], ts=stamp + 5,
                   values={"key": "summary_time", "value": "не воскресать"})
    assert _post_journal(server, token, _packet([older]))[0] == 200
    assert db.get_setting("summary_time", "") == ""


def test_commands_decode_dedup_idempotency_and_channel_cursor(env):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    command_id = uuid.uuid4().hex
    command = _entry(1, table="remote_commands", gid=command_id, values={
        "kind": "check_all", "args": "{}", "status": "new", "result": "",
        "origin": "phone", "created_at": "2026-12-22 12:00:00", "done_at": None,
    })
    sealed = sync.seal(KEY, command)
    body = {"command_id": command_id, "entry": sealed}
    status, response = _json(_request(server, "POST", "/commands", body,
                                      token=token, idem=command_id))
    assert status == 200 and response == {"command_id": command_id, "duplicate": False}
    status, response = _json(_request(server, "POST", "/commands", body,
                                      token=token, idem=command_id))
    assert status == 200 and response == {"command_id": command_id, "duplicate": True}
    assert db.conn.execute("SELECT COUNT(*) FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == 1
    assert db.conn.execute("SELECT COUNT(*) FROM relay_command_dedup").fetchone()[0] == 1
    row = db.conn.execute("SELECT cursor FROM relay_cursors WHERE channel=? AND node_id='phone'",
                          (wifi.COMMANDS_CHANNEL,)).fetchone()
    assert row[0] == 1

    foreign = dict(command, n="pc-wifi")
    assert _request(server, "POST", "/commands", {"command_id": command_id, "entry": sync.seal(KEY, foreign)},
                    token=token, idem=command_id)[0] in (400, 409)
    other_id = uuid.uuid4().hex
    wrong_status = _entry(2, table="remote_commands", gid=other_id,
                          values={"kind": "check_all", "status": "done"})
    assert _request(server, "POST", "/commands", {"command_id": other_id, "entry": sync.seal(KEY, wrong_status)},
                    token=token, idem=other_id)[0] == 400
    assert _request(server, "POST", "/commands", body, token=token, idem=str(uuid.uuid4()))[0] == 400


def test_strict_shape_content_type_and_sealed_size_limits(env):
    server = env["server"]
    _query, paired = _pair(env)
    token = paired["pair_token"]
    assert _post_journal(server, token, {"entries": [], "base_seq": 0})[0] == 400
    assert _post_journal(server, token, {"entries": []})[0] == 400
    for bad_key in ("not-a-uuid", uuid.uuid4().hex, "{" + str(uuid.uuid4()) + "}"):
        assert _post_journal(server, token, _packet([_entry(1)]), bad_key)[0] == 400
    assert _request(server, "POST", "/journal", {"entries": []}, token=token, idem=str(uuid.uuid4()),
                    headers={"Content-Type": "text/json"})[0] == 415
    assert _request(server, "POST", "/journal", {"entries": []}, token=token)[0] == 400
    assert _post_journal(server, token, {"entries": [{"entry_id": str(uuid.uuid4()), "data": "é"}]})[0] == 400
    too_long = {"entries": [{"entry_id": str(uuid.uuid4()), "data": "A" * (wifi.MAX_ENTRY_BYTES + 1)}]}
    assert _post_journal(server, token, too_long)[0] == 413
    too_many = {"entries": [{"entry_id": str(uuid.uuid4()), "data": ""}
                            for _ in range(wifi.MAX_ENTRIES + 1)]}
    assert _post_journal(server, token, too_many)[0] == 400
    large_batch = {"entries": [{"entry_id": str(uuid.uuid4()), "data": "A" * 950_000}
                               for _ in range(9)]}
    assert _post_journal(server, token, large_batch)[0] == 413
    command = {"command_id": uuid.uuid4().hex, "entry": "A" * (wifi.MAX_COMMAND_BYTES + 1)}
    assert _request(server, "POST", "/commands", command, token=token, idem=command["command_id"])[0] == 413

    env["snapshot"]["value"] = (b"x" * (wifi.MAX_SNAPSHOT_BYTES + 1), "pc-wifi", 8,
                                hashlib.sha256(b"x" * (wifi.MAX_SNAPSHOT_BYTES + 1)).hexdigest())
    assert _request(server, "GET", "/snapshot?after=0", token=token, timeout=10)[0] == 413


def test_early_content_length_limit_and_no_secret_logging(env, caplog):
    server, token = env["server"], _pair(env)[1]["pair_token"]
    oversized = _request(server, "POST", "/journal", token=token, idem=str(uuid.uuid4()),
                         headers={"Content-Length": str(wifi.MAX_JOURNAL_BODY + 1),
                                  "Content-Type": "application/json"})
    assert oversized[0] == 413

    caplog.set_level(logging.DEBUG)
    query = _qr(server)
    entry = _entry(1)
    sealed = sync.seal(KEY, entry)
    assert _post_journal(server, token, {"entries": [{"entry_id": entry["eid"], "data": sealed}]})[0] == 200
    for secret in (query["o"][0], query["k"][0], token, sealed, query["fp"][0]):
        assert secret not in caplog.text


def test_wifi_apply_is_shared_with_relay_dedup_but_not_server_cursor(env):
    server, db = env["server"], env["db"]
    _query, paired = _pair(env)
    entry = _entry(1)
    sealed = sync.seal(KEY, entry)
    assert _post_journal(server, paired["pair_token"], {
        "entries": [{"entry_id": entry["eid"], "data": sealed}]})[0] == 200
    applied, stats = relay_sync._apply_journal_page(
        db.conn, KEY, "phone", [{"entry_id": entry["eid"], "seq": 1, "data": sealed}], 0)
    assert applied == 0 and stats == {}
    assert db.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup").fetchone()[0] == 1
    relay_cursor = db.conn.execute(
        "SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
        (relay_sync.CHANNEL,)).fetchone()
    assert tuple(relay_cursor) == (1, 1)
    wifi_cursor = db.conn.execute(
        "SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id='phone'",
        (wifi.CHANNEL,)).fetchone()
    assert tuple(wifi_cursor) == (1, 1)


def test_read_timeout_and_failure_rate_limit_are_active_before_auth(env):
    server = env["server"]
    server.read_timeout = 0.2
    server.limiter.maximum = 3
    _start(env)
    context = _ssl_context(server)
    stream = context.wrap_socket(socket.create_connection((server.host, server.port), timeout=2),
                                 server_hostname="CourtMonitor")
    stream.settimeout(2)
    stream.sendall(("POST /pair HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                    "Content-Length: 100\r\nConnection: close\r\n\r\n").encode("ascii"))
    response = stream.recv(4096)
    stream.close()
    assert b" 408 " in response.split(b"\r\n", 1)[0]

    # Отдельно проверяем auth failures, исключая уже учтённый timeout выше.
    server.limiter.success("127.0.0.1")
    for _ in range(3):
        assert _request(server, "GET", "/snapshot?after=0", token="invalid") [0] == 401
    status, headers, _raw = _request(server, "GET", "/snapshot?after=0", token="invalid")
    assert status == 429 and int(headers["Retry-After"]) >= 1


def test_forwarding_inbox_outbox_survive_http_ack_and_reopen(env):
    server, db, path = env["server"], env["db"], env["db"].path
    _query, paired = _pair(env)
    token = paired["pair_token"]
    entry = _entry(1, gid="forward-gid")
    sealed_body = _packet([entry])
    packet_id = str(uuid.uuid4())
    assert _post_journal(server, token, sealed_body, packet_id)[0] == 200
    exact = sealed_body["entries"][0]["data"]
    inbox = db.conn.execute("SELECT * FROM wifi_inbox WHERE eid=?", (entry["eid"],)).fetchone()
    outbox = db.conn.execute("SELECT * FROM wifi_outbox WHERE eid=?", (entry["eid"],)).fetchone()
    assert inbox["data"] == outbox["data"] == exact
    assert (inbox["author"], inbox["q"], inbox["gid"], inbox["via_node"], inbox["packet_id"]) == \
        ("phone", 1, "forward-gid", "pc-wifi", packet_id)
    assert outbox["status"] == "pending" and outbox["forwarded_at"] is None
    batch = server.forwarding_batch()
    assert batch == [{"entry_id": entry["eid"], "author": "phone", "q": 1, "gid": "forward-gid",
                      "data": exact, "sha256": hashlib.sha256(exact.encode("ascii")).hexdigest(),
                      "via_node": "pc-wifi", "packet_id": packet_id}]
    server.stop()
    db.conn.close()

    reopened = Database(path)
    try:
        restarted = wifi.WifiServer(reopened, KEY, data_dir=env["tmp"] / "private")
        assert restarted.forwarding_batch()[0]["data"] == exact
        assert restarted.mark_forwarded(entry["eid"]) is True
        assert restarted.forwarding_batch() == []
        row = reopened.conn.execute("SELECT status,attempts FROM wifi_outbox WHERE eid=?",
                                    (entry["eid"],)).fetchone()
        assert tuple(row) == ("forwarded", 1)
        assert reopened.conn.execute("SELECT data FROM wifi_inbox WHERE eid=?", (entry["eid"],)).fetchone()[0] == exact
    finally:
        reopened.conn.close()


def test_certificate_dpapi_persistence_rotation_and_firm_key_revoke_all(env, monkeypatch):
    store = wifi.CertificateStore(env["tmp"] / "dpapi-identity")
    monkeypatch.setattr(SS, "available", lambda: True)
    monkeypatch.setattr(SS, "_call", lambda name, data: bytes(value ^ 0x5A for value in data))
    first = store.load_or_create()
    raw = store.path.read_text(encoding="utf-8")
    assert "BEGIN PRIVATE KEY" not in raw and wifi.secretstore.PREFIX in raw
    assert store.load_or_create().spki_sha256 == first.spki_sha256
    rotated = store.rotate()
    assert rotated.spki_sha256 != first.spki_sha256
    assert store.load_or_create().spki_sha256 == rotated.spki_sha256

    server = env["server"]
    _query, paired = _pair(env)
    old_token = paired["pair_token"]
    old_fp = server.identity.spki_sha256
    old_url = server.base_url
    server.stop()
    new_qr = parse_qs(urlsplit(server.rotate_certificate(host=old_url)).query)
    assert new_qr["fp"] != [old_fp]
    assert server.pairing.list_pairs() == []
    server.start(enabled=True, advertise=False)
    assert _request(server, "GET", "/snapshot?after=0", token=old_token)[0] == 401
    server.stop()
    assert server.pairing.revoke_all() == 0
    _query, second = _pair(env)
    server.stop()
    assert server.change_firm_key(b"N" * 32) is None
    assert server.pairing.list_pairs() == []
    server.start(enabled=True, advertise=False)
    assert _request(server, "GET", "/snapshot?after=0", token=second["pair_token"])[0] == 401


def test_mdns_fake_service_lifecycle_txt_and_unavailable_fallback(env):
    created = []

    class FakeZC:
        def __init__(self, interfaces=None):
            self.interfaces = interfaces
            self.registered = self.unregistered = self.closed = None
            created.append(self)

        def register_service(self, info):
            self.registered = info

        def unregister_service(self, info):
            self.unregistered = info

        def close(self):
            self.closed = True

    class Info:
        def __init__(self, service_type, name, addresses, port, properties):
            self.type, self.name = service_type, name
            self.addresses, self.port, self.properties = addresses, port, properties

    module = SimpleNamespace(Zeroconf=FakeZC, ServiceInfo=Info)
    advertiser = wifi.MdnsAdvertiser("pc-wifi", 47651, "127.0.0.1", lambda: module)
    assert advertiser.start() is True and advertiser.status == "published"
    info = created[0].registered
    assert info.type == "_courtmon._tcp.local."
    assert info.name == "CourtMonitor-pc-wifi._courtmon._tcp.local."
    assert info.properties == {b"v": b"2", b"node": b"pc-wifi", b"path": b"/"}
    assert info.addresses == [socket.inet_aton("127.0.0.1")]
    advertiser.stop()
    assert created[0].unregistered is info and created[0].closed is True

    def missing():
        raise ImportError("zeroconf unavailable")
    unavailable = wifi.MdnsAdvertiser("pc-wifi", 47651, "127.0.0.1", missing)
    assert unavailable.start() is False and unavailable.status == "unavailable"

    server = env["server"]
    _Advertiser.instances.clear()
    assert server.start(enabled=True, advertise=True) is True
    assert server.mdns_status == "published"
    assert "o=" in server.issue_qr() and "h=https" in server.issue_qr()
    fake = _Advertiser.instances[-1]
    server.stop()
    assert fake.stops == 1 and fake.status == "stopped"


def test_bind_rules_and_firewall_plan_have_no_system_side_effects():
    assert wifi.validate_bind_address("127.0.0.1") == "127.0.0.1"
    assert wifi.validate_bind_address("::1") == "::1"
    assert wifi.validate_bind_address("192.168.1.20", allow_lan=True) == "192.168.1.20"
    assert wifi.validate_bind_address("fd12::20", allow_lan=True) == "fd12::20"
    for host in ("0.0.0.0", "::", "8.8.8.8", "localhost"):
        with pytest.raises(ValueError):
            wifi.validate_bind_address(host, allow_lan=True)
    with pytest.raises(ValueError):
        wifi.validate_bind_address("192.168.1.20")
    plan = wifi.windows_firewall_plan(47651)
    assert plan["profile"] == "Private" and plan["remote_address"] == "LocalSubnet"
    assert plan["local_port"] == 47651 and plan["protocol"] == "TCP"
    assert plan["powershell"][0] == "New-NetFirewallRule"
    assert "Public" not in plan["powershell"] and "Any" not in plan["powershell"]
    with pytest.raises(ValueError):
        wifi.windows_firewall_plan(0)
