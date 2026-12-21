"""Полный relay-журнал: Flask test_client, перезапуски и fault injection без сети."""
import base64
import json
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from admincenter import create_app  # noqa: E402
from admincenter.relay import register_relay  # noqa: E402
from courtmon import mobile, relay_client, relay_sync, role as ROLE, sync  # noqa: E402
from courtmon import license as LIC  # noqa: E402
from courtmon.db import Database  # noqa: E402

FIRM_KEY = b"R" * 32


class _Response:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data
        self.headers = {}

    def json(self):
        return self._data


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


def _configure(path, install_id, node, name, activation):
    db = Database(path)
    db.set_setting("install_id", install_id)
    db.set_setting("sync_node", node)
    db.set_setting("sync_name", name)
    db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
    db.set_setting("sync_channel", "relay")
    db.set_setting("license_server", "https://admin.test")
    db.set_setting("license_key", activation)
    sync._set_flag(db.conn, "on", 1)
    db.conn.commit()
    return db


@pytest.fixture()
def env(tmp_path):
    app = create_app(tmp_path / "relay-sync-server.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firm_id = store.create_firm("Фирма", seats=3)
    activation = store.issue_key(firm_id)
    client = app.test_client()
    specs = (("a", "install-a", "pc-a", "Альфа"),
             ("b", "install-b", "pc-b", "Бета"),
             ("phone", "install-phone", "phone", "Телефон"))
    dbs = {}
    for key, install_id, node, _name in specs:
        assert client.post("/api/activate", json={"key": activation, "install_id": install_id}).status_code == 200
    for key, install_id, node, name in specs:
        dbs[key] = _configure(tmp_path / f"{key}.db", install_id, node, name, activation)
    transport = _FlaskTransport(client)
    for db in dbs.values():
        relay_sync.heartbeat(db, transport=transport, retries=0)
    yield {"app": app, "store": store, "client": client, "transport": transport,
           "activation": activation, "tmp": tmp_path, **dbs}
    for db in dbs.values():
        db.conn.close()


def _case(db, url="https://court.example/case/1", notes=""):
    court = db.conn.execute("SELECT id FROM courts ORDER BY id LIMIT 1").fetchone()[0]
    return db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026",
                         "court_id": court, "url": url, "client": "Иванов", "notes": notes,
                         "monitored": 1})


def _entry(node, q, table="settings", gid=None, values=None, ts=None, eid=None):
    return {"t": table, "g": gid or uuid.uuid4().hex, "ts": int(time.time() * 1000) if ts is None else ts,
            "n": node, "v": values if values is not None else {"key": "check_times", "value": "08:00"},
            "eid": str(eid or uuid.uuid4()), "q": q}


def _push_v2(db, transport, entries, base=0):
    sealed = [sync.seal(FIRM_KEY, entry) for entry in entries]
    return relay_client.push_journal(
        db, [(entry["eid"], data) for entry, data in zip(entries, sealed)], base,
        packet_id=str(uuid.uuid4()), transport=transport, retries=0)


def _command(db, transport, command_id=None, **changes):
    command_id = command_id or uuid.uuid4().hex
    entry = _entry("phone", 1, "remote_commands", command_id,
                   {"kind": "check_all", "args": "{}", "status": "new", "result": "",
                    "origin": "phone", "created_at": "2026-12-21 12:00:00", "done_at": None})
    entry.update(changes)
    data = sync.seal(FIRM_KEY, entry)
    result = relay_client.push_command(db, command_id, data, transport=transport, retries=0)
    return command_id, entry, result


def _cursor(db, channel, node):
    row = db.conn.execute("SELECT cursor,last_q FROM relay_cursors WHERE channel=? AND node_id=?",
                          (channel, node)).fetchone()
    return tuple(row) if row else (0, 0)


