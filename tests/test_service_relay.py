"""Service: изолированные проверки relay-цикла без сети и файлового sync_dir."""
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from courtmon import mobile, relay_channel, relay_client, resources, sync
from courtmon.db import Database
from courtmon.paths import db_path
from courtmon.service import Service


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication([])
    value = Service(Database(db_path()))
    value.timer.stop()
    results = []
    value.synced.connect(results.append)

    def immediate(key, fn, name=None, kind=None, on_hung=None, timeout=None):
        fn()
        return True

    monkeypatch.setattr(value, "_submit", immediate)
    monkeypatch.setattr(resources, "need", lambda *a, **k: True)
    monkeypatch.setattr(resources, "remark_if_unchanged", lambda *a: None)
    yield value, results
    value.timer.stop()
    value.web_stop()
    assert value.shutdown_tasks(10), value.task_status()
    value.deleteLater()


@pytest.fixture
def relay_fake(monkeypatch):
    """Подменяем только ядро relay_sync; выбор канала остаётся настоящим."""
    fake = SimpleNamespace(
        calls=[],
        heartbeat_nodes=[{"node": "heartbeat-host"}],
        poll_nodes=[{"node": "poll-host"}],
    )
    module = ModuleType("courtmon.relay_sync")

    def run_once(db, rootp=None, transport=None, retries=None):
        fake.calls.append(("run_once", {"rootp": rootp, "transport": transport, "retries": retries}))
        return {"exported": 1, "applied": 0, "tables": {}, "pending": 0, "pending_old": 0}

    def heartbeat(db, rootp=None, bot_able=False, bot_since=None, started=None, version="",
                  transport=None, retries=None):
        fake.calls.append(("heartbeat", {
            "rootp": rootp, "bot_able": bot_able, "bot_since": bot_since,
            "started": started, "version": version, "transport": transport, "retries": retries,
        }))
        return fake.heartbeat_nodes

    def nodes(db, transport=None, retries=None):
        fake.calls.append(("nodes", {"transport": transport, "retries": retries}))
        return fake.poll_nodes

    def leave(db, rootp=None, transport=None, retries=None):
        fake.calls.append(("leave", {"rootp": rootp, "transport": transport, "retries": retries}))

    def claim(db, slot, rootp=None, now=None):
        fake.calls.append(("claim", {"slot": slot, "rootp": rootp, "now": now}))
        return "won"

    module.run_once = run_once
    module.heartbeat = heartbeat
    module.nodes = nodes
    module.leave = leave
    module.claim = claim
    fake.module = module
    monkeypatch.setitem(sys.modules, "courtmon.relay_sync", module)
    import courtmon
    monkeypatch.setattr(courtmon, "relay_sync", module, raising=False)
    return fake


def _forbid_legacy(monkeypatch):
    for name in ("run_once", "root", "heartbeat", "nodes", "cleanup_slots", "leave", "claim"):
        def forbidden(*a, _name=name, **k):
            raise AssertionError(f"legacy sync.{_name} не должен вызываться")
        monkeypatch.setattr(sync, name, forbidden)


def _mobile_spy(monkeypatch):
    calls = []

    def publish(db, rootp=None, **kwargs):
        calls.append({"rootp": rootp, "kwargs": kwargs})
        return True

    monkeypatch.setattr(mobile, "publish", publish)
    return calls


def _legacy_cycle(monkeypatch, root):
    calls = []

    def run_once(db, pull_gist=False):
        calls.append(("run_once", {"pull_gist": pull_gist}))
        return {"exported": 0, "applied": 0}

    def get_root(db):
        calls.append(("root", {}))
        return root

    def heartbeat(db, rootp, **kwargs):
        calls.append(("heartbeat", {"rootp": rootp, **kwargs}))

    def nodes(rootp):
        calls.append(("nodes", {"rootp": rootp}))
        return [{"node": "legacy-host"}]

    def cleanup(rootp):
        calls.append(("cleanup_slots", {"rootp": rootp}))

    monkeypatch.setattr(sync, "run_once", run_once)
    monkeypatch.setattr(sync, "root", get_root)
    monkeypatch.setattr(sync, "heartbeat", heartbeat)
    monkeypatch.setattr(sync, "nodes", nodes)
    monkeypatch.setattr(sync, "cleanup_slots", cleanup)
    return calls


def test_relay_only_without_sync_dir_uses_heartbeat_then_nodes(svc, relay_fake, monkeypatch):
    service, results = svc
    service.db.set_setting("sync_channel", "relay")
    service.db.set_setting("sync_node", "me")
    assert service.db.get_setting("sync_dir", "") == ""
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    _forbid_legacy(monkeypatch)
    published = _mobile_spy(monkeypatch)
    decisions = iter((("heartbeat-host", True), ("poll-host", False)))
    decision_nodes = []

    def bot_decision(me, nodes):
        assert me == "me"
        decision_nodes.append(nodes)
        return next(decisions)

    monkeypatch.setattr(sync, "bot_decision", bot_decision)
    assert service.sync_enabled() is True
    assert service.sync_now() is True
    assert service.sync_now() is True       # второй цикл сразу: heartbeat ещё не должен повторяться

    assert [name for name, _kw in relay_fake.calls] == ["run_once", "heartbeat", "run_once", "nodes"]
    heartbeat_kw = relay_fake.calls[1][1]
    assert heartbeat_kw["rootp"] is None
    assert heartbeat_kw["bot_able"] is False and heartbeat_kw["version"]
    assert decision_nodes == [relay_fake.heartbeat_nodes, relay_fake.poll_nodes]
    assert [call["rootp"] for call in published] == [None, None]
    assert results[0]["host"] == "heartbeat-host" and results[0]["may_host"] is True
    assert results[1]["host"] == "poll-host" and results[1]["may_host"] is False
    assert [r["me"] for r in results] == ["me", "me"]
    assert [r["mobile"] for r in results] == [True, True]


