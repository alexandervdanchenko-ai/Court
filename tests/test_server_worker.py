"""Server-worker: подписанное назначение, phone-primary, persistent lease и отсутствие секретов в SQLite."""
import base64
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from admincenter import create_app  # noqa: E402
from admincenter.relay import register_relay  # noqa: E402
from courtmon import license as LIC  # noqa: E402
from courtmon import mobile, relay_client, relay_sync, sync  # noqa: E402
from courtmon import server_worker as SW  # noqa: E402
from courtmon.db import Database  # noqa: E402

FIRM_KEY = b"W" * 32


class FlaskTransport:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, url, **kwargs):
        parsed = urlsplit(url)
        query = urlencode(kwargs.get("params") or {})
        target = parsed.path + (("?" + query) if query else "")
        return self.client.open(target, method=method, json=kwargs.get("json"), headers=kwargs.get("headers"))


def configure(path, install_id, node, activation):
    db = Database(path)
    db.set_setting("install_id", install_id)
    db.set_setting("sync_node", node)
    db.set_setting("sync_name", node)
    db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
    db.set_setting("sync_channel", "relay")
    db.set_setting("license_server", "https://admin.test")
    db.set_setting("license_key", activation)
    sync._set_flag(db.conn, "on", 1)
    db.conn.commit()
    return db


@pytest.fixture()
def env(tmp_path):
    app = create_app(tmp_path / "server.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firm_id = store.create_firm("Фирма", seats=4)
    activation = store.issue_key(firm_id)
    client = app.test_client()
    for install_id in ("install-phone", "install-pc", "install-other", "install-worker"):
        assert client.post("/api/activate", json={"key": activation, "install_id": install_id}).status_code == 200
    phone = configure(tmp_path / "phone.db", "install-phone", "phone-node", activation)
    pc = configure(tmp_path / "pc.db", "install-pc", "pc-node", activation)
    other = configure(tmp_path / "other.db", "install-other", "other-node", activation)
    transport = FlaskTransport(client)
    for db in (phone, pc, other):
        relay_sync.heartbeat(db, transport=transport, retries=0)
    yield {"app": app, "store": store, "firm_id": firm_id, "activation": activation,
           "client": client, "transport": transport, "phone": phone, "pc": pc, "other": other,
           "home": tmp_path / "worker-home"}
    for db in (phone, pc, other):
        db.conn.close()


def make_worker(env, executor=None, clock=None):
    return SW.ServerWorker(
        env["home"], "https://admin.test", "install-worker", "worker-node", env["activation"], FIRM_KEY,
        transport=env["transport"], executor=executor, clock=clock or (lambda: 1_000.0))


def assign(env, worker="install-worker"):
    env["store"].set_primary(env["firm_id"], "install-phone", ["install-pc"], worker=worker)


def role_payload(env, install_id="install-worker"):
    response = env["client"].post("/api/license", json={"key": env["activation"], "install_id": install_id})
    assert response.status_code == 200
    return LIC.verify_blob(response.get_json()["role"])


def heartbeat(env, db, payload, *, device="phone", host=None, ts=None, role_nonce=None):
    host = payload["primary"] if host is None else host
    data = {"node": sync.node_id(db), "name": "Телефон" if device == "phone" else "Резерв",
            "ts": time.time() if ts is None else ts, "bot": False, "bot_since": None,
            "started": time.time(), "version": "test", "install_id": LIC.install_id(db),
            "device": device, "role_nonce": role_nonce or payload["nonce"], "role_primary": payload["primary"],
            "role_backup": payload["backup"], "role_host": host}
    response = relay_client.register_node(db, sync.seal(FIRM_KEY, data), idempotency_key=str(uuid.uuid4()),
                                          transport=env["transport"], retries=0)
    assert response["node_id"] == data["node"]


def command(env, db, kind="check_all", command_id=None, args=None):
    command_id = command_id or uuid.uuid4().hex
    entry = {"t": "remote_commands", "g": command_id, "ts": int(time.time() * 1000), "n": sync.node_id(db),
             "q": 0, "eid": str(uuid.uuid4()), "v": {"kind": kind, "args": json.dumps(args or {}),
             "status": "new", "origin": "phone", "created_at": "2026-12-22 12:00:00", "done_at": None}}
    result = relay_client.push_command(db, command_id, sync.seal(FIRM_KEY, entry),
                                       transport=env["transport"], retries=0)
    return command_id, entry, result


class Executor:
    def __init__(self, failures=0):
        self.calls = []
        self.failures = failures

    def run_check(self, ids, source="server-worker", checkpoint=None):
        self.calls.append((list(ids), source))
        if self.failures:
            self.failures -= 1
            raise SW.TemporaryWorkerError("временный сбой")
        return True


def add_case(db, url="https://sudrf.example/case/1"):
    court = db.conn.execute("SELECT id FROM courts ORDER BY id LIMIT 1").fetchone()[0]
    return db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026",
                         "court_id": court, "url": url, "client": "Иванов", "monitored": 1})


def test_without_signed_worker_assignment_no_command_executes(env):
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command_id, _entry, _result = command(env, env["phone"])
        assert worker.run_once()["reason"] == "worker_not_assigned"
        assert executor.calls == []
        assert worker.db.conn.execute("SELECT status FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == "new"
    finally:
        worker.close()


def test_assigned_worker_executes_live_phone_primary_once_and_persists_no_keys(env):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload)
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command_id, _entry, _result = command(env, env["phone"])
        first = worker.run_once()
        assert first["status"] == "ok" and first["command"]["status"] == "done"
        assert len(executor.calls) == 1
        row = worker.db.conn.execute("SELECT status,gid FROM remote_commands WHERE gid=?", (command_id,)).fetchone()
        assert tuple(row) == ("done", command_id)
        worker.run_once()
        assert len(executor.calls) == 1
        assert worker.db.conn.execute("SELECT COUNT(*) FROM settings WHERE key IN ('license_key','sync_key')").fetchone()[0] == 0
        decoded = [sync.unseal(FIRM_KEY, row[0]) for row in env["store"].conn.execute(
            "SELECT data FROM sync_journals WHERE node_id='worker-node'")]
        assert any(item["t"] == "remote_commands" and item["g"] == command_id
                   and item["v"]["status"] == "done" for item in decoded)
    finally:
        worker.close()


