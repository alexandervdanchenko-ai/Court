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
    with pytest.raises(ValueError, match="Не повторяйте"):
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


def test_exact_service_ticket_ack_has_no_legacy_fallback_and_retires_web_owner(deferred):
    legacy = Mock()
    observed = []

    def queue(ticket, ids, source):
        # The Service counterpart must reserve the exact ticket before ACK.
        assert type(ticket) is object
        assert type(ids) is tuple
        observed.append((ticket, ids, source))
        epoch = srv.begin_web_exit_admission()
        assert not srv.web_exit_admission_drained(epoch)
        assert srv.cancel_web_exit_admission(epoch)
        return ticket

    srv = web.WebServer(SimpleNamespace(queue_web_check=queue, web_check=SimpleNamespace(emit=legacy),
                                       busy=lambda: False))
    assert srv.run_check([7], "synthetic")
    assert len(observed) == 1 and observed[0][1:] == ((7,), "synthetic")
    legacy.assert_not_called()
    epoch = srv.begin_web_exit_admission()
    # Only scoped Web is drained; the recipient is responsible for Service.
    assert srv.web_exit_admission_drained(epoch)
    assert srv.cancel_web_exit_admission(epoch)


def test_service_explicit_pre_dispatch_refusal_is_retryable_and_not_accepted(deferred):
    legacy = Mock()
    queue = Mock(return_value=False)
    srv = web.WebServer(SimpleNamespace(queue_web_check=queue, web_check=SimpleNamespace(emit=legacy),
                                       busy=lambda: False))
    assert not srv.run_check([7])
    epoch = srv.begin_web_exit_admission()
    assert srv.web_exit_admission_drained(epoch)
    assert srv.cancel_web_exit_admission(epoch)
    assert not srv.run_check([7])
    assert queue.call_count == 2
    assert queue.call_args_list[0].args[0] is not queue.call_args_list[1].args[0]
    legacy.assert_not_called()


class EqualButNotIdentical:
    def __eq__(self, _):
        return True


@pytest.mark.parametrize("reply", [True, None, 0, "OK", object(), EqualButNotIdentical()])
def test_wrong_ack_retains_one_owner_and_blocks_repeat_and_legacy(deferred, reply):
    legacy = Mock()
    queue = Mock(return_value=reply)
    svc = SimpleNamespace(queue_web_check=queue, web_check=SimpleNamespace(emit=legacy),
                          busy=lambda: False)
    srv = web.WebServer(svc)
    with pytest.raises(ValueError, match="Не повторяйте") as exc:
        srv.run_check([7])
    assert str(exc.value) == web._WEB_TRANSFER_UNCERTAIN
    with pytest.raises(ValueError, match="Не повторяйте"):
        srv.run_check([7])
    assert queue.call_count == 1
    # Loss of the upgraded method cannot fall back after ambiguous ownership.
    del svc.queue_web_check
    with pytest.raises(ValueError, match="Не повторяйте"):
        srv.run_check([7])
    legacy.assert_not_called()
    epoch = srv.begin_web_exit_admission()
    assert not srv.web_exit_admission_drained(epoch)
    assert srv.cancel_web_exit_admission(epoch)
    assert not srv.web_exit_admission_drained(srv.begin_web_exit_admission())


def test_ambiguous_exception_never_exposes_ticket_or_repeats(deferred):
    legacy = Mock()
    queue = Mock(side_effect=RuntimeError("host-private diagnostics"))
    srv = web.WebServer(SimpleNamespace(queue_web_check=queue, web_check=SimpleNamespace(emit=legacy),
                                       busy=lambda: False))
    with pytest.raises(ValueError, match="Не повторяйте") as exc:
        srv.run_check([7])
    assert "host-private" not in str(exc.value)
    with pytest.raises(ValueError):
        srv.run_check([7])
    queue.assert_called_once()
    legacy.assert_not_called()


def test_legacy_dispatch_cannot_start_from_existing_connection_during_freeze(deferred):
    emit = Mock()
    srv = web.WebServer(SimpleNamespace(web_check=SimpleNamespace(emit=emit), busy=lambda: False))
    results = []
    assert srv._admission.start_thread("request", lambda: results.append(srv.run_check([7])), "request",
                                       inherit=False)
    epoch = srv.begin_web_exit_admission()
    deferred.run_next()
    assert results == [False]
    emit.assert_not_called()
    assert srv.web_exit_admission_drained(epoch)


def test_api_acceptance_wording_does_not_claim_worker_started(deferred):
    srv = web.WebServer(SimpleNamespace(queue_web_check=lambda ticket, ids, source: ticket,
                                       busy=lambda: False))
    db = SimpleNamespace(cases=lambda: [{"id": 7, "monitored": 1}])
    reply = web.a_check(srv, db, {})
    assert reply["ok"] and "передан на обработку" in reply["note"]
    assert "Запущена проверка" not in reply["note"]
    assert set(reply) == {"ok", "note"}


def test_pre_dispatch_refusal_http_message_does_not_query_service_db(deferred):
    legacy_reason = Mock(side_effect=AssertionError("service DB query"))
    srv = web.WebServer(SimpleNamespace(queue_web_check=Mock(return_value=False), busy=lambda: False,
                                       check_refusal_text=legacy_reason))
    db = SimpleNamespace(cases=lambda: [{"id": 7, "monitored": 1}])
    with pytest.raises(ValueError, match="не принята службой"):
        web.a_check(srv, db, {})
    legacy_reason.assert_not_called()
