"""Проверки серверного назначения primary и выдачи подписанного документа роли (К3)."""
import base64
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from admincenter import create_app, keys as KEYS  # noqa: E402
from admincenter.storage import Storage  # noqa: E402


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "roles.db"
    st = Storage(db)
    firm_id = st.create_firm("ООО Ромашка", seats=3, days=30)
    key = st.issue_key(firm_id)
    client = create_app(db).test_client()
    for install_id in ("pc-p", "pc-b1", "pc-b2"):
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