def test_command_from_other_node_is_not_executed(env):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload)
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command_id, _entry, _result = command(env, env["other"])
        assert worker.run_once()["command"] is None
        assert executor.calls == []
        assert worker.db.conn.execute("SELECT status FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == "new"
    finally:
        worker.close()


def test_offline_primary_with_live_backup_stops_worker(env):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload, ts=time.time() - sync.ALIVE - 20)
    heartbeat(env, env["pc"], payload, device="pc", host="install-pc")
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command(env, env["phone"])
        result = worker.run_once()
        assert result["status"] == "waiting" and result["reason"] == "phone_primary_not_live"
        assert executor.calls == []
    finally:
        worker.close()


@pytest.mark.parametrize("field,value", [("device", "pc"), ("role_nonce", "wrong"), ("role_host", "install-pc")])
def test_heartbeat_must_prove_phone_primary_and_current_role(env, field, value):
    assign(env)
    payload = role_payload(env)
    kwargs = {field: value} if field != "role_host" else {"host": value}
    heartbeat(env, env["phone"], payload, **kwargs)
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command(env, env["phone"])
        assert worker.run_once()["reason"] == "phone_primary_not_live"
        assert executor.calls == []
    finally:
        worker.close()


def test_license_lock_never_executes_or_falls_back(env):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload)
    executor = Executor()
    worker = make_worker(env, executor)
    try:
        command(env, env["phone"])
        env["store"].set_status(env["firm_id"], "blocked")
        assert worker.run_once()["status"] == "blocked"
        assert executor.calls == []
        # Блокировка останавливает цикл до применения команды; она остаётся на сервере, а не исполняется.
        assert worker.db.conn.execute("SELECT COUNT(*) FROM remote_commands").fetchone()[0] == 0
    finally:
        worker.close()


def test_temporary_failure_restart_backoff_reuses_gid_without_duplicate_execution(env):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload)
    command_id, original_entry, _result = command(env, env["phone"])
    first_executor = Executor(failures=1)
    clock = [1_000.0]
    worker = make_worker(env, first_executor, clock=lambda: clock[0])
    try:
        result = worker.run_once()
        assert result["command"]["status"] == "retry" and result["command"]["delay"] == 1
        job = worker.db.conn.execute("SELECT attempts,next_attempt FROM server_worker_jobs WHERE command_id=?",
                                    (command_id,)).fetchone()
        assert tuple(job) == (1, 1001.0)
        assert worker.db.conn.execute("SELECT gid,status FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[:] == \
            (command_id, "new")
    finally:
        worker.close()

    second_executor = Executor()
    reopened = make_worker(env, second_executor, clock=lambda: clock[0])
    try:
        assert reopened.run_once()["command"] is None       # backoff пережил перезапуск
        assert second_executor.calls == []
        clock[0] = 1001.0
        assert reopened.run_once()["command"]["status"] == "done"
        assert len(second_executor.calls) == 1
        assert reopened.db.conn.execute("SELECT COUNT(*) FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == 1
        duplicate = relay_client.push_command(env["phone"], command_id, sync.seal(FIRM_KEY, original_entry),
                                              transport=env["transport"], retries=0)
        assert duplicate["duplicate"] is False              # новый eid с тем же gid отклоняется сервером, не исполняется
    except relay_client.RelayError as error:
        assert error.code == "idempotency_conflict"         # доставка не создаёт вторую команду
    finally:
        reopened.close()


def test_scheduled_slot_is_not_duplicated_after_restart(env, monkeypatch):
    assign(env)
    payload = role_payload(env)
    heartbeat(env, env["phone"], payload)
    first_executor = Executor()
    worker = make_worker(env, first_executor)
    case_id = add_case(worker.db)
    worker.db.set_setting("check_times", "07:30, 13:00")
    monkeypatch.setattr("courtmon.archive_rules.scheduled_ids", lambda db, first: [case_id])
    moment = datetime(2026, 12, 22, 14, 0)
    try:
        assert worker.run_once(now=moment)["scheduled"] == "13:00"
        assert len(first_executor.calls) == 1
        assert worker.db.get_setting("done_check_07:30") == "2026-12-22"
        assert worker.db.get_setting("done_check_13:00") == "2026-12-22"
    finally:
        worker.close()

    second_executor = Executor()
    reopened = make_worker(env, second_executor)
    try:
        assert reopened.run_once(now=moment)["scheduled"] is None
        assert second_executor.calls == []
    finally:
        reopened.close()


def test_strict_configuration_and_key_decoding(tmp_path):
    assert SW.decode_firm_key(FIRM_KEY) == FIRM_KEY
    assert SW.decode_firm_key(base64.urlsafe_b64encode(FIRM_KEY).rstrip(b"=")) == FIRM_KEY
    for raw in (b"", b"short", b"not/base64!"):
        with pytest.raises(SW.WorkerError):
            SW.decode_firm_key(raw)
    with pytest.raises(SW.WorkerError):
        SW.validate_server("http://admin.test")
    with pytest.raises(SW.WorkerError):
        SW.validate_server("https://user:pass@admin.test")