@pytest.mark.parametrize("channel", ["", "auto"], ids=["legacy", "auto-incomplete"])
def test_legacy_cycle_and_auto_incomplete_keep_file_calls(svc, relay_fake, monkeypatch, channel):
    service, results = svc
    root = Path(db_path()).parent / "legacy-root"
    service.db.set_setting("sync_channel", channel)
    service.db.set_setting("sync_node", "me")
    monkeypatch.setattr(relay_channel, "ready", lambda db: False)
    monkeypatch.setattr(sync, "enabled", lambda db: True)
    calls = _legacy_cycle(monkeypatch, root)
    published = _mobile_spy(monkeypatch)
    monkeypatch.setattr(sync, "bot_decision", lambda me, nodes: ("legacy-host", False))

    assert service.sync_enabled() is True
    assert service.sync_now() is True

    assert [name for name, _kw in calls] == ["run_once", "root", "heartbeat", "nodes", "cleanup_slots"]
    assert calls[0][1] == {"pull_gist": True}
    assert calls[1][1] == {} and calls[2][1]["rootp"] == root
    assert calls[3][1] == {"rootp": root} and calls[4][1] == {"rootp": root}
    assert relay_fake.calls == []
    assert [call["rootp"] for call in published] == [root]
    assert results[-1]["host"] == "legacy-host" and results[-1]["me"] == "me"


def test_manual_relay_config_error_is_reported_without_legacy(svc, relay_fake, monkeypatch):
    service, results = svc
    service.db.set_setting("sync_channel", "relay")
    error = relay_client.RelayError("Не настроен relay", code="activation_required")

    def not_ready(db):
        raise error

    monkeypatch.setattr(relay_channel, "ready", not_ready)
    _forbid_legacy(monkeypatch)
    published = _mobile_spy(monkeypatch)
    remote = []
    monkeypatch.setattr(service, "_run_remote_commands", lambda: remote.append(True))

    assert service.sync_enabled() is True       # tick должен запустить цикл и показать ошибку настройки
    assert service.sync_now() is True
    assert results[-1]["error"] == "Не настроен relay"
    assert relay_fake.calls == [] and published == [] and remote == []


def test_sync_leave_relay_flushes_and_leaves_without_legacy(svc, relay_fake, monkeypatch):
    service, _results = svc
    service.db.set_setting("sync_channel", "relay")
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    _forbid_legacy(monkeypatch)

    service._sync_leave()

    assert [name for name, _kw in relay_fake.calls] == ["run_once", "leave"]
    assert all(kw["rootp"] is None for _name, kw in relay_fake.calls)


def test_sync_leave_relay_errors_do_not_escape(svc, relay_fake, monkeypatch):
    service, _results = svc
    service.db.set_setting("sync_channel", "relay")
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    _forbid_legacy(monkeypatch)

    def failed_flush(*a, **k):
        raise RuntimeError("relay unavailable")

    monkeypatch.setattr(relay_fake.module, "run_once", failed_flush)
    service._sync_leave()                       # leave вызывается даже после ошибки flush
    assert [name for name, _kw in relay_fake.calls] == ["leave"]


def test_claim_relay_errors_and_bad_config_wait(svc, relay_fake, monkeypatch):
    service, _results = svc
    service.db.set_setting("sync_channel", "relay")
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    _forbid_legacy(monkeypatch)

    def failed_claim(*a, **k):
        raise RuntimeError("coordination unavailable")

    monkeypatch.setattr(relay_fake.module, "claim", failed_claim)
    assert service._claim("cmd_1") == "wait"

    def bad_config(db):
        raise relay_client.RelayError("bad config", code="activation_required")

    monkeypatch.setattr(relay_channel, "ready", bad_config)
    assert service._claim("cmd_2") == "wait"


def test_claim_relay_dual_write_passes_legacy_root(svc, relay_fake, monkeypatch):
    service, _results = svc
    root = Path(db_path()).parent / "dual-root"
    service.db.set_setting("sync_channel", "relay")
    service.db.set_setting("sync_dual_write", "1")
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    monkeypatch.setattr(sync, "root", lambda db: root)

    assert service._claim("phonebook_1") == "won"
    assert relay_fake.calls == [("claim", {"slot": "phonebook_1", "rootp": root, "now": None})]


def test_claim_legacy_error_keeps_permissive_fallback(svc, relay_fake, monkeypatch):
    service, _results = svc
    monkeypatch.setattr(sync, "enabled", lambda db: True)

    def failed_claim(db, slot):
        raise RuntimeError("shared folder unavailable")

    monkeypatch.setattr(sync, "claim", failed_claim)
    assert service._claim("cmd_legacy") == "won"
    assert relay_fake.calls == []


def test_remote_command_is_not_run_while_relay_claim_waits(svc, relay_fake, monkeypatch):
    service, _results = svc
    service.db.set_setting("sync_channel", "relay")
    monkeypatch.setattr(relay_channel, "ready", lambda db: True)
    monkeypatch.setattr(relay_fake.module, "claim", lambda db, slot, rootp=None, now=None: "wait")
    monkeypatch.setattr(mobile, "pending", lambda db: [{"gid": "g1", "id": 7, "kind": "check"}])
    ran, statuses = [], []
    monkeypatch.setattr(mobile, "run_command", lambda *a, **k: ran.append((a, k)) or ("done", "ok"))
    monkeypatch.setattr(mobile, "set_status", lambda *a, **k: statuses.append((a, k)))

    service._run_remote_commands()

    assert ran == [] and statuses == []
