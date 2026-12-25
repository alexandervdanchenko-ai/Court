"""Synthetic lifecycle tests: no socket or real listener, no user database."""
from contextlib import contextmanager
import threading
from unittest.mock import patch

from unittest import TestCase

from courtmon import personal_lan as L


def owner_server():
    @contextmanager
    def guard():
        yield "synthetic-binding", 2_000_000_000, 2_000_000_000
    return L.PersonalLanServer("not-a-real-database", guard,
                               host="192.168.10.11", now=lambda: 1_800_000_000)


def claim(server):
    owner, outer=object(),threading.Event()
    token=server.claim_exit_admission(owner,outer)
    assert type(token) is object
    return owner,token,outer


def ready(server, proof):
    assert server.prepare_exit_resume(*proof)
    assert server.stage_exit_resume(*proof)
    assert server.staged_exit_resume_ready(*proof)
    return proof


def resume(server, proof):
    ready(server,proof)
    proof[2].set()
    assert server.release_exit_resume(*proof)


class FakeSocket:
    def settimeout(self, seconds):pass
    def do_handshake(self):pass


class FakeContext:
    def wrap_socket(self, request, **kwargs):return request


def transport(server):
    t=L._Server.__new__(L._Server)  # bypass actual socket constructor
    t.owner=server
    t.context=FakeContext()
    t.slots=threading.BoundedSemaphore(L.MAX_ACTIVE_REQUESTS)
    t.clients=set()
    t.client_lock=threading.Lock()
    t.request_tickets={}
    t.shutdown_request=lambda request:None
    t.finish_request=lambda request,address:None
    return t


def test_exact_owner_token_reversible_stage_no_early_admit():
    s=owner_server()
    p=claim(s)
    assert s.claim_exit_admission(p[0],p[2]) is p[1]
    assert s.claim_exit_admission(object(),p[2]) is None
    assert s.claim_exit_admission(p[0],threading.Event()) is None
    assert not s.exit_local_quiescent(object(),p[1],p[2])
    assert s.exit_local_quiescent(*p)
    ready(s,p)
    assert not s.release_exit_resume(*p)
    assert s._admit_exit_operation() is None
    p[2].set()
    assert s._admit_exit_operation() is None
    assert s.release_exit_resume(*p)
    assert s.claim_exit_admission(p[0],p[2]) is None
    p[2].clear()
    assert s.claim_exit_admission(p[0],p[2]) is None
    assert not s.release_exit_resume(*p)
    assert s._admit_exit_operation() is not None


def test_pending_operation_and_foreign_resume():
    s=owner_server()
    old=s._admit_exit_operation()
    p=claim(s)
    assert not s.exit_local_quiescent(*p)
    assert not s.prepare_exit_resume(*p)
    s._finish_exit_operation(old)
    assert s.exit_local_quiescent(*p)
    assert not s.prepare_exit_resume(p[0],object(),p[2])
    resume(s,p)


def test_late_start_qr_and_dispatch_never_touch_guard():
    s=owner_server()
    def forbidden(*args,**kwargs):raise AssertionError("real operation entered")
    s.guard=forbidden
    p=claim(s)
    with TestCase().assertRaises(L.LanError):s.start()
    with TestCase().assertRaises(L.LanError):s.issue_qr()
    sent=[]
    s._dispatch("GET","/any","not-a-token","",lambda st,b:sent.append((st,b)))
    assert sent==[(503,b'{}')]
    assert s.exit_local_quiescent(*p)


def test_revocation_remains_effective_and_invalidates_stage():
    s=owner_server()
    s._http=object()
    s._binding="synthetic-binding"
    s._origin="https://192.168.10.11:12345"
    s._node="p-fixture"
    s._pin="fixture"
    # Synthetic key/invite only, never persisted or printed.
    issued=s.issue_qr()
    assert issued.expires_at>0 and len(s._devices)==1
    p=claim(s)
    ready(s,p)
    assert s.revoke()==1
    assert not s._devices and s.exit_local_quiescent(*p)
    # A previous readiness is not valid after revocation.
    assert not s.staged_exit_resume_ready(*p)
    resume(s,p)
    assert not s._devices


