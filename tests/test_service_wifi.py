"""Service: ручной Wi-Fi не обращается к OneDrive или relay."""
import pytest

from courtmon import mobile, resources, sync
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


def test_wifi_only_cycle_has_no_legacy_or_relay_calls(svc, monkeypatch):
    service, results = svc
    sync.enable_local(service.db, "общая фраза 123")
    service.db.set_setting("sync_channel", "wifi")
    service.db.set_setting("wifi_enabled", "1")
    service.db.set_setting("sync_node", "wifi-pc")
    service.db.set_setting("sync_key", "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=")

    def forbidden(*a, **k):
        raise AssertionError("legacy sync не должен вызываться в Wi-Fi-only")

    for name in ("run_once", "root", "heartbeat", "nodes", "cleanup_slots", "leave", "claim"):
        monkeypatch.setattr(sync, name, forbidden)
    published = []
    monkeypatch.setattr(mobile, "publish", lambda db, rootp=None, **kw: published.append(rootp) or True)
    monkeypatch.setattr(service, "_run_remote_commands", lambda: None)

    assert service.sync_enabled() is True
    assert service.sync_now() is True
    assert published == [None]
    assert results[-1]["exported"] == 0 and results[-1]["mobile"] is True
    assert "error" not in results[-1]
    assert service._claim("cmd_wifi") == "won"
    service._sync_leave()


def test_wifi_mode_requires_explicit_enable(svc):
    service, _results = svc
    service.db.set_setting("sync_channel", "wifi")
    service.db.set_setting("wifi_enabled", "0")
    assert service.sync_enabled() is False


def test_service_starts_production_provider_and_pairs_over_https(svc, tmp_path):
    import hashlib
    import json
    import socket
    import ssl
    from http.client import HTTPConnection
    from urllib.parse import parse_qs, urlsplit

    service, _results = svc
    sync.enable_local(service.db, "общая фраза 123")
    service.db.set_setting("sync_node", "wifi-pc")
    service.db.set_setting("sync_channel", "wifi")
    service.db.set_setting("wifi_enabled", "1")
    service.db.set_setting("cases_dir", str(tmp_path / "Дела"))
    status = service.wifi_apply(host="127.0.0.1", port=0, data_dir=tmp_path / "identity")
    assert status["running"] and status["url"].startswith("https://127.0.0.1:")
    server = service._wifi
    assert server.snapshot_provider.__closure__ is not None  # не injected holder: постоянная SQLite-реализация
    query = parse_qs(urlsplit(service.wifi_pair_code()).query)
    assert query["n"] == ["wifi-pc"] and query["h"] == [server.base_url]

    def request(path, body=None, token=None):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cadata=server.identity.certificate_pem)
        conn = HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.sock = context.wrap_socket(socket.create_connection(("127.0.0.1", server.port), timeout=5),
                                       server_hostname="CourtMonitor")
        headers = {}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            conn.request("POST" if body is not None else "GET", path, raw, headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    code = query["o"][0]
    status, _headers, raw = request("/pair", {"code": code, "node_id": "phone1", "name": "iPhone"})
    assert status == 200
    token = json.loads(raw)["pair_token"]
    status, headers, raw = request("/snapshot?after=0", token=token)
    assert status == 200 and raw
    assert hashlib.sha256(raw).hexdigest() == headers["X-CourtMon-SHA256"]
    snap = mobile.unpack(sync.key_of(service.db), raw)
    assert snap["v"] == 2 and snap["node"] == "wifi-pc" and snap["snapshot_seq"] >= 1
    assert service.wifi_pairs() == [{"node": "phone1", "name": "iPhone",
                                     "created_at": service.wifi_pairs()[0]["created_at"]}]
    assert service.wifi_revoke("phone1") is True
    assert request("/snapshot?after=0", token=token)[0] == 401
    service.wifi_stop()
    assert not server.running


def test_service_license_lock_stops_wifi(svc, tmp_path, monkeypatch):
    from courtmon import license as lic
    service, _results = svc
    sync.enable_local(service.db, "общая фраза 123")
    service.db.set_setting("sync_channel", "wifi")
    service.db.set_setting("wifi_enabled", "1")
    service.wifi_apply(host="127.0.0.1", port=0, data_dir=tmp_path / "identity")
    server = service._wifi
    monkeypatch.setattr(lic, "is_blocked", lambda db: True)
    assert service.wifi_apply()["running"] is False
    assert not server.running
