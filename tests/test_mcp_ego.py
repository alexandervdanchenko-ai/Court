"""Коннектор ego-browser и HTTP-обёртка протокола: регистрация инструментов, проверки аргументов, JSON-RPC поверх HTTP."""
import json

from courtmon import mcp_ego
from courtmon.mcp_http import _http_once
from courtmon.mcp_server import Server


def test_ego_tools_unique_and_documented():
    names = [n for n, _d, _s, _f, _ro in mcp_ego.TOOLS]
    assert len(names) == len(set(names))
    for name, desc, schema, fn, ro in mcp_ego.TOOLS:
        assert desc and schema.get("type") == "object" and callable(fn)
        assert mcp_ego.EGO.handlers[name] is fn


def test_ego_server_uses_bridge_name():
    assert mcp_ego.EGO.name == "ego-browser"
    listed = {t["name"] for t in mcp_ego.EGO.tools_list()}
    assert listed == {n for n, *_ in mcp_ego.TOOLS}


def test_ego_url_only_http():
    assert mcp_ego._url("https://sudrf.ru/page") == "https://sudrf.ru/page"
    assert mcp_ego._url("about:blank", blank=True) == "about:blank"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://host/x", "C:\\Windows\\system32"):
        try:
            mcp_ego._url(bad, blank=True)
        except ValueError:
            continue
        raise AssertionError(f"адрес прошёл проверку: {bad}")


def test_ego_timeout_bounds():
    assert mcp_ego._timeout_ms({}) == 60000
    assert mcp_ego._timeout_ms({"timeout_ms": 10}) == 1000
    assert mcp_ego._timeout_ms({"timeout_ms": 10 ** 9}) == 300000


def test_http_once_initialize_and_tools_list():
    srv = Server("test", "тест", "инструкции", mcp_ego.TOOLS)
    code, out = _http_once(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                       "params": {"protocolVersion": "2025-06-18"}}), None, srv)
    assert code == 200 and out["result"]["serverInfo"]["name"] == "test"
    code, out = _http_once(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}), None, srv)
    assert code == 200 and any(t["name"] == "ego_status" for t in out["result"]["tools"])


def test_http_once_bad_json():
    code, out = _http_once("{не json", None, mcp_ego.EGO)
    assert code == 400 and out["error"]["code"] == -32700


def test_http_once_batch_skips_notifications():
    body = json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                       {"jsonrpc": "2.0", "method": "notifications/initialized"}])
    code, out = _http_once(body, None, mcp_ego.EGO)
    assert code == 200 and len(out) == 1 and out[0]["result"] == {}
