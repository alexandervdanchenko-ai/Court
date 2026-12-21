"""Клиент ретранслятора против Flask test_client: реальной сети и внешних сервисов нет."""
import base64
import sys
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from admincenter import create_app  # noqa: E402
from admincenter.relay import register_relay  # noqa: E402
from courtmon import mobile, relay_client  # noqa: E402


class _Db:
    def __init__(self, key, install_id, node):
        self.values = {"license_server": "https://admin.test", "license_key": key,
                       "install_id": install_id, "sync_node": node}

    def get_setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class _FlaskTransport:
    """Адаптер requests-вызова к WSGI test_client; наружу ничего не отправляется."""

    def __init__(self, client):
        self.client = client
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        parsed = urlsplit(url)
        params = kwargs.get("params") or {}
        query = urlencode(params)
        target = parsed.path + (("?" + query) if query else "")
        return self.client.open(target, method=method, json=kwargs.get("json"),
                                headers=kwargs.get("headers"))


class _Response:
    def __init__(self, status, data=None, headers=None):
        self.status_code = status
        self._data = data
        self.headers = headers or {}

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


def _line(value):
    return base64.b64encode(b"sealed:" + value.encode()).decode("ascii")


@pytest.fixture()
def env(tmp_path):
    app = create_app(tmp_path / "client-relay.db")
    store = app.config["STORE"]
    register_relay(app, store)
    firm_id = store.create_firm("Фирма", seats=2)
    key = store.issue_key(firm_id)
    client = app.test_client()
    for install_id, node in (("install-1", "pc-one"), ("install-2", "pc-two")):
        assert client.post("/api/activate", json={"key": key, "install_id": install_id}).status_code == 200
        assert client.put(
            "/api/sync/node", json={"node_id": node, "heartbeat": _line(node)},
            headers={"Authorization": f"Bearer {key}", "X-CourtMon-Install-Id": install_id,
                     "Idempotency-Key": str(uuid.uuid4())}).status_code == 200
    transport = _FlaskTransport(client)
    return {"app": app, "store": store, "key": key, "transport": transport,
            "db1": _Db(key, "install-1", "pc-one"), "db2": _Db(key, "install-2", "pc-two")}


def test_mobile_pack_snapshot_roundtrip_without_network(env):
    db1, db2, transport = env["db1"], env["db2"], env["transport"]
    firm_key = b"f" * 32
    original = {"v": 2, "node": "pc-one", "snapshot_seq": 7,
                "generated_utc": 1_800_000_000_000, "cases": [{"number": "А40-1/2026"}]}
    blob = mobile.pack(firm_key, original)
    upload_id = uuid.uuid4()
    pushed = relay_client.push_snapshot(db1, blob, upload_id=upload_id, transport=transport)
    assert pushed["server_seq"] == 1 and pushed["duplicate"] is False

    # Повтор с прежним идентификатором очереди не создаёт копию.
    repeated = relay_client.push_snapshot(db1, blob, upload_id=upload_id, transport=transport)
    assert repeated["duplicate"] is True and repeated["server_seq"] == 1
    items = relay_client.pull_snapshot(db2, "pc-one", transport=transport)
    assert len(items) == 1 and items[0]["blob"] == blob
    assert "blob_b64" not in items[0]
    assert mobile.unpack(firm_key, items[0]["blob"]) == original
    assert relay_client.pull_snapshot(db2, "pc-one", after=1, transport=transport) == []

    for _method, url, kwargs in transport.calls:
        assert url.startswith("https://admin.test/api/sync/")
        assert env["key"] not in url
        assert kwargs["timeout"] == 15 and kwargs["allow_redirects"] is False


def test_journal_and_phone_command_structures_roundtrip(env):
    db1, db2, transport = env["db1"], env["db2"], env["transport"]
    entry_id = uuid.uuid4()
    packet_id = uuid.uuid4()
    result = relay_client.push_journal(
        db1, [(str(entry_id), _line("phone-edit"))], 0,
        packet_id=packet_id, transport=transport)
    assert result["accepted"] == [{"entry_id": str(entry_id), "seq": 1}]
    page = relay_client.pull_journal(db2, "pc-one", after=0, limit=10, transport=transport)
    assert page == {"entries": [{"entry_id": str(entry_id), "seq": 1, "data": _line("phone-edit")}],
                    "next_cursor": 1, "has_more": False}

    command_id = uuid.uuid4().hex
    command = relay_client.push_command(
        db1, command_id, _line("check"), transport=transport)
    assert command["seq"] == 1 and command["duplicate"] is False
    commands = relay_client.pull_commands(db2, transport=transport)
    assert commands["commands"] == [{"command_id": command_id, "seq": 1,
                                     "author_node": "pc-one", "entry": _line("check")}]
    assert relay_client.pull_commands(db2, after=commands["next_cursor"],
                                      transport=transport)["commands"] == []


