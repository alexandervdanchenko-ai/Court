"""Проверки назначенных ролей узлов (К3): подпись, срок, primary, резерв и совместимость автовыборов."""
import base64
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from courtmon import license as LIC
from courtmon import role as ROLE
from courtmon import sync as SY
from courtmon.db import Database

DEV_PRIV = Path(__file__).resolve().parents[1] / "server" / "keys" / "dev_ed25519_private.pem"


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utc(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _sign(payload):
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(DEV_PRIV.read_bytes(), password=None)
    sig = key.sign(LIC.canonical(payload))
    return json.dumps({"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}, ensure_ascii=False)


def _license_blob(db, firm_id=7):
    return _sign({
        "format": "courtmon-license/1", "firm": "ООО Ромашка", "firm_id": firm_id,
        "install_id": LIC.install_id(db), "tariff": {"blocks": [], "seats": 3},
        "paid_until": _utc(_now() + timedelta(days=30)), "status": "active",
        "issued_at": _utc(_now()), "nonce": "license-role-test",
    })


def _role_blob(primary="pc-p", backup=None, firm_id=7, issued=None, expires=None, worker=None):
    issued = issued or _now()
    payload = {
        "format": "courtmon-role/1", "firm_id": firm_id, "primary": primary,
        "backup": list(backup or []), "issued_at": _utc(issued), "nonce": "role-test-1",
        "expires": _utc(expires or issued + timedelta(days=7)),
    }
    if worker is not None:
        payload["worker"] = worker
    return _sign(payload)


def _node(tmp_path, name, install_id, root=None, enabled=True):
    db = Database(tmp_path / f"{name}.db")
    db.set_setting("install_id", install_id)
    db.set_setting("sync_node", f"node-{install_id}")
    if root is not None:
        db.set_setting("sync_dir", str(root))
    if enabled:
        db.set_setting(LIC.SETTING_ENABLED, "1")
        assert LIC.apply_license(db, _license_blob(db))[0]
    return db


@pytest.fixture()
def cluster(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))
    root = tmp_path / SY.DIR_NAME
    nodes = [_node(tmp_path, name, iid, root) for name, iid in
             (("primary", "pc-p"), ("backup1", "pc-b1"), ("backup2", "pc-b2"))]
    blob = _role_blob("pc-p", ["pc-b1", "pc-b2"])
    for db in nodes:
        assert ROLE.apply(db, blob)[0]
    return nodes, root


def _stale(root, install_id):
    path = root / "nodes" / f"node-{install_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["ts"] = time.time() - SY.ALIVE - 5
    path.write_text(json.dumps(data), encoding="utf-8")


def test_signature_and_tampered_role_rejected(tmp_path):
    db = _node(tmp_path, "signed", "pc-p")
    blob = _role_blob("pc-p", ["pc-b1"])
    assert ROLE.apply(db, blob)[0]
    assert ROLE.assigned_primary(db) == "pc-p"
    assert ROLE.is_primary(db) is True
    assert ROLE.backup_list(db) == ["pc-b1"]
    forged = json.loads(blob)
    forged["payload"]["primary"] = "pc-attacker"
    assert not ROLE.apply(db, json.dumps(forged, ensure_ascii=False))[0]
    assert ROLE.assigned_primary(db) == "pc-p"       # подделка не заменила действительный документ
    db.set_setting(ROLE.SETTING_BLOB, json.dumps(forged, ensure_ascii=False))
    assert ROLE.assigned_primary(db) is None          # порча локального кэша возвращает автовыборы
    assert ROLE.allows(db, "pc-attacker") is None


def test_expired_and_other_firm_role_rejected(tmp_path):
    db = _node(tmp_path, "expired", "pc-p")
    issued = _now() - timedelta(days=8)
    expired = _role_blob(issued=issued, expires=issued + timedelta(days=7))
    assert not ROLE.apply(db, expired)[0]
    assert ROLE.document(db) is None
    wrong_firm = _role_blob(firm_id=999)
    assert not ROLE.apply(db, wrong_firm)[0]
    assert ROLE.document(db) is None


def test_signed_worker_is_optional_validated_and_distinct(tmp_path):
    db = _node(tmp_path, "worker", "server-1")
    assert ROLE.apply(db, _role_blob("pc-p", ["pc-b1"], worker="server-1"))[0]
    assert ROLE.assigned_worker(db) == "server-1"
    assert ROLE.is_worker(db) is True
    assert ROLE.is_primary(db) is False
    assert ROLE.assigned_primary(db) == "pc-p"
    assert ROLE.heartbeat_info(db).get("role_worker") is None

    for worker in ("", "  ", 7, "pc-p", "pc-b1"):
        ok, _message = ROLE.apply(db, _role_blob("pc-p", ["pc-b1"], worker=worker))
        assert not ok
        assert ROLE.assigned_worker(db) == "server-1"
    assert ROLE.apply(db, _role_blob("pc-p", ["pc-b1"]))[0]
    assert ROLE.assigned_worker(db) is None
    assert ROLE.is_worker(db) is False


def test_assigned_primary_hosts_bot_and_wins_claims(cluster):
    (primary, backup1, backup2), root = cluster
    now = time.time()
    for db in (primary, backup1, backup2):
        SY.heartbeat(db, root, bot_able=True, started=now - 1000)
    ns = SY.nodes(root, now)
    assert SY.bot_decision("node-pc-p", ns, now) == ("node-pc-p", False)
    assert SY.bot_decision("node-pc-b1", ns, now) == ("node-pc-p", False)
    assert SY.bot_decision("node-pc-b2", ns, now) == ("node-pc-p", False)
    assert ROLE.allows(primary, "pc-p") is True
    assert ROLE.allows(backup1, "pc-b1") is False
    assert SY.claim(primary, "check_role") == "won"
    assert SY.claim(backup1, "check_role") == "lost"
    assert SY.claim(backup2, "check_role") == "lost"


def test_failover_follows_backup_order_and_logs_once(cluster, monkeypatch):
    (primary, backup1, backup2), root = cluster
    now = time.time()
    for db in (primary, backup1, backup2):
        SY.heartbeat(db, root, bot_able=True, started=now - 1000)
    logs, notices = [], []
    monkeypatch.setattr("courtmon.bot.log", lambda text: logs.append(text))
    monkeypatch.setattr(ROLE, "_notify_owner", lambda db, text: notices.append(text))
    _stale(root, "pc-p")
    SY.heartbeat(backup1, root, bot_able=True, started=now - 1000)
    SY.heartbeat(backup2, root, bot_able=True, started=now - 1000)
    ns = SY.nodes(root)
    assert SY.bot_decision("node-pc-b1", ns) == ("node-pc-b1", False)
    assert SY.bot_decision("node-pc-b2", ns) == ("node-pc-b1", False)
    assert SY.claim(backup1, "check_failover") == "won"
    assert SY.claim(backup2, "check_failover") == "lost"
    assert len(logs) == 2 and len(notices) == 1     # запись на каждом ПК, Telegram - от вступившего резерва
    assert "pc-b1" in notices[0]
    SY.heartbeat(backup1, root, bot_able=True, started=now - 1000)
    assert len(notices) == 1                         # повторный heartbeat не шлёт сообщение заново
    _stale(root, "pc-b1")
    SY.heartbeat(backup2, root, bot_able=True, started=now - 1000)
    ns = SY.nodes(root)
    assert SY.bot_decision("node-pc-b2", ns) == ("node-pc-b2", False)
    assert SY.claim(backup2, "check_failover") == "won"
    assert len(notices) == 2 and "pc-b2" in notices[-1]


def test_returned_primary_immediately_replaces_backup(cluster):
    (primary, backup1, backup2), root = cluster
    now = time.time()
    for db in (primary, backup1, backup2):
        SY.heartbeat(db, root, bot_able=True, started=now - 1000)
    _stale(root, "pc-p")
    SY.heartbeat(backup1, root, bot_able=True, started=now - 1000)
    SY.heartbeat(backup2, root, bot_able=True, started=now - 1000)
    assert SY.bot_decision("node-pc-b1", SY.nodes(root)) == ("node-pc-b1", False)
    SY.heartbeat(primary, root, bot_able=True, started=now - 1000)
    # Резервы ещё не обновляли свои файлы и хранят role_host=pc-b1, но свежий primary имеет приоритет.
    ns = SY.nodes(root)
    assert SY.bot_decision("node-pc-b1", ns) == ("node-pc-p", False)
    assert SY.bot_decision("node-pc-b2", ns) == ("node-pc-p", False)
    assert SY.claim(backup1, "check_returned_primary") == "lost"


def test_no_live_assigned_node_waits_without_double_work(cluster, monkeypatch):
    (_primary, _backup1, _backup2), root = cluster
    observer = _node(root.parent, "observer", "pc-other", root)
    assert ROLE.apply(observer, _role_blob("pc-p", ["pc-b1", "pc-b2"]))[0]
    dead = [{"node": f"node-{iid}", "install_id": iid, "alive": False}
            for iid in ("pc-p", "pc-b1", "pc-b2")]
    monkeypatch.setattr(SY, "nodes", lambda rootp, now=None: dead)
    assert ROLE.decision(observer, "pc-other") == "wait"
    assert SY.claim(observer, "check_wait") == "wait"
    mine = {"node": "node-pc-other", "role_nonce": "role-test-1", "role_host": None, "alive": True}
    assert SY.bot_decision("node-pc-other", [mine]) == (SY.ROLE_WAIT, False)


def test_no_document_keeps_previous_elections(tmp_path):
    root = tmp_path / "sync"
    db = _node(tmp_path, "auto", "pc-auto", root)
    assert ROLE.allows(db, "pc-auto") is None
    beat = SY.heartbeat(db, root, bot_able=True, started=time.time() - 1000)
    assert "role_nonce" not in beat
    assert SY.claim(db, "check_auto") == "wait"      # прежняя первая заявка и SETTLE
    ns = SY.nodes(root)
    assert SY.bot_decision("node-pc-auto", ns) == (None, True)


def test_disabled_licensing_keeps_previous_elections(tmp_path):
    root = tmp_path / "sync"
    db = _node(tmp_path, "disabled", "pc-p", root)
    assert ROLE.apply(db, _role_blob("pc-p", ["pc-b1"]))[0]
    db.set_setting(LIC.SETTING_ENABLED, "0")
    assert ROLE.allows(db, "pc-p") is None
    beat = SY.heartbeat(db, root, bot_able=True, started=time.time() - 1000)
    assert "role_nonce" not in beat and "install_id" not in beat
    assert SY.claim(db, "check_disabled") == "wait"
    assert SY.bot_decision("node-pc-p", SY.nodes(root)) == (None, True)


@pytest.mark.parametrize("method", ["refresh", "activate"])
def test_license_response_accepts_and_removes_role(tmp_path, monkeypatch, method):
    db = _node(tmp_path, method, "pc-p")
    db.set_setting(LIC.SETTING_SERVER, "https://license.example.test")
    key = "A" * 30 + "a" * 30
    db.set_setting(LIC.SETTING_KEY, key)
    response = {"license": _license_blob(db), "role": _role_blob("pc-p", ["pc-b1"])}
    monkeypatch.setattr(LIC, "_post", lambda db, path, body: response)
    ok, _message = LIC.refresh(db) if method == "refresh" else LIC.activate(db, key)
    assert ok and ROLE.assigned_primary(db) == "pc-p"
    response = {"license": _license_blob(db)}        # администратор снял назначение
    ok, _message = LIC.refresh(db) if method == "refresh" else LIC.activate(db, key)
    assert ok and ROLE.assigned_primary(db) is None
