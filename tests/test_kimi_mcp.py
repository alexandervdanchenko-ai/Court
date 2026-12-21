"""Запись настроек MCP Kimi: записи серверов, установка/снятие, состояние."""
import json

from courtmon import kimi_mcp, mcp_http


def _patch_state(monkeypatch, state=None, token="tok"):
    monkeypatch.setattr(mcp_http, "_load_state", lambda: state or {})
    monkeypatch.setattr(mcp_http, "http_token", lambda: token)


def test_entries_shape(monkeypatch):
    _patch_state(monkeypatch, {"servers": {"court-monitor": {"port": 9001},
                                           "ego-browser": {"port": 9002}}}, token="tok123")
    ent = kimi_mcp.entries()
    assert ent["court-monitor"]["url"] == "http://127.0.0.1:9001/mcp"
    assert ent["ego-browser"]["url"] == "http://127.0.0.1:9002/mcp"
    assert ent["court-monitor"]["headers"]["Authorization"] == "Bearer tok123"
    assert ent["ego-browser"]["headers"]["Authorization"] == "Bearer tok123"


def test_entries_default_ports(monkeypatch):
    _patch_state(monkeypatch)
    ent = kimi_mcp.entries()
    assert ent["court-monitor"]["url"] == "http://127.0.0.1:%d/mcp" % mcp_http.DEFAULT_PORT
    assert ent["ego-browser"]["url"] == "http://127.0.0.1:%d/mcp" % mcp_http.DEFAULT_EGO_PORT


def test_install_and_status(tmp_path, monkeypatch):
    _patch_state(monkeypatch)
    p = tmp_path / "mcp.json"
    assert kimi_mcp.status([p]) == "none"
    done = kimi_mcp.install([p])
    assert done == [p] and kimi_mcp.status([p]) == "ok"
    assert kimi_mcp.install([p]) == [p]            # идемпотентно: файл перезаписывать не нужно
    data = json.loads(p.read_text(encoding="utf-8"))
    assert set(data["mcpServers"]) == {"court-monitor", "ego-browser"}
    assert not p.with_suffix(".json.bak").exists()     # бэкап делается только при перезаписи существующего


def test_install_keeps_other_servers(tmp_path, monkeypatch):
    _patch_state(monkeypatch)
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"mcpServers": {"other": {"url": "http://x/mcp"}}}), encoding="utf-8")
    kimi_mcp.install([p])
    data = json.loads(p.read_text(encoding="utf-8"))
    assert "other" in data["mcpServers"] and "court-monitor" in data["mcpServers"]


def test_status_other(tmp_path, monkeypatch):
    _patch_state(monkeypatch)
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"mcpServers": {"court-monitor": {"url": "http://127.0.0.1:1/mcp"}}}),
                 encoding="utf-8")
    assert kimi_mcp.status([p]) == "other"


def test_uninstall_keeps_other_servers(tmp_path, monkeypatch):
    _patch_state(monkeypatch)
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"mcpServers": {"other": {"url": "http://x/mcp"}}}), encoding="utf-8")
    kimi_mcp.install([p])
    done = kimi_mcp.uninstall([p])
    assert done == [p]
    data = json.loads(p.read_text(encoding="utf-8"))
    assert "court-monitor" not in data["mcpServers"] and "other" in data["mcpServers"]


def test_check_repair(tmp_path, monkeypatch):
    _patch_state(monkeypatch)
    p = tmp_path / "mcp.json"
    monkeypatch.setattr(kimi_mcp, "config_paths", lambda: [p])
    res = kimi_mcp.check(repair=True)
    assert res["status"] == "ok" and p.exists()
    res = kimi_mcp.check()
    assert res["files"][0]["connectors"]["ego-browser"] == "ok"