def test_security_stop_legacy_cleanup_does_not_certify_exit():
    s=owner_server()
    class FakeHttp:
        def close_clients(self):pass
        def shutdown(self):pass
        def server_close(self):pass
    s._http=FakeHttp()
    s._devices["synthetic"]=object()
    p=claim(s)
    before=s._http
    with TestCase().assertRaises(L.LanError):s.stop()
    assert s._stop.is_set() and not s._devices
    assert s._http is before and s.exit_local_quiescent(*p)
    resume(s,p)
    assert s._stop.is_set() and not s._devices and s._http is before


def test_transport_ticket_lasts_through_fake_response_and_cleanup():
    s=owner_server()
    t=transport(s)
    req=FakeSocket();addr=("192.168.10.12",0)
    seen=[]
    with patch.object(L.ThreadingHTTPServer,"process_request",lambda *_:None):
        t.process_request(req,addr)
    p=claim(s)
    assert req in t.request_tickets and not s.exit_local_quiescent(*p)
    t.finish_request=lambda *args:seen.append(("response",s.exit_local_quiescent(*p)))
    t.shutdown_request=lambda *args:seen.append(("cleanup",s.exit_local_quiescent(*p)))
    t.process_request_thread(req,addr)
    assert seen==[("response",False),("cleanup",False)]
    assert not t.clients and not t.request_tickets
    assert s.exit_local_quiescent(*p)
    resume(s,p)


def test_late_transport_rejected_before_thread_tls_or_guard():
    s=owner_server()
    t=transport(s)
    p=claim(s)
    closed=[]
    t.shutdown_request=lambda request:closed.append(request)
    req=FakeSocket()
    with patch.object(L.ThreadingHTTPServer,"process_request",side_effect=AssertionError("spawned")):
        t.process_request(req,("192.168.10.12",0))
    assert closed==[req] and not t.clients and not t.request_tickets
    assert s.exit_local_quiescent(*p)


def test_unknown_launch_is_sticky_and_never_certifies_drained():
    s=owner_server();t=transport(s);req=FakeSocket()
    with patch.object(L.ThreadingHTTPServer,"process_request",side_effect=RuntimeError("unknown startup")):
        with TestCase().assertRaises(RuntimeError):t.process_request(req,("192.168.10.12",0))
    p=claim(s)
    assert not s.exit_local_quiescent(*p)
    # Even if the worker later appears and finishes, don't guess away uncertainty.
    t.process_request_thread(req,("192.168.10.12",0))
    assert not s.exit_local_quiescent(*p) and not s.prepare_exit_resume(*p)


def test_cleanup_failure_keeps_ticket_and_unknown():
    s=owner_server();t=transport(s);req=FakeSocket()
    with patch.object(L.ThreadingHTTPServer,"process_request",lambda *_:None):
        t.process_request(req,("192.168.10.12",0))
    p=claim(s)
    t.shutdown_request=lambda *_:(_ for _ in ()).throw(OSError("fixture cleanup failed"))
    with TestCase().assertRaises(OSError):t.process_request_thread(req,("192.168.10.12",0))
    assert req in t.request_tickets and not s.exit_local_quiescent(*p)
    assert not s.prepare_exit_resume(*p)


def test_observed_premature_outer_open_never_recovers_by_clearing_event():
    s=owner_server();p=claim(s)
    p[2].set()
    assert not s.release_exit_resume(*p)
    p[2].clear()
    assert not s.exit_local_quiescent(*p)
    assert not s.prepare_exit_resume(*p)
    assert s._admit_exit_operation() is None


def test_late_refusal_cleanup_failure_is_sticky():
    s=owner_server();t=transport(s);p=claim(s)
    t.shutdown_request=lambda *_:(_ for _ in ()).throw(OSError("fixture"))
    with TestCase().assertRaises(OSError):t.process_request(FakeSocket(),("192.168.10.12",0))
    assert not s.exit_local_quiescent(*p)