def test_network_errors_use_bounded_exponential_retry(env, monkeypatch):
    transport = env["transport"]
    original = transport.__call__
    calls = []

    def flaky(method, url, **kwargs):
        calls.append((method, url))
        if len(calls) <= 2:
            raise requests.ConnectionError("temporary network failure")
        return original(method, url, **kwargs)

    sleeps = []
    monkeypatch.setattr(relay_client.time, "sleep", sleeps.append)
    monkeypatch.setattr(relay_client.random, "uniform", lambda a, b: 0)
    result = relay_client.push_snapshot(
        env["db1"], b"network-retry", upload_id=uuid.uuid4(), transport=flaky)
    assert result["server_seq"] == 1
    assert len(calls) == 3 and sleeps == [1.0, 2.0]


def test_503_and_retry_after_are_retried_without_sleeping_forever(env, monkeypatch):
    transport = env["transport"]
    original = transport.__call__
    calls = []

    def unavailable_once(method, url, **kwargs):
        calls.append(method)
        if len(calls) == 1:
            return _Response(503, {"code": "temporarily_unavailable", "message": "Временно недоступно."})
        return original(method, url, **kwargs)

    sleeps = []
    monkeypatch.setattr(relay_client.time, "sleep", sleeps.append)
    monkeypatch.setattr(relay_client.random, "uniform", lambda a, b: 0)
    result = relay_client.push_snapshot(
        env["db1"], b"server-retry", upload_id=uuid.uuid4(), transport=unavailable_once)
    assert result["server_seq"] == 1 and len(calls) == 2 and sleeps == [1.0]

    calls.clear(); sleeps.clear()

    def rate_limited_once(method, url, **kwargs):
        calls.append(method)
        if len(calls) == 1:
            return _Response(429, {"code": "rate_limited", "message": "Подождите."},
                             {"Retry-After": "7"})
        return original(method, url, **kwargs)

    result = relay_client.push_snapshot(
        env["db1"], b"rate-limit-retry", upload_id=uuid.uuid4(), transport=rate_limited_once)
    assert result["server_seq"] == 2 and sleeps == [7.0]


def test_403_is_not_retried_and_error_does_not_leak_secrets(env, monkeypatch, caplog):
    transport = env["transport"]
    original = transport.__call__
    calls = []

    def counting(method, url, **kwargs):
        calls.append(method)
        return original(method, url, **kwargs)

    sleeps = []
    monkeypatch.setattr(relay_client.time, "sleep", sleeps.append)
    env["db1"].values["license_key"] = "WrongSecretKey" + "x" * 50
    with pytest.raises(relay_client.RelayError) as caught:
        relay_client.pull_nodes(env["db1"], transport=counting)
    assert caught.value.status == 403 and caught.value.code == "access_denied"
    assert len(calls) == 1 and sleeps == []
    assert env["db1"].values["license_key"] not in str(caught.value)
    assert env["db1"].values["license_key"] not in caplog.text


def test_network_retry_exhaustion_is_finite(env, monkeypatch):
    calls = []

    def offline(method, url, **kwargs):
        calls.append(method)
        raise requests.Timeout("offline")

    sleeps = []
    monkeypatch.setattr(relay_client.time, "sleep", sleeps.append)
    monkeypatch.setattr(relay_client.random, "uniform", lambda a, b: 0)
    with pytest.raises(relay_client.RelayError) as caught:
        relay_client.pull_nodes(env["db1"], transport=offline, retries=2)
    assert caught.value.code == "network_error"
    assert len(calls) == 3 and sleeps == [1.0, 2.0]


def test_redirect_is_rejected_without_following_or_retrying(env):
    calls = []

    def redirect(method, url, **kwargs):
        calls.append(url)
        return _Response(302, headers={"Location": "https://attacker.example/"})

    with pytest.raises(relay_client.RelayError) as caught:
        relay_client.pull_nodes(env["db1"], transport=redirect)
    assert caught.value.code == "redirect_forbidden" and len(calls) == 1


def test_client_verifies_returned_snapshot_sha256(env):
    db1, db2, transport = env["db1"], env["db2"], env["transport"]
    relay_client.push_snapshot(db1, b"authentic", upload_id=uuid.uuid4(), transport=transport)
    original = transport.__call__

    def corrupted(method, url, **kwargs):
        response = original(method, url, **kwargs)
        if method == "GET":
            data = response.get_json()
            data["items"][0]["blob_b64"] = base64.b64encode(b"forged").decode("ascii")
            return _Response(200, data)
        return response

    with pytest.raises(relay_client.RelayError) as caught:
        relay_client.pull_snapshot(db2, "pc-one", transport=corrupted)
    assert caught.value.code == "invalid_response"


def test_https_is_mandatory_for_real_requests(env):
    env["db1"].values["license_server"] = "http://admin.test"
    with pytest.raises(relay_client.RelayError) as caught:
        relay_client.pull_nodes(env["db1"])
    assert caught.value.code == "https_required"
