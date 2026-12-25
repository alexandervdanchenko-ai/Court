"""Isolated Web admission contract. No listener bind, real worker or DB."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from courtmon import web


class DeferredThread:
    pending = []
    def __init__(self, *, target, daemon, name):
        assert daemon is True
        self.target = target
        self.name = name
    def start(self):
        self.pending.append(self)
    def is_alive(self):
        return True

    @classmethod
    def run_next(cls):
        cls.pending.pop(0).target()


@pytest.fixture
def deferred(monkeypatch):
    DeferredThread.pending = []
    monkeypatch.setattr(web._test_scope, "deny_unverified_external_operation", lambda: None)
    monkeypatch.setattr(web.threading, "Thread", DeferredThread)
    monkeypatch.setattr(web, "_db", Mock(side_effect=AssertionError("real DB")))
    monkeypatch.setattr(web.subprocess, "Popen", Mock(side_effect=AssertionError("process")))
    yield DeferredThread
    assert not DeferredThread.pending


def test_reversible_epoch_rejects_unrelated_new_work_and_preserves_owned_child(deferred):
    gate = web._WebAdmission()
    calls = []

    def admitted():
        calls.append("parent")
        assert gate.start_thread("child", lambda: calls.append("child"), "child")

    assert gate.start_thread("parent", admitted, "parent")
    epoch = gate.freeze()
    assert epoch is not None
    assert gate.freeze() is None
    assert not gate.drained(epoch)
    assert not gate.start_thread("unrelated", lambda: pytest.fail("unrelated"), "unrelated")
    deferred.run_next()
    assert calls == ["parent"]
    assert not gate.drained(epoch)
    deferred.run_next()
    assert calls == ["parent", "child"]
    assert gate.drained(epoch)
    assert not gate.cancel(object())
    assert gate.drained(epoch)
    assert gate.cancel(epoch)
    assert not gate.drained(epoch)
    assert gate.start_thread("new", lambda: calls.append("new"), "new")
    deferred.run_next()
    assert calls[-1] == "new"


def test_actual_connection_admission_precedes_entire_handler_and_keepalive(deferred):
    gate = web._WebAdmission()
    # Do NOT invoke socketserver constructor: tests use only dispatch method.
    srv = object.__new__(web._OwnedHTTPServer)
    srv._admission = gate
    request = object()
    addr = ("synthetic", 0)
    calls = []
    srv.process_request_thread = lambda *a: calls.append(a)
    srv.shutdown_request = Mock()

    srv.process_request(request, addr)
    epoch = gate.freeze()
    assert not gate.drained(epoch)  # worker has not even started
    srv.process_request(object(), addr)
    srv.shutdown_request.assert_called_once()
    assert calls == []
    deferred.run_next()
    assert calls == [(request, addr)]
    assert gate.drained(epoch)
    assert gate.cancel(epoch)


def test_failed_worker_start_never_certifies_drain(deferred, monkeypatch):
    gate = web._WebAdmission()
    class UnknownStart(DeferredThread):
        def start(self):
            raise RuntimeError("could have started")
    monkeypatch.setattr(web.threading, "Thread", UnknownStart)
    with pytest.raises(RuntimeError, match="could have started"):
        gate.start_thread("work", lambda: None, "work")
    epoch = gate.freeze()
    assert not gate.drained(epoch)
    assert gate.cancel(epoch)
    assert not gate.drained(gate.freeze())


def test_pending_listener_blocks_before_any_bind_and_frozen_start_denied(deferred, monkeypatch):
    srv = web.WebServer()
    server_constructor = Mock(side_effect=AssertionError("listener bind"))
    monkeypatch.setattr(web, "_OwnedHTTPServer", server_constructor)
    c = {"port": 8912, "lan": True, "tunnel": False}
    srv.start(c)
    assert srv.httpd is None
    epoch = srv.begin_web_exit_admission()
    assert not srv.web_exit_admission_drained(epoch)
    original_gen = srv._gen
    with pytest.raises(RuntimeError):
        srv.start(c)
    assert srv._gen == original_gen
    # Invalidate startup as existing stop() generation would, without closing
    # anything or invoking the worker's socket constructor.
    srv._gen += 1
    deferred.run_next()
    server_constructor.assert_not_called()
    assert srv.web_exit_admission_drained(epoch)
    assert srv.cancel_web_exit_admission(epoch)


def test_qt_handoff_is_unresolved_after_emit_and_remains_so_after_cancel(deferred):
    svc = SimpleNamespace(web_check=SimpleNamespace(emit=Mock()), busy=lambda: False)
    srv = web.WebServer(svc)
    assert srv.run_check([1], "synthetic")
    svc.web_check.emit.assert_called_once_with([1], "synthetic")
    epoch = srv.begin_web_exit_admission()
    assert not srv.web_exit_admission_drained(epoch)
    assert not srv.run_check([2], "synthetic")
    svc.web_check.emit.assert_called_once_with([1], "synthetic")
    assert srv.cancel_web_exit_admission(epoch)
    # No Service acknowledgement API currently exists; cancel must not erase it.
    assert not srv.web_exit_admission_drained(srv.begin_web_exit_admission())


def test_failed_emit_retains_unknown_handoff(deferred):
    svc = SimpleNamespace(web_check=SimpleNamespace(emit=Mock(side_effect=RuntimeError("ambiguous"))),
                          busy=lambda: False)
    srv = web.WebServer(svc)
    with pytest.raises(RuntimeError, match="ambiguous"):
        srv.run_check([1])
    assert not srv.web_exit_admission_drained(srv.begin_web_exit_admission())


def test_frozen_child_add_and_fallback_check_denied_before_worker_or_db(deferred):
    srv = web.WebServer()
    epoch = srv.begin_web_exit_admission()
    assert srv.web_exit_admission_drained(epoch)
    assert not srv.run_check([1])
    with pytest.raises(ValueError):
        web.a_add_case(srv, None, {"url": "https://example.invalid/case"})
    assert srv.web_exit_admission_drained(epoch)
    web._db.assert_not_called()
    assert not deferred.pending
    assert srv.cancel_web_exit_admission(epoch)


def test_real_detached_add_and_local_check_owners_until_terminal_callback(deferred, monkeypatch):
    from courtmon import batch, bot
    srv = web.WebServer()
    fake_db = SimpleNamespace(add_change=Mock())
    monkeypatch.setattr(web, "_db", lambda: fake_db)
    monkeypatch.setattr(batch, "add_many", lambda *a: [(0, 0, 0, "", 1)])
    monkeypatch.setattr(batch, "summary", lambda *a: "synthetic")
    fake_check = Mock()
    monkeypatch.setattr(bot, "run_checks", fake_check)

    assert web.a_add_case(srv, None, {"url": "https://example.invalid/case"})["ok"]
    assert srv.run_check([1])
    epoch = srv.begin_web_exit_admission()
    assert not srv.web_exit_admission_drained(epoch)
    deferred.run_next()
    fake_db.add_change.assert_called_once()
    assert not srv.web_exit_admission_drained(epoch)
    deferred.run_next()
    fake_check.assert_called_once_with([1], workers=3)
    assert srv.web_exit_admission_drained(epoch)


def test_legacy_tunnel_unknown_fails_closed_even_after_worker_references_clear(deferred, monkeypatch):
    srv = web.WebServer()
    monkeypatch.setattr(srv.tunnel, "_run", lambda: None)
    monkeypatch.setattr(srv.tunnel, "_watchdog", lambda: None)
    srv.tunnel.start()
    epoch = srv.begin_web_exit_admission()
    assert not srv.web_exit_admission_drained(epoch)
    deferred.run_next()
    deferred.run_next()
    srv.tunnel._thread = srv.tunnel._watch = None
    assert not srv.web_exit_admission_drained(epoch)
    assert srv.cancel_web_exit_admission(epoch)
