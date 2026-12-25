"""Offline fake socket dispatch: no listener, subprocess, or real window."""
import json
from unittest.mock import Mock

import pytest

from courtmon.appctl import local_message, local_disconnected


class Socket:
    def __init__(self):
        self.props = {}
        self.writes = []
    def property(self,name):
        return self.props.get(name)
    def setProperty(self,name,value):
        self.props[name] = value
    def write(self,data):
        self.writes.append(data)
    def flush(self):
        pass


def window():
    w=Mock()
    w._hard_exit=False
    w.remote_command.return_value={"state":"fixture"}
    return w


@pytest.mark.parametrize("data", [
    b"quit", b"ping", b"quit invalid", b"prefixquit", b"ping quit",
    b"prefixping", b"{\"command\":\"quit\"}", b"show\x00quit",
    b"quit\x00", b"showquit", b" status", b"status\n", b"restartquit",
    b"update ping", b"unknown", b"", b"\xff", "status", bytearray(b"status"),
])
def test_commercial_invalid_command_never_calls_legacy_or_remote(data):
    w,c=window(),Socket()
    local_message(w,c,data,commercial_mode=True)
    assert c.property("got") is True
    assert "error" in json.loads(c.writes[0])
    assert not w._hard_exit
    w.quit_app.assert_not_called()
    w.successor_ready.assert_not_called()
    w.show_normal.assert_not_called()
    w.remote_command.assert_not_called()


@pytest.mark.parametrize("data",[b"status",b"update",b"restart"])
def test_commercial_exact_remote_dispatch_only(data):
    w,c=window(),Socket()
    local_message(w,c,data,commercial_mode=True)
    assert json.loads(c.writes[0])=={"state":"fixture"}
    w.remote_command.assert_called_once_with(data.decode("ascii"))
    w.quit_app.assert_not_called()
    w.successor_ready.assert_not_called()


def test_commercial_actual_version_command_remains_local_only(monkeypatch):
    from courtmon import build_config
    from courtmon.ui_main import MainWindow
    monkeypatch.setattr(build_config,"COMMERCIAL_BUILD",True)
    w=window()
    for data in (b"update",b"restart"):
        c=Socket()
        w.remote_command=lambda cmd: MainWindow.remote_command(w,cmd)
        local_message(w,c,data,commercial_mode=True)
        assert "error" in json.loads(c.writes[0])
    w.quit_app.assert_not_called()
    w.successor_ready.assert_not_called()


def test_commercial_show_once_and_disconnect_no_legacy():
    w,c=window(),Socket()
    local_message(w,c,b"show",commercial_mode=True)
    assert c.writes==[b"ok"]
    w.show_normal.assert_called_once()
    for fragment in (b"quit",b"ping",b"status",b"show"):
        local_message(w,c,fragment,commercial_mode=True)
    local_disconnected(w,c,commercial_mode=True)
    local_disconnected(w,Socket(),commercial_mode=True)
    assert c.writes==[b"ok"]
    w.show_normal.assert_called_once()
    w.quit_app.assert_not_called()
    w.successor_ready.assert_not_called()
    w.remote_command.assert_not_called()


def test_unknown_product_mode_fails_closed():
    for value in (None,0,1,"commercial"):
        w,c=window(),Socket()
        local_message(w,c,b"prefixquit",commercial_mode=value)
        assert "error" in json.loads(c.writes[0])
        assert not w._hard_exit
        w.quit_app.assert_not_called()
        w.successor_ready.assert_not_called()
        local_disconnected(w,Socket(),commercial_mode=value)
        w.show_normal.assert_not_called()


def test_commercial_errors_do_not_echo_exception_or_command():
    w,c=window(),Socket()
    w.remote_command.side_effect=RuntimeError("fixture-sensitive-details")
    local_message(w,c,b"status",commercial_mode=True)
    assert "error" in json.loads(c.writes[0])
    assert b"fixture-sensitive-details" not in c.writes[0]


def test_personal_legacy_explicit_behavior_unchanged():
    w,c=window(),Socket()
    local_message(w,c,b" quit legacy",commercial_mode=False)
    assert w._hard_exit and c.writes==[b"ok"]
    w.quit_app.assert_called_once()
    local_message(w,c,b"prefixping",commercial_mode=False)
    w.successor_ready.assert_called_once()
    local_message(w,c,b" status ",commercial_mode=False)
    w.remote_command.assert_called_once_with("status")
    local_message(w,c,b"show",commercial_mode=False)
    local_disconnected(w,c,commercial_mode=False)
    local_disconnected(w,Socket(),commercial_mode=False)
    assert w.show_normal.call_count==2
