"""Проверки серверного назначения primary и выдачи подписанного документа роли (К3)."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import admin_tool  # noqa: E402
from admincenter import create_app, keys as KEYS  # noqa: E402
from admincenter.storage import Storage  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "roles.db"
    st = Storage(db)
    firm_id = st.create_firm("ООО Ромашка", seats=4, days=30)
    key = st.issue_key(firm_id)
    client = create_app(db).test_client()
    for install_id in ("pc-p", "pc-b1", "pc-b2", "worker-1"):
        r = client.post("/api/activate", json={"key": key, "install_id": install_id})
        assert r.status_code == 200 and "role" not in r.get_json()
    return client, st, firm_id, key


def _verified_payload(blob):
    from cryptography.hazmat.primitives import serialization
    obj = json.loads(blob)
    pub = serialization.load_pem_public_key(KEYS.public_pem())
    pub.verify(base64.b64decode(obj["sig"]), KEYS.canonical(obj["payload"]))
    return obj["payload"]


def test_set_primary_and_ordered_backup(env):
    _client, st, firm_id, _key = env
    assert st.get_roles(firm_id) is None
    st.set_primary(firm_id, "pc-p", ["pc-b2", "pc-b1"])
    assert st.get_roles(firm_id) == {"firm_id": firm_id, "primary": "pc-p", "backup": ["pc-b2", "pc-b1"]}
    st.set_primary(firm_id, "pc-b1", ["pc-p"])
    assert st.get_roles(firm_id)["primary"] == "pc-b1"
    assert st.get_roles(firm_id)["backup"] == ["pc-p"]


def test_worker_assignment_is_signed_and_not_sticky(env):
    client, st, firm_id, key = env
    st.set_primary(firm_id, "pc-p", ["pc-b1"], worker="worker-1")
    assert st.get_roles(firm_id) == {
        "firm_id": firm_id, "primary": "pc-p", "backup": ["pc-b1"], "worker": "worker-1"}
    response = client.post("/api/license", json={"key": key, "install_id": "worker-1"}).get_json()
    payload = _verified_payload(response["role"])
    assert payload["worker"] == "worker-1"
    repeated = client.post("/api/license", json={"key": key, "install_id": "pc-p"}).get_json()
    assert _verified_payload(repeated["role"])["nonce"] == payload["nonce"]
    st.set_primary(firm_id, "pc-p", ["pc-b1"])
    assert "worker" not in st.get_roles(firm_id)
    payload = _verified_payload(client.post(
        "/api/license", json={"key": key, "install_id": "worker-1"}).get_json()["role"])
    assert "worker" not in payload


def test_worker_must_be_distinct_activated_installation(env):
    _client, st, firm_id, _key = env
    for worker in ("pc-p", "pc-b1", "unknown"):
        with pytest.raises(ValueError):
            st.set_primary(firm_id, "pc-p", ["pc-b1"], worker=worker)
    st.set_primary(firm_id, "pc-p", ["pc-b1"], worker="worker-1")
    st.set_primary(firm_id, "pc-p", ["pc-b1"], worker="  ")
    assert "worker" not in st.get_roles(firm_id)


def test_existing_role_database_gets_nullable_worker(tmp_path):
    import sqlite3
    path = tmp_path / "old-roles.db"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE node_roles (firm_id INTEGER PRIMARY KEY, primary_install_id TEXT NOT NULL, "
                "backup TEXT NOT NULL DEFAULT '[]', updated_at TEXT NOT NULL)")
    raw.commit()
    raw.close()
    st = Storage(path)
    assert "worker_install_id" in {r[1] for r in st.conn.execute("PRAGMA table_info(node_roles)")}
    st.conn.close()
    assert Storage(path).conn is not None


def test_license_contains_signed_role(env):
    client, st, firm_id, key = env
    st.set_primary(firm_id, "pc-p", ["pc-b1", "pc-b2"])
    r = client.post("/api/license", json={"key": key, "install_id": "pc-b1"})
    assert r.status_code == 200
    payload = _verified_payload(r.get_json()["role"])
    assert payload["format"] == "courtmon-role/1"
    assert payload["firm_id"] == firm_id and payload["primary"] == "pc-p"
    assert payload["backup"] == ["pc-b1", "pc-b2"]
    assert payload["nonce"]
    issued = datetime.strptime(payload["issued_at"], "%Y-%m-%d %H:%M:%S")
    expires = datetime.strptime(payload["expires"], "%Y-%m-%d %H:%M:%S")
    assert (expires - issued).days == 7


def test_activate_contains_role_only_after_assignment(env):
    client, st, firm_id, key = env
    before = client.post("/api/license", json={"key": key, "install_id": "pc-p"}).get_json()
    assert "license" in before and "role" not in before
    st.set_primary(firm_id, "pc-p", ["pc-b1"])
    after = client.post("/api/activate", json={"key": key, "install_id": "pc-p"}).get_json()
    assert _verified_payload(after["role"])["primary"] == "pc-p"


def test_primary_must_belong_to_firm_without_duplicates(env):
    _client, st, firm_id, _key = env
    with pytest.raises(ValueError):
        st.set_primary(firm_id, "unknown", [])
    with pytest.raises(ValueError):
        st.set_primary(firm_id, "pc-p", ["pc-p"])
    with pytest.raises(ValueError):
        st.set_primary(firm_id, "pc-p", ["pc-b1", "pc-b1"])
    other_firm = st.create_firm("Другая фирма")
    with pytest.raises(ValueError):
        st.set_primary(other_firm, "pc-p", [])


def test_clear_primary_is_idempotent_and_license_omits_role(env):
    client, st, firm_id, key = env
    st.set_primary(firm_id, "pc-p", ["pc-b1"])
    assigned = client.post("/api/license", json={"key": key, "install_id": "pc-p"}).get_json()
    assert "role" in assigned

    assert st.clear_primary(firm_id) is True
    assert st.get_roles(firm_id) is None
    cleared = client.post("/api/license", json={"key": key, "install_id": "pc-p"})
    assert cleared.status_code == 200
    assert "license" in cleared.get_json() and "role" not in cleared.get_json()

    assert st.clear_primary(firm_id) is False
    with pytest.raises(ValueError, match=f"Фирма id={firm_id + 100} не найдена"):
        st.clear_primary(firm_id + 100)


def test_primary_clear_cli_output_and_missing_firm(env, monkeypatch, capsys):
    _client, st, firm_id, _key = env
    st.set_primary(firm_id, "pc-p", ["pc-b1"])
    monkeypatch.setattr(admin_tool, "DB_PATH", str(st.path))

    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "primary-clear", str(firm_id)])
    admin_tool.main()
    assert capsys.readouterr().out.strip() == (
        f"Назначение ведущего узла и резерва фирмы id={firm_id} снято")
    assert st.get_roles(firm_id) is None

    admin_tool.main()
    assert capsys.readouterr().out.strip() == (
        f"Назначение ведущего узла фирмы id={firm_id} уже отсутствует")

    missing_id = firm_id + 100
    monkeypatch.setattr(sys, "argv", ["admin_tool.py", "primary-clear", str(missing_id)])
    with pytest.raises(SystemExit) as exc:
        admin_tool.main()
    assert exc.value.code == f"Фирма id={missing_id} не найдена"
