"""Проверки интернет-ретранслятора: Flask test_client, без сети и расшифровки данных."""
import base64
import hashlib
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from admincenter import create_app  # noqa: E402
from admincenter.relay import register_relay  # noqa: E402


def _line(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return base64.b64encode(b"ciphertext:" + value).decode("ascii")


def _snapshot_body(node_id, blob):
    return {"node_id": node_id, "blob_b64": base64.b64encode(blob).decode("ascii"),
            "sha256": hashlib.sha256(blob).hexdigest()}


def _headers(env, install="install-a1", key=None, idem=None):
    result = {"Authorization": f"Bearer {key or env['keys']['a']}",
              "X-CourtMon-Install-Id": install}
    if idem is not None:
        result["Idempotency-Key"] = str(idem)
    return result


def _register(env, install="install-a1", node="pc-a1", firm="a"):
    return env["client"].put(
        "/api/sync/node", json={"node_id": node, "heartbeat": _line(node)},
        headers=_headers(env, install, env["keys"][firm], uuid.uuid4()))


def _push_snapshot(env, install, node, blob, upload_id=None, firm="a"):
    upload_id = upload_id or uuid.uuid4()
    return env["client"].post(
        "/api/sync/snapshot", json=_snapshot_body(node, blob),
        headers=_headers(env, install, env["keys"][firm], upload_id)), upload_id


@pytest.fixture()
def env(tmp_path):
    app = create_app(tmp_path / "relay.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firms = {"a": store.create_firm("Фирма А", seats=3),
             "b": store.create_firm("Фирма Б", seats=1)}
    keys = {name: store.issue_key(firm_id) for name, firm_id in firms.items()}
    client = app.test_client()
    for install, firm in (("install-a1", "a"), ("install-a2", "a"), ("install-b1", "b")):
        response = client.post("/api/activate", json={"key": keys[firm], "install_id": install})
        assert response.status_code == 200
    return {"app": app, "client": client, "store": store,
            "firms": firms, "keys": keys}


@pytest.fixture()
def linked(env):
    assert _register(env, "install-a1", "pc-a1").status_code == 200
    assert _register(env, "install-a2", "pc-a2").status_code == 200
    assert _register(env, "install-b1", "pc-b1", "b").status_code == 200
    return env


def test_snapshot_full_cycle_between_nodes_of_one_firm(linked):
    env = linked
    blob = b"\x11encrypted-mobile-pack\x22"
    response, upload_id = _push_snapshot(env, "install-a1", "pc-a1", blob)
    assert response.status_code == 201, response.get_json()
    first = response.get_json()
    assert first["server_seq"] == 1 and first["duplicate"] is False

    # Потерянный ответ: тот же UUID и те же байты не создают второй снимок.
    repeat, _ = _push_snapshot(env, "install-a1", "pc-a1", blob, upload_id)
    assert repeat.status_code == 200
    assert repeat.get_json()["server_seq"] == first["server_seq"]
    assert repeat.get_json()["duplicate"] is True

    # Другой узел той же фирмы получает точные зашифрованные байты.
    incoming = env["client"].get(
        "/api/sync/snapshot?node_id=pc-a1", headers=_headers(env, "install-a2"))
    assert incoming.status_code == 200
    item = incoming.get_json()["items"][0]
    assert base64.b64decode(item["blob_b64"]) == blob
    assert item["upload_id"] == str(upload_id)
    assert item["sha256"] == hashlib.sha256(blob).hexdigest()

    assert env["client"].get(
        "/api/sync/snapshot?node_id=pc-a1&after=1",
        headers=_headers(env, "install-a2")).get_json() == {"items": []}
    latest = env["client"].get("/api/sync/snapshot", headers=_headers(env, "install-a2"))
    assert [x["node_id"] for x in latest.get_json()["items"]] == ["pc-a1"]


def test_snapshot_idempotency_conflict_and_changed_ciphertext(linked):
    env = linked
    upload_id = uuid.uuid4()
    response, _ = _push_snapshot(env, "install-a1", "pc-a1", b"first", upload_id)
    assert response.status_code == 201
    changed, _ = _push_snapshot(env, "install-a1", "pc-a1", b"changed", upload_id)
    assert changed.status_code == 409
    assert changed.get_json()["code"] == "idempotency_conflict"

    # Даже с новым upload_id подмена байта без смены внешнего хеша отклоняется.
    body = _snapshot_body("pc-a1", b"correct")
    body["blob_b64"] = base64.b64encode(b"corrupt").decode("ascii")
    response = env["client"].post(
        "/api/sync/snapshot", json=body,
        headers=_headers(env, idem=uuid.uuid4()))
    assert response.status_code == 400
    assert response.get_json()["code"] == "invalid_request"


def test_authentication_firm_scope_and_node_binding(linked):
    env = linked
    # Неверный ключ и ключ другой фирмы для этой установки запрещены.
    response = env["client"].get("/api/sync/nodes", headers=_headers(env, key="wrong"))
    assert response.status_code == 403 and response.get_json()["code"] == "access_denied"
    response = env["client"].get(
        "/api/sync/nodes", headers=_headers(env, key=env["keys"]["b"]))
    assert response.status_code == 403
    response = env["client"].get("/api/sync/nodes")
    assert response.status_code == 401 and response.get_json()["code"] == "auth_required"

    # Чужой узел при чтении не отличается от несуществующего.
    for node in ("pc-a1", "missing-node"):
        response = env["client"].get(
            f"/api/sync/snapshot?node_id={node}",
            headers=_headers(env, "install-b1", env["keys"]["b"]))
        assert response.status_code == 404 and response.get_json()["code"] == "not_found"

    # Даже имея валидную установку другой фирмы, нельзя писать от чужого node_id.
    response, _ = _push_snapshot(env, "install-b1", "pc-a1", b"forbidden", firm="b")
    assert response.status_code == 403
    response = _register(env, "install-a2", "pc-a1")
    assert response.status_code == 409 and response.get_json()["code"] == "node_binding_conflict"
    response = _register(env, "install-a1", "another-node")
    assert response.status_code == 409


def test_revoked_key_and_blocked_firm_stop_access(linked):
    env = linked
    env["store"].revoke_key(env["keys"]["a"])
    response = env["client"].get("/api/sync/nodes", headers=_headers(env))
    assert response.status_code == 403

    # Активный ключ другой установки фирмы Б блокируется вместе с подпиской.
    env["store"].set_status(env["firms"]["b"], "blocked")
    response = env["client"].get(
        "/api/sync/nodes", headers=_headers(env, "install-b1", env["keys"]["b"]))
    assert response.status_code == 403 and response.get_json()["code"] == "license_locked"


def _push_journal(env, install, node, base_seq, entries, packet_id=None, via=None, firm="a"):
    body = {"node_id": node, "base_seq": base_seq,
            "entries": [{"entry_id": str(eid), "data": data} for eid, data in entries]}
    if via is not None:
        body["via_node"] = via
    packet_id = packet_id or uuid.uuid4()
    return env["client"].post(
        "/api/sync/journal", json=body,
        headers=_headers(env, install, env["keys"][firm], packet_id)), packet_id


def test_journal_cursor_idempotency_and_stale_base_replay(linked):
    env = linked
    e1, e2, e3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    response, packet_id = _push_journal(
        env, "install-a1", "pc-a1", 0, [(e1, _line("one")), (e2, _line("two"))])
    assert response.status_code == 200, response.get_json()
    assert response.get_json() == {
        "accepted": [{"entry_id": str(e1), "seq": 1}, {"entry_id": str(e2), "seq": 2}],
        "next_cursor": 2,
    }
    repeat, _ = _push_journal(
        env, "install-a1", "pc-a1", 0,
        [(e1, _line("one")), (e2, _line("two"))], packet_id)
    assert repeat.status_code == 200 and repeat.get_json() == response.get_json()

    page = env["client"].get(
        "/api/sync/journal?node_id=pc-a1&after=0&limit=1", headers=_headers(env, "install-a2"))
    assert page.status_code == 200
    assert page.get_json()["next_cursor"] == 1 and page.get_json()["has_more"] is True
    assert page.get_json()["entries"] == [{"entry_id": str(e1), "seq": 1, "data": _line("one")}]
    page2 = env["client"].get(
        "/api/sync/journal?node_id=pc-a1&after=1&limit=1", headers=_headers(env, "install-a2"))
    assert page2.get_json()["next_cursor"] == 2 and page2.get_json()["has_more"] is False
    assert page2.get_json()["entries"][0]["entry_id"] == str(e2)

    # Старый base_seq не может откатить/раздвоить журнал, новая запись не сохраняется.
    stale, _ = _push_journal(env, "install-a1", "pc-a1", 0, [(e3, _line("three"))])
    assert stale.status_code == 409 and stale.get_json()["code"] == "journal_base_mismatch"
    current = env["client"].get(
        "/api/sync/journal?node_id=pc-a1&after=0", headers=_headers(env, "install-a2"))
    assert len(current.get_json()["entries"]) == 2

    # Пакет из уже принятой и новой записи сохраняет порядок ответа и прежний seq дубликата.
    mixed, _ = _push_journal(
        env, "install-a1", "pc-a1", 2, [(e1, _line("one")), (e3, _line("three"))])
    assert mixed.status_code == 200
    assert mixed.get_json()["accepted"] == [
        {"entry_id": str(e1), "seq": 1}, {"entry_id": str(e3), "seq": 3}]
    assert mixed.get_json()["next_cursor"] == 3


def test_journal_reused_entry_id_with_other_ciphertext_conflicts(linked):
    env = linked
    entry_id = uuid.uuid4()
    response, _ = _push_journal(env, "install-a1", "pc-a1", 0, [(entry_id, _line("original"))])
    assert response.status_code == 200
    # Пакет состоит только из дубликата, поэтому base не мешает добраться до проверки хеша.
    conflict, _ = _push_journal(env, "install-a1", "pc-a1", 0, [(entry_id, _line("forged"))])
    assert conflict.status_code == 409
    assert conflict.get_json()["code"] == "idempotency_conflict"


def test_gateway_forwards_journal_without_changing_author(linked):
    env = linked
    entry_id = uuid.uuid4()
    response, _ = _push_journal(
        env, "install-a2", "pc-a1", 0, [(entry_id, _line("via-pc"))], via="pc-a2")
    assert response.status_code == 200
    assert response.get_json()["accepted"][0]["seq"] == 1
    row = env["store"].conn.execute(
        "SELECT node_id,via_node,data FROM sync_journals WHERE entry_id=?", (str(entry_id),)).fetchone()
    assert dict(row) == {"node_id": "pc-a1", "via_node": "pc-a2", "data": _line("via-pc")}
    response, _ = _push_journal(
        env, "install-a2", "pc-a1", 0, [(uuid.uuid4(), _line("bad-via"))], via="pc-a1")
    assert response.status_code == 403


def _push_command(env, install, node, command_id, entry, via=None, firm="a"):
    body = {"node_id": node, "command_id": command_id, "entry": entry}
    if via is not None:
        body["via_node"] = via
    return env["client"].post(
        "/api/sync/commands", json=body,
        headers=_headers(env, install, env["keys"][firm], command_id))


def test_phone_commands_cursor_duplicates_and_gateway(linked):
    env = linked
    command_id = uuid.uuid4().hex  # gid существующего remote_commands бывает UUID без дефисов
    response = _push_command(env, "install-a1", "pc-a1", command_id, _line("check-all"))
    assert response.status_code == 201
    assert response.get_json() == {"command_id": command_id, "seq": 1, "duplicate": False}
    repeat = _push_command(env, "install-a1", "pc-a1", command_id, _line("check-all"))
    assert repeat.status_code == 200 and repeat.get_json()["duplicate"] is True

    # Gateway повторяет неизменную запись телефона с тем же gid; второй seq не появляется.
    gateway = _push_command(
        env, "install-a2", "pc-a1", command_id, _line("check-all"), via="pc-a2")
    assert gateway.status_code == 200 and gateway.get_json() == {
        "command_id": command_id, "seq": 1, "duplicate": True}
    second_id = str(uuid.uuid4())
    gateway_new = _push_command(
        env, "install-a2", "pc-a1", second_id, _line("add-case"), via="pc-a2")
    assert gateway_new.status_code == 201 and gateway_new.get_json()["seq"] == 2

    page = env["client"].get(
        "/api/sync/commands?after=0&limit=1", headers=_headers(env, "install-a2"))
    assert page.status_code == 200
    assert page.get_json()["has_more"] is True and page.get_json()["next_cursor"] == 1
    assert page.get_json()["commands"] == [{
        "command_id": command_id, "seq": 1, "author_node": "pc-a1", "entry": _line("check-all")}]
    page2 = env["client"].get(
        "/api/sync/commands?after=1&limit=10", headers=_headers(env, "install-a2"))
    assert page2.get_json()["has_more"] is False and page2.get_json()["next_cursor"] == 2
    assert page2.get_json()["commands"][0]["author_node"] == "pc-a1"

    other_firm = env["client"].get(
        "/api/sync/commands", headers=_headers(env, "install-b1", env["keys"]["b"]))
    assert other_firm.get_json()["commands"] == []


def test_request_and_snapshot_limits_return_413(linked):
    env = linked
    env["app"].config["SYNC_MAX_BODY_BYTES"] = 300
    response, _ = _push_snapshot(env, "install-a1", "pc-a1", b"x" * 500)
    assert response.status_code == 413 and response.get_json()["code"] == "payload_too_large"
    assert response.get_json()["request_id"]

    env["app"].config["SYNC_MAX_BODY_BYTES"] = 4096
    env["app"].config["SYNC_MAX_SNAPSHOT_BYTES"] = 8
    response, _ = _push_snapshot(env, "install-a1", "pc-a1", b"123456789")
    assert response.status_code == 413 and response.get_json()["code"] == "payload_too_large"


def test_rate_limit_and_storage_quota(linked):
    env = linked
    # Один запрос install-a1 уже израсходован на PUT /node в фикстуре linked.
    env["app"].config["SYNC_RATE_REQUESTS"] = 3
    for _ in range(2):
        assert env["client"].get("/api/sync/nodes", headers=_headers(env)).status_code == 200
    limited = env["client"].get("/api/sync/nodes", headers=_headers(env))
    assert limited.status_code == 429 and limited.get_json()["code"] == "rate_limited"
    assert int(limited.headers["Retry-After"]) >= 1

    # Другая установка имеет независимое окно; для неё проверяем квоту фирмы.
    env["app"].config["SYNC_FIRM_QUOTA_BYTES"] = 10
    response, _ = _push_snapshot(env, "install-a2", "pc-a2", b"more-than-ten")
    assert response.status_code == 507 and response.get_json()["code"] == "storage_quota_exceeded"


def test_snapshot_retention_keeps_latest_and_never_deletes_it(linked):
    env = linked
    env["app"].config["SYNC_SNAPSHOTS_KEEP"] = 2
    env["app"].config["SYNC_SNAPSHOT_GRACE_SECONDS"] = 0
    for number in range(3):
        response, _ = _push_snapshot(env, "install-a1", "pc-a1", f"snapshot-{number}".encode())
        assert response.status_code == 201
    rows = env["store"].conn.execute(
        "SELECT server_seq FROM sync_snapshots WHERE node_id='pc-a1' ORDER BY server_seq").fetchall()
    assert [row[0] for row in rows] == [2, 3]
    latest = env["client"].get(
        "/api/sync/snapshot?node_id=pc-a1", headers=_headers(env, "install-a2"))
    assert latest.get_json()["items"][0]["server_seq"] == 3


def test_json_content_type_and_error_shape(linked):
    env = linked
    response = env["client"].post(
        "/api/sync/snapshot", data="not-json", content_type="text/plain",
        headers=_headers(env, idem=uuid.uuid4()))
    assert response.status_code == 415 and response.get_json()["code"] == "unsupported_media_type"
    assert set(response.get_json()) == {"code", "message", "request_id"}


def test_paired_wifi_gateway_registers_alias_and_phone_can_claim_it(linked):
    env = linked
    eid = str(uuid.uuid4()).upper()
    body = {"node_id": "phone-wifi", "base_seq": 0, "via_node": "pc-a2",
            "paired_gateway": True,
            "entries": [{"entry_id": eid, "data": _line("offline-phone")}]}
    packet_id = str(uuid.uuid4()).upper()
    response = env["client"].post("/api/sync/journal", json=body,
                                  headers=_headers(env, "install-a2", idem=packet_id))
    assert response.status_code == 200, response.get_json()
    alias = env["store"].conn.execute("SELECT * FROM sync_gateway_nodes WHERE node_id='phone-wifi'").fetchone()
    assert alias["gateway_install_id"] == "install-a2" and alias["gateway_node_id"] == "pc-a2"
    repeat = env["client"].post("/api/sync/journal", json=body,
                                headers=_headers(env, "install-a2", idem=packet_id))
    assert repeat.status_code == 200 and repeat.get_json() == response.get_json()

    # Alias виден для журнального pull, но пустой heartbeat не выдаёт его за включённый ПК.
    nodes = env["client"].get("/api/sync/nodes", headers=_headers(env)).get_json()["items"]
    phone = next(item for item in nodes if item["node_id"] == "phone-wifi")
    assert phone["heartbeat"] == "" and phone["journal_tail"] == 1
    incoming = env["client"].get("/api/sync/journal?node_id=phone-wifi&after=0",
                                 headers=_headers(env))
    assert incoming.status_code == 200 and incoming.get_json()["entries"][0]["entry_id"] == eid
    request = env["store"].conn.execute(
        "SELECT idem_key FROM sync_requests WHERE install_id='install-a2' AND idem_key=?",
        (packet_id,)).fetchone()
    assert request is not None and request[0] == packet_id

    # Без явного paired_gateway прежний контракт unknown-author не меняется.
    missing, _ = _push_journal(env, "install-a2", "missing-phone", 0,
                               [(uuid.uuid4(), _line("missing"))], via="pc-a2")
    assert missing.status_code == 404
    denied, _ = _push_journal(env, "install-a1", "phone-wifi", 1,
                              [(uuid.uuid4(), _line("other-gateway"))], via="pc-a1")
    assert denied.status_code == 403

    # Первый вход с activation key того же фирма reclaim'ит авторство без смены seq/eid.
    activated = env["client"].post("/api/activate", json={"key": env["keys"]["a"], "install_id": "install-a3"})
    assert activated.status_code == 200
    claimed = _register(env, "install-a3", "phone-wifi")
    assert claimed.status_code == 200, claimed.get_json()
    assert env["store"].conn.execute(
        "SELECT 1 FROM sync_gateway_nodes WHERE node_id='phone-wifi'").fetchone() is None
    again = env["client"].get("/api/sync/journal?node_id=phone-wifi&after=0",
                              headers=_headers(env, "install-a3"))
    assert again.status_code == 200 and again.get_json()["next_cursor"] == 1
    stolen = _register(env, "install-a1", "phone-wifi")
    assert stolen.status_code == 409


def test_invalid_paired_packet_does_not_leave_alias(linked):
    env = linked
    response = env["client"].post("/api/sync/journal", json={
        "node_id": "phone-bad", "base_seq": 1, "via_node": "pc-a2", "paired_gateway": True,
        "entries": [{"entry_id": str(uuid.uuid4()), "data": _line("bad-base")}],
    }, headers=_headers(env, "install-a2", idem=uuid.uuid4()))
    assert response.status_code == 409 and response.get_json()["code"] == "journal_base_mismatch"
    assert env["store"].conn.execute(
        "SELECT 1 FROM sync_gateway_nodes WHERE node_id='phone-bad'").fetchone() is None