def test_two_pcs_and_phone_initial_incremental_and_command_status(env):
    a, b, phone, transport = env["a"], env["b"], env["phone"], env["transport"]
    case_id = _case(a)
    first = relay_sync.run_once(a, transport=transport, retries=0)
    assert first["exported"] > 0
    second = relay_sync.run_once(b, transport=transport, retries=0)
    assert second["applied"] > 0
    row = b.conn.execute("SELECT * FROM cases WHERE url=?", ("https://court.example/case/1",)).fetchone()
    assert row is not None and row["client"] == "Иванов"

    a.update_case_fields(case_id, notes="Изменено на втором этапе")
    relay_sync.run_once(a, transport=transport, retries=0)
    relay_sync.run_once(b, transport=transport, retries=0)
    assert b.conn.execute("SELECT notes FROM cases WHERE url=?", (row["url"],)).fetchone()[0] == \
        "Изменено на втором этапе"

    command_id, _entry_data, pushed = _command(phone, transport)
    assert pushed["duplicate"] is False
    relay_sync.run_once(a, transport=transport, retries=0)
    relay_sync.run_once(b, transport=transport, retries=0)
    for db in (a, b):
        commands = db.conn.execute("SELECT * FROM remote_commands WHERE gid=?", (command_id,)).fetchall()
        assert len(commands) == 1 and commands[0]["status"] == "new"
    before = a.conn.execute("SELECT COUNT(*) FROM remote_commands").fetchone()[0]
    relay_sync.run_once(a, transport=transport, retries=0)       # повторная доставка без новой строки
    assert a.conn.execute("SELECT COUNT(*) FROM remote_commands").fetchone()[0] == before

    local = a.conn.execute("SELECT id FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0]
    mobile.set_status(a, local, "done", "готово")
    relay_sync.run_once(a, transport=transport, retries=0)
    relay_sync.run_once(b, transport=transport, retries=0)
    assert b.conn.execute("SELECT status,result FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[:] == \
        ("done", "готово")
    assert env["store"].conn.execute("SELECT COUNT(*) FROM sync_commands").fetchone()[0] == 1


def test_new_commands_are_not_sent_in_ordinary_journal_but_status_is(env):
    a, transport = env["a"], env["transport"]
    cur = a.conn.execute("INSERT INTO remote_commands(kind,args,status,result,origin,created_at) "
                         "VALUES ('check_all','{}','new','','phone','2026-12-21 12:00:00')")
    a.conn.commit()
    command_id = cur.lastrowid
    relay_sync.run_once(a, transport=transport, retries=0)
    rows = env["store"].conn.execute("SELECT data FROM sync_journals WHERE node_id='pc-a'").fetchall()
    decoded = [sync.unseal(FIRM_KEY, row[0]) for row in rows]
    assert not any(e["t"] == "remote_commands" and e.get("v", {}).get("status") == "new" for e in decoded)
    assert env["store"].conn.execute("SELECT COUNT(*) FROM sync_commands").fetchone()[0] == 0

    mobile.set_status(a, command_id, "done", "ok")
    relay_sync.run_once(a, transport=transport, retries=0)
    rows = env["store"].conn.execute("SELECT data FROM sync_journals WHERE node_id='pc-a'").fetchall()
    decoded = [sync.unseal(FIRM_KEY, row[0]) for row in rows]
    assert any(e["t"] == "remote_commands" and e.get("v", {}).get("status") == "done" for e in decoded)


def test_lost_response_restart_reuses_packet_bytes_base_and_id(env, monkeypatch):
    a, transport = env["a"], env["transport"]
    _case(a)
    original = transport.__call__
    lost = [True]

    def lose_response(method, url, **kwargs):
        response = original(method, url, **kwargs)
        if lost[0] and method == "POST" and url.endswith("/api/sync/journal"):
            lost[0] = False
            return _Response(503, {"code": "temporarily_unavailable", "message": "lost response"})
        return response

    clock = [1000.0]
    monkeypatch.setattr(relay_sync, "time", SimpleNamespace(time=lambda: clock[0], strftime=time.strftime))
    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(a, transport=lose_response, retries=0)
    assert caught.value.code == "temporarily_unavailable"
    row = a.conn.execute("SELECT * FROM relay_journal_packets").fetchone()
    original_packet = (row["packet_id"], row["base_seq"], row["entries_json"], row["sha256"])
    server_count = env["store"].conn.execute("SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0]
    assert server_count == len(json.loads(row["entries_json"]))
    path = a.path
    a.conn.close()

    reopened = Database(path)
    try:
        clock[0] = 1002.0
        relay_sync.run_once(reopened, transport=transport, retries=0)
        assert reopened.conn.execute("SELECT COUNT(*) FROM relay_journal_packets").fetchone()[0] == 0
        assert env["store"].conn.execute("SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0] == \
            server_count
        posts = [c for c in transport.calls if c[0] == "POST" and c[1].endswith("/api/sync/journal")]
        replay = posts[-1][2]
        assert replay["headers"]["Idempotency-Key"] == original_packet[0]
        assert replay["json"]["base_seq"] == original_packet[1]
        assert replay["json"]["entries"] == [
            {"entry_id": item["entry_id"], "data": item["data"]} for item in json.loads(original_packet[2])]
    finally:
        reopened.conn.close()


def test_base_mismatch_with_unknown_server_entry_blocks_without_skipping(env):
    a, transport = env["a"], env["transport"]
    relay_sync.install(a.conn)
    _case(a)
    relay_sync._enqueue(a, FIRM_KEY)
    row = a.conn.execute("SELECT * FROM relay_journal_packets").fetchone()
    saved = (row["packet_id"], row["base_seq"], row["entries_json"])
    foreign = _entry("pc-a", 100, values={"key": "summary_time", "value": "09:00"})
    _push_v2(a, transport, [foreign], base=0)

    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(a, transport=transport, retries=0)
    assert caught.value.code == "journal_base_mismatch"
    current = a.conn.execute("SELECT * FROM relay_journal_packets").fetchone()
    assert (current["packet_id"], current["base_seq"], current["entries_json"]) == saved
    assert current["next_attempt"] is None
    assert a.conn.execute("SELECT confirmed_seq FROM relay_authors WHERE node='pc-a'").fetchone()[0] == 0


def test_base_mismatch_reconciles_exact_previously_accepted_eids(env, monkeypatch):
    a, transport = env["a"], env["transport"]
    relay_sync.install(a.conn)
    _case(a)
    relay_sync._enqueue(a, FIRM_KEY)
    row = a.conn.execute("SELECT * FROM relay_journal_packets").fetchone()
    items = json.loads(row["entries_json"])
    relay_client.push_journal(
        a, [(x["entry_id"], x["data"]) for x in items], row["base_seq"],
        packet_id=str(uuid.uuid4()), transport=transport, retries=0)
    calls = []

    def mismatch(*args, **kwargs):
        calls.append(kwargs["packet_id"])
        raise relay_sync.RelayError("stale base", status=409, code="journal_base_mismatch")

    monkeypatch.setattr(relay_client, "push_journal", mismatch)
    relay_sync.run_once(a, transport=transport, retries=0)
    assert len(calls) == 2
    assert a.conn.execute("SELECT COUNT(*) FROM relay_journal_packets").fetchone()[0] == 0
    expected = len(items)
    assert a.conn.execute("SELECT confirmed_seq FROM relay_authors WHERE node='pc-a'").fetchone()[0] == expected


@pytest.mark.parametrize("kind", ["ciphertext", "author", "gap"])
def test_bad_journal_entry_does_not_advance_cursor_or_dedup(env, kind):
    a, b, transport = env["a"], env["b"], env["transport"]
    entry = _entry("pc-a", 2 if kind == "gap" else 1)
    if kind == "author":
        entry["n"] = "pc-b"
    data = sync.seal(FIRM_KEY, entry)
    if kind == "ciphertext":
        raw = bytearray(base64.b64decode(data))
        raw[-1] ^= 1
        data = base64.b64encode(raw).decode("ascii")
    relay_client.push_journal(a, [(entry["eid"], data)], 0, packet_id=str(uuid.uuid4()),
                              transport=transport, retries=0)
    with pytest.raises(relay_sync.RelayError):
        relay_sync.run_once(b, transport=transport, retries=0)
    assert _cursor(b, relay_sync.CHANNEL, "pc-a") == (0, 0)
    assert b.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup WHERE node='pc-a'").fetchone()[0] == 0
    assert b.get_setting("check_times", "") != "08:00"


def test_duplicate_q_rolls_back_whole_page_and_duplicate_seq_response_is_rejected(env):
    a, b, transport = env["a"], env["b"], env["transport"]
    entries = [_entry("pc-a", 1, gid="g-one", values={"key": "check_times", "value": "08:00"}),
               _entry("pc-a", 1, gid="g-two", values={"key": "summary_time", "value": "09:00"})]
    _push_v2(a, transport, entries)
    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(b, transport=transport, retries=0)
    assert caught.value.code == "journal_q_replay"
    assert _cursor(b, relay_sync.CHANNEL, "pc-a") == (0, 0)
    assert b.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup WHERE node='pc-a'").fetchone()[0] == 0
    assert b.get_setting("check_times", "") != "08:00"

    # Транспорт подменяет форму страницы, хотя сервер корректен.
    original = transport.__call__
    injected = [True]

    def duplicate_seq(method, url, **kwargs):
        response = original(method, url, **kwargs)
        if injected[0] and method == "GET" and url.endswith("/api/sync/journal") and \
                (kwargs.get("params") or {}).get("node_id") == "pc-a":
            injected[0] = False
            data = response.get_json()
            data["entries"] = [data["entries"][0], data["entries"][0]]
            return _Response(200, data)
        return response

    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(b, transport=duplicate_seq, retries=0)
    assert caught.value.code == "invalid_response"
    assert _cursor(b, relay_sync.CHANNEL, "pc-a") == (0, 0)


def test_same_eid_with_different_author_is_rejected(env):
    a, b, phone, transport = env["a"], env["b"], env["phone"], env["transport"]
    eid = uuid.uuid4()
    _push_v2(a, transport, [_entry("pc-a", 1, eid=eid)])
    _push_v2(phone, transport, [_entry("phone", 1, eid=eid,
                                      values={"key": "summary_time", "value": "10:00"})])
    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(b, transport=transport, retries=0)
    assert caught.value.code == "eid_conflict"
    assert _cursor(b, relay_sync.CHANNEL, "phone") == (0, 0)
    assert b.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup WHERE eid=?", (str(eid),)).fetchone()[0] == 1


def test_journal_transaction_rollback_restores_entries_dedup_and_cursor(env, monkeypatch):
    a, b, transport = env["a"], env["b"], env["transport"]
    entries = [_entry("pc-a", 1, gid="g-one", values={"key": "check_times", "value": "08:00"}),
               _entry("pc-a", 2, gid="g-two", values={"key": "summary_time", "value": "09:00"})]
    _push_v2(a, transport, entries)
    original = sync.apply_entry
    seen = []

    def fail_second(conn, entry):
        result = original(conn, entry)
        if entry.get("n") == "pc-a":
            seen.append(entry["eid"])
            if len(seen) == 2:
                raise RuntimeError("injected apply failure")
        return result

    monkeypatch.setattr(sync, "apply_entry", fail_second)
    with pytest.raises(RuntimeError, match="injected"):
        relay_sync.run_once(b, transport=transport, retries=0)
    assert b.get_setting("check_times", "") != "08:00"
    assert b.get_setting("summary_time", "") != "09:00"
    assert _cursor(b, relay_sync.CHANNEL, "pc-a") == (0, 0)
    assert b.conn.execute("SELECT COUNT(*) FROM relay_entry_dedup WHERE node='pc-a'").fetchone()[0] == 0


def test_commands_dedup_and_wrong_binding_block_cursor(env):
    a, b, phone, transport = env["a"], env["b"], env["phone"], env["transport"]
    command_id, _entry_data, _result = _command(phone, transport)
    relay_sync.run_once(a, transport=transport, retries=0)
    relay_sync.run_once(a, transport=transport, retries=0)
    assert a.conn.execute("SELECT COUNT(*) FROM remote_commands WHERE gid=?", (command_id,)).fetchone()[0] == 1
    assert _cursor(a, relay_sync.COMMANDS_CHANNEL, "") == (1, 0)

    bad_id = uuid.uuid4().hex
    entry = _entry("phone", 2, "remote_commands", bad_id,
                   {"kind": "check_all", "args": "{}", "status": "new"})
    entry["g"] = uuid.uuid4().hex
    relay_client.push_command(phone, bad_id, sync.seal(FIRM_KEY, entry), transport=transport, retries=0)
    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(b, transport=transport, retries=0)
    assert caught.value.code == "invalid_command"
    # Первая корректная команда и плохая запись в одной новой странице откатываются целиком.
    assert _cursor(b, relay_sync.COMMANDS_CHANNEL, "") == (0, 0)
    assert b.conn.execute("SELECT COUNT(*) FROM remote_commands").fetchone()[0] == 0


@pytest.mark.parametrize("channel", ["relay", "auto"])
def test_existing_legacy_dump_has_independent_one_time_relay_initial(env, channel):
    a, b, transport = env["a"], env["b"], env["transport"]
    rootp = env["tmp"] / f"legacy-before-{channel}" / sync.DIR_NAME
    url = f"https://court.example/existing-{channel}"
    a.set_setting("sync_channel", "")             # существующая установка сначала работает через legacy
    _case(a, url)
    assert sync.export(a, FIRM_KEY, rootp) > 0
    assert sync._flag(a.conn, "dumped") == "1"
    assert sync._flag(a.conn, relay_sync.DUMP_FLAG) is None
    assert a.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 0
    journal = rootp / "journal" / "pc-a.jsonl"
    legacy_lines = journal.read_text(encoding="ascii").splitlines()
    assert legacy_lines and all(
        "eid" not in sync.unseal(FIRM_KEY, line) and "q" not in sync.unseal(FIRM_KEY, line)
        for line in legacy_lines)

    a.set_setting("sync_channel", channel)
    first = relay_sync.run_once(a, transport=transport, retries=0)
    assert first["exported"] > 0
    assert sync._flag(a.conn, "dumped") == "1"
    assert sync._flag(a.conn, relay_sync.DUMP_FLAG) == "1"
    assert a.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 0
    server_count = env["store"].conn.execute(
        "SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0]
    assert server_count > 0

    relay_sync.run_once(b, transport=transport, retries=0)
    assert b.conn.execute("SELECT 1 FROM cases WHERE url=?", (url,)).fetchone() is not None
    second = relay_sync.run_once(a, transport=transport, retries=0)
    assert second["exported"] == 0
    assert env["store"].conn.execute(
        "SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0] == server_count
    assert journal.read_text(encoding="ascii").splitlines() == legacy_lines
    assert all("eid" not in sync.unseal(FIRM_KEY, line) and "q" not in sync.unseal(FIRM_KEY, line)
               for line in journal.read_text(encoding="ascii").splitlines())


def test_existing_legacy_dump_relay_dual_write_appends_v2_only_once(env):
    a, b, transport = env["a"], env["b"], env["transport"]
    rootp = env["tmp"] / "legacy-before-dual" / sync.DIR_NAME
    url = "https://court.example/existing-dual"
    a.set_setting("sync_channel", "")
    _case(a, url)
    assert sync.export(a, FIRM_KEY, rootp) > 0
    assert a.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 0
    journal = rootp / "journal" / "pc-a.jsonl"
    legacy_lines = journal.read_text(encoding="ascii").splitlines()

    a.set_setting("sync_channel", "relay")
    a.set_setting("sync_dual_write", "1")
    relay_sync.run_once(a, rootp=rootp, transport=transport, retries=0)
    sent = [item["data"] for method, call_url, kwargs in transport.calls
            if method == "POST" and call_url.endswith("/api/sync/journal")
            for item in kwargs["json"]["entries"]]
    lines = journal.read_text(encoding="ascii").splitlines()
    assert lines[:len(legacy_lines)] == legacy_lines
    assert lines[len(legacy_lines):] == sent and sent
    assert all("eid" not in sync.unseal(FIRM_KEY, line) and "q" not in sync.unseal(FIRM_KEY, line)
               for line in legacy_lines)
    assert all(sync.unseal(FIRM_KEY, line)["eid"] and sync.unseal(FIRM_KEY, line)["q"] >= 1
               for line in sent)
    server_count = env["store"].conn.execute(
        "SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0]

    second = relay_sync.run_once(a, rootp=rootp, transport=transport, retries=0)
    assert second["exported"] == 0
    assert journal.read_text(encoding="ascii").splitlines() == lines
    assert env["store"].conn.execute(
        "SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0] == server_count
    assert a.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] == 0
    relay_sync.run_once(b, transport=transport, retries=0)
    assert b.conn.execute("SELECT 1 FROM cases WHERE url=?", (url,)).fetchone() is not None


def test_dual_write_uses_exact_sealed_bytes_only_once(env):
    a, transport = env["a"], env["transport"]
    a.set_setting("sync_dual_write", "1")
    rootp = env["tmp"] / "dual" / sync.DIR_NAME
    _case(a)
    relay_sync.run_once(a, rootp=rootp, transport=transport, retries=0)
    journal = rootp / "journal" / "pc-a.jsonl"
    lines = journal.read_text(encoding="ascii").splitlines()
    sent = [item["data"] for method, url, kwargs in transport.calls
            if method == "POST" and url.endswith("/api/sync/journal") for item in kwargs["json"]["entries"]]
    assert lines == sent and lines
    assert all(sync.unseal(FIRM_KEY, line)["eid"] for line in lines)
    relay_sync.run_once(a, rootp=rootp, transport=transport, retries=0)
    assert journal.read_text(encoding="ascii").splitlines() == lines


@pytest.mark.parametrize("partial", [False, True], ids=["whole-lines", "partial-line"])
def test_dual_write_recovers_file_fsync_before_db_mark_without_duplicates(env, partial):
    a = env["a"]
    relay_sync.install(a.conn)
    _case(a, "https://court.example/dual-retry")
    relay_sync._enqueue(a, FIRM_KEY)
    row = a.conn.execute("SELECT * FROM relay_journal_packets ORDER BY id LIMIT 1").fetchone()
    items = relay_sync._packet_items(row)
    rootp = env["tmp"] / "dual-retry" / sync.DIR_NAME
    path = sync._journal(rootp, "pc-a")
    # Моделируем сбой после части/всего файлового пакета, но до UPDATE dual_written.
    if partial:
        content = items[0]["data"] + "\n" + items[1]["data"][:20]
    else:
        content = "".join(item["data"] + "\n" for item in items[:2])
    path.write_bytes(content.encode("ascii"))
    relay_sync._write_dual(a, row, items, rootp)
    assert path.read_text(encoding="ascii").splitlines() == [item["data"] for item in items]


def test_heartbeat_bot_decision_leave_and_retry_key(env, monkeypatch):
    a, b, transport = env["a"], env["b"], env["transport"]
    started = time.time() - sync.GRACE - 10
    beats = relay_sync.heartbeat(a, bot_able=True, started=started, version="1.2.3",
                                 transport=transport, retries=0)
    assert [n["name"] for n in beats] == sorted(n["name"] for n in beats)
    mine = next(n for n in beats if n["node"] == "pc-a")
    assert mine["alive"] and mine["bot"] and mine["version"] == "1.2.3"
    assert sync.bot_decision("pc-a", beats)[1] is True

    original = transport.__call__
    once = [True]
    keys = []

    def flaky(method, url, **kwargs):
        if method == "PUT" and url.endswith("/api/sync/node"):
            keys.append(kwargs["headers"]["Idempotency-Key"])
            if once[0]:
                once[0] = False
                return _Response(503, {"code": "temporarily_unavailable", "message": "retry"})
        return original(method, url, **kwargs)

    monkeypatch.setattr(relay_client.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(relay_client.random, "uniform", lambda _a, _b: 0.0)
    relay_sync.heartbeat(a, transport=flaky, retries=1)
    assert len(keys) == 2 and keys[0] == keys[1]

    relay_sync.leave(a, transport=transport, retries=0)
    left = next(n for n in relay_sync.nodes(b, transport=transport, retries=0) if n["node"] == "pc-a")
    assert left["ts"] == 0 and left["bot"] is False and left["alive"] is False


def test_auto_claim_waits_without_role_and_dual_file_can_claim(env):
    a = env["a"]
    assert relay_sync.claim(a, "check_once", now=1000) == "wait"
    a.set_setting("sync_dual_write", "1")
    rootp = env["tmp"] / "claims" / sync.DIR_NAME
    assert relay_sync.claim(a, "check_file", rootp, 1000) == "wait"
    assert relay_sync.claim(a, "check_file", rootp, 1000 + sync.SETTLE + 1) == "won"


def test_signed_role_fields_reach_relay_heartbeat_and_bot_decision(env):
    from datetime import datetime, timedelta, timezone
    from cryptography.hazmat.primitives import serialization

    private = serialization.load_pem_private_key(
        (ROOT / "server" / "keys" / "dev_ed25519_private.pem").read_bytes(), password=None)

    def sign(payload):
        signature = private.sign(LIC.canonical(payload))
        return json.dumps({"payload": payload, "sig": base64.b64encode(signature).decode("ascii")},
                          ensure_ascii=False)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stamp = lambda value: value.strftime("%Y-%m-%d %H:%M:%S")
    for db, install_id in ((env["a"], "install-a"), (env["b"], "install-b")):
        db.set_setting(LIC.SETTING_ENABLED, "1")
        license_blob = sign({"format": "courtmon-license/1", "firm": "Фирма", "firm_id": 7,
                             "install_id": install_id, "tariff": {"blocks": [], "seats": 3},
                             "paid_until": stamp(now + timedelta(days=30)), "status": "active",
                             "issued_at": stamp(now), "nonce": "relay-license"})
        assert LIC.apply_license(db, license_blob)[0]
        role_blob = sign({"format": "courtmon-role/1", "firm_id": 7, "primary": "install-a",
                          "backup": ["install-b"], "issued_at": stamp(now),
                          "expires": stamp(now + timedelta(days=7)), "nonce": "relay-role"})
        assert ROLE.apply(db, role_blob)[0]
    relay_sync.heartbeat(env["a"], transport=env["transport"], retries=0)
    beats = relay_sync.heartbeat(env["b"], transport=env["transport"], retries=0)
    primary = next(n for n in beats if n["node"] == "pc-a")
    assert primary["role_nonce"] == "relay-role" and primary["role_primary"] == "install-a"
    assert sync.bot_decision("pc-b", beats)[0] == "pc-a"
    assert relay_sync.claim(env["a"], "assigned") == "won"
    assert relay_sync.claim(env["b"], "assigned") in ("lost", "wait")


def test_unconfirmed_packet_blocks_new_export_and_parallel_lease(env):
    a = env["a"]
    relay_sync.install(a.conn)
    _case(a, "https://court.example/queued-one")
    assert relay_sync._enqueue(a, FIRM_KEY) > 0
    before = [(row["packet_id"], row["base_seq"], row["entries_json"])
              for row in a.conn.execute("SELECT * FROM relay_journal_packets ORDER BY id")]
    items = [item for row in a.conn.execute("SELECT entries_json FROM relay_journal_packets ORDER BY id")
             for item in json.loads(row[0])]
    assert [item["q"] for item in items] == list(range(1, len(items) + 1))

    _case(a, "https://court.example/queued-two")
    assert relay_sync._enqueue(a, FIRM_KEY) == 0
    after = [(row["packet_id"], row["base_seq"], row["entries_json"])
             for row in a.conn.execute("SELECT * FROM relay_journal_packets ORDER BY id")]
    assert after == before
    assert a.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0] > 0
    claimed = relay_sync._claim_packet(a.conn, 1000.0)
    assert claimed is not None
    assert relay_sync._claim_packet(a.conn, 1001.0) is None


def test_first_run_registers_node_before_service_heartbeat_order(env):
    a, transport = env["a"], env["transport"]
    env["store"].conn.execute("DELETE FROM sync_nodes WHERE node_id='pc-a'")
    env["store"].conn.commit()
    a.set_setting("relay_node_registered", "")
    _case(a, "https://court.example/first-run")
    result = relay_sync.run_once(a, transport=transport, retries=0)
    assert result["exported"] > 0
    assert a.get_setting("relay_node_registered") == "pc-a"
    assert env["store"].conn.execute("SELECT 1 FROM sync_nodes WHERE node_id='pc-a'").fetchone() is not None


def test_auto_temporary_failure_keeps_queue_and_never_creates_file_fallback(env):
    a = env["a"]
    a.set_setting("sync_channel", "auto")
    rootp = env["tmp"] / "auto-fallback" / sync.DIR_NAME
    _case(a, "https://court.example/auto-failure")

    def unavailable(_method, _url, **_kwargs):
        return _Response(503, {"code": "temporarily_unavailable", "message": "offline"})

    with pytest.raises(relay_sync.RelayError) as caught:
        relay_sync.run_once(a, rootp=rootp, transport=unavailable, retries=0)
    assert caught.value.code == "temporarily_unavailable"
    assert not rootp.exists()
    row = a.conn.execute("SELECT * FROM relay_journal_packets").fetchone()
    assert row is not None and row["next_attempt"] is not None and row["attempts"] == 1
    assert env["store"].conn.execute("SELECT COUNT(*) FROM sync_journals WHERE node_id='pc-a'").fetchone()[0] == 0


def test_unresolved_entry_is_pending_then_retries_after_parent_arrives(env):
    a, b, transport = env["a"], env["b"], env["transport"]
    court_gid = uuid.uuid4().hex
    case = _entry("pc-a", 1, "cases", "relay-case-gid",
                  {"category": "Гражданское дело (ГПК РФ)", "court_id": court_gid,
                   "number": "А40-1/2026", "url": "https://court.example/pending"})
    _push_v2(a, transport, [case])
    result = relay_sync.run_once(b, transport=transport, retries=0)
    assert result["pending"] == 1
    assert _cursor(b, relay_sync.CHANNEL, "pc-a") == (1, 1)
    assert b.conn.execute("SELECT 1 FROM cases WHERE gid='relay-case-gid'").fetchone() is None

    court = _entry("pc-a", 2, "courts", court_gid, {"name": "Тестовый суд relay"})
    _push_v2(a, transport, [court], base=1)
    result = relay_sync.run_once(b, transport=transport, retries=0)
    assert result["pending"] == 0
    joined = b.conn.execute("SELECT c.url,t.name FROM cases c JOIN courts t ON t.id=c.court_id "
                            "WHERE c.gid='relay-case-gid'").fetchone()
    assert tuple(joined) == ("https://court.example/pending", "Тестовый суд relay")


def test_legacy_has_no_relay_schema_network_or_v2_fields(tmp_path):
    db = Database(tmp_path / "legacy.db")
    try:
        db.set_setting("sync_key", base64.b64encode(FIRM_KEY).decode("ascii"))
        sync._set_flag(db.conn, "on", 1)
        db.conn.commit()
        _case(db)

        def forbidden(*_args, **_kwargs):
            raise AssertionError("legacy must not call relay")

        result = relay_sync.run_once(db, transport=forbidden)
        assert result["exported"] == result["applied"] == 0
        assert relay_sync.nodes(db, transport=forbidden) == []
        assert relay_sync.heartbeat(db, transport=forbidden) == []
        assert relay_sync.leave(db, transport=forbidden) is None
        assert db.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_journal_packets'"
                               ).fetchone() is None
        rootp = tmp_path / "legacy-files" / sync.DIR_NAME
        assert sync.export(db, FIRM_KEY, rootp) > 0
        node = sync.node_id(db)
        lines = (rootp / "journal" / f"{node}.jsonl").read_text(encoding="ascii").splitlines()
        assert lines and all("eid" not in sync.unseal(FIRM_KEY, line) and "q" not in sync.unseal(FIRM_KEY, line)
                             for line in lines)
    finally:
        db.conn.close()
