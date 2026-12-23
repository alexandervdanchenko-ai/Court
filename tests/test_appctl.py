"""Управление запущенной программой из сервера инструментов Claude: канал команд, состояние, обновление."""
import json
import pytest

from courtmon import appctl
from courtmon import mcp_server as M


def test_tools_registered():
    names = {t["name"] for t in M.tools_list()}
    assert {"app_status", "app_update", "app_restart", "app_start", "app_show"} <= names
    ro = {t["name"]: t["annotations"]["readOnlyHint"] for t in M.tools_list()}
    assert ro["app_status"] is True and ro["app_update"] is False


def test_unknown_command_refused():
    with pytest.raises(ValueError):
        appctl.send("del C:\\*")


def test_parse_replies():
    assert appctl._parse(None) is None
    assert appctl._parse('{"version": "0.62.0"}') == {"version": "0.62.0"}
    assert appctl._parse("ok")["old_version"] is True


def test_status_when_not_running(monkeypatch):
    monkeypatch.setattr(appctl, "send", lambda cmd, timeout_ms=4000: None)
    out = appctl.status(None, check_latest=False)
    assert out["running"] is False and out["program"] is None
    assert "version" in out["tools_server"]
    r = appctl.command("update")
    assert r["ok"] is False and "не запущена" in r["message"]


def test_status_old_version_and_stale_tools_server(monkeypatch):
    monkeypatch.setattr(appctl, "send", lambda cmd, timeout_ms=4000: "ok")
    assert "до 0.62.0" in appctl.status(None, check_latest=False)["note"]
    assert appctl.command("restart")["ok"] is False
    monkeypatch.setattr(appctl, "send", lambda cmd, timeout_ms=4000: json.dumps({"version": "9.0.0", "build": 999}))
    monkeypatch.setattr(appctl, "_latest", lambda db: {"version": "9.1.0", "build": 1000})
    out = appctl.status(None)
    assert out["update_available"] is True and "Claude Desktop" in out["note"]


def test_status_distinguishes_denied_channel_from_absent_program(monkeypatch):
    import errno
    def denied(*a, **k):
        raise PermissionError(errno.EPERM, "synthetic IPC denial")
    monkeypatch.setattr(appctl, "send", denied)
    monkeypatch.setattr(appctl, "browser_status", lambda: {})
    out = appctl.status(check_latest=False)
    assert out["running"] is None and out["program"] is None
    assert "канал недоступен" in out["channel_error"]
    # No automatic spawn when IPC permission is unknown.
    with pytest.raises(PermissionError):
        appctl.start()
