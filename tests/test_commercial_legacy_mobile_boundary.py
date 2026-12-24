"""Synthetic direct legacy entry points: no listener, key, DB or network in C."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace
import pytest

from courtmon import license as LIC, mobile, wifi, wifi_snapshot


class NoData:
    def __getattribute__(self, _name):
        pytest.fail("Commercial legacy entry point must not access the database or payload")


def test_commercial_legacy_wifi_constructor_start_qr_denied_before_side_effects(monkeypatch):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    with pytest.raises(RuntimeError, match="устаревший|Устаревший"):
        wifi.WifiServer(NoData(), b"X"*32)
    # A directly obtained/stale object still cannot bind or disclose a QR.
    server = object.__new__(wifi.WifiServer)
    with pytest.raises(RuntimeError, match="устаревший|Устаревший"):
        server.start(enabled=True)
    with pytest.raises(RuntimeError, match="устаревший|Устаревший"):
        server.issue_qr()
    assert server.start(enabled=False) is False


def fake_handler(monkeypatch, commercial):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", commercial)
    events = []
    limiter = SimpleNamespace(failure=lambda _: events.append("failure"),
                              success=lambda _: events.append("success"))
    owner = SimpleNamespace(limiter=limiter, db_path="not-a-real-db")
    handler = SimpleNamespace(client_address=("192.0.2.1",12345), owner=owner,
                              _dispatch=lambda: events.append("dispatch"),
                              _send_error=lambda e: events.append(("error",e.status,e.code)))
    # Baseline would construct this synthetic DB, admit a paid operation,
    # then dispatch a broad legacy request. No real files or data.
    from courtmon import db as DB
    monkeypatch.setattr(DB, "Database", lambda _: (
        events.append("db") or SimpleNamespace(conn=SimpleNamespace(close=lambda: events.append("close")))))
    @contextmanager
    def paid(_db):
        events.append("paid")
        yield
    monkeypatch.setattr(LIC, "paid_operation", paid)
    return handler, events


def test_commercial_paid_handler_still_denies_all_legacy_routes(monkeypatch):
    handler, events = fake_handler(monkeypatch, True)
    wifi._Handler._run(handler)
    assert events == ["failure",("error",403,"commercial_legacy_disabled")]


def test_personal_handler_dispatch_remains_unchanged(monkeypatch):
    handler, events = fake_handler(monkeypatch, False)
    wifi._Handler._run(handler)
    assert events == ["dispatch","success"]


def test_commercial_wide_snapshot_export_and_commands_deny_before_reading(monkeypatch):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", True)
    assert wifi_snapshot.latest(NoData()) is None
    with pytest.raises(RuntimeError, match="устаревший|Устаревший"):
        mobile.build(NoData())
    result=mobile.run_command(NoData(),NoData(),svc=NoData())
    assert result[0]=="error" and "Устаревш" in result[1]


def test_personal_cached_snapshot_and_command_still_work(monkeypatch):
    monkeypatch.setattr(LIC, "COMMERCIAL_BUILD", False)
    db=SimpleNamespace(conn=sqlite3.connect(":memory:"))
    db.conn.row_factory=sqlite3.Row
    try:
        db.conn.execute("CREATE TABLE settings(key TEXT,value TEXT)")
        db.conn.execute("INSERT INTO settings VALUES ('sync_node','fixture')")
        db.conn.executescript(wifi_snapshot.SCHEMA)
        db.conn.execute("INSERT INTO wifi_snapshots VALUES (?,?,?,?,?,?,?)",
                        ("fixture",7,b"synthetic","0"*64,"1"*64,"fixture",0))
        db.conn.commit()
        value=wifi_snapshot.latest(db)
        assert value.payload==b"synthetic" and value.sequence==7
        assert wifi_snapshot.latest(db,after=7) is None
        calls=[]
        monkeypatch.setattr(mobile,"case_by_gid",lambda _db,gid: (7,) if gid=="fixture" else None)
        svc=SimpleNamespace(run_check=lambda ids,source: calls.append((ids,source)) or True)
        result=mobile.run_command(db,{"args":'{"case":"fixture"}',"kind":"check"},svc)
        assert result[0]=="done" and len(calls)==1 and calls[0][0]==[7]
    finally:
        db.conn.close()
