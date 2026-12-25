"""Synthetic terminal ownership fixture. No sockets, real listener, or data."""
from contextlib import contextmanager
import threading
from unittest import TestCase

from courtmon import personal_lan as L


class FakeSocket:
    def __init__(self):self.closed=False
    def fileno(self):return -1 if self.closed else 99


class FakeListener:
    def __init__(self, *, block_shutdown=False, fail_close=False, premature_shutdown=False):
        self.socket=FakeSocket()
        self.client_lock=threading.Lock()
        self.clients=set(); self.request_tickets={}
        self.stop_loop=threading.Event()
        self.serving=threading.Event()
        self.shutdown_entered=threading.Event()
        self.unblock=threading.Event()
        if not block_shutdown:self.unblock.set()
        self.fail_close=fail_close
        self.premature_shutdown=premature_shutdown
        self.shutdown_calls=0;self.close_calls=0;self.abort_clients=0

    def serve_forever(self, **kwargs):
        self.serving.set()
        self.stop_loop.wait(10)

    def shutdown(self):
        self.shutdown_calls+=1
        self.shutdown_entered.set()
        assert self.unblock.wait(5)
        if not self.premature_shutdown:self.stop_loop.set()

    def server_close(self):
        self.close_calls+=1
        if not self.fail_close:self.socket.closed=True

    def close_clients(self):
        self.abort_clients+=1


def make_owner():
    @contextmanager
    def guard():
        yield "synthetic-binding",2_000_000_000,2_000_000_000
    return L.PersonalLanServer("no-real-database",guard,host="192.168.10.11",
                               now=lambda:1_800_000_000)


def attach(s, fake, *, broken_finished=False):
    entered,finished=threading.Event(),threading.Event()
    s._http=fake
    s._serve_entered=entered;s._serve_finished=finished
    if broken_finished:
        def run():
            entered.set();fake.serve_forever()
        worker=threading.Thread(target=run,daemon=True)
    else:
        worker=threading.Thread(target=s._serve_owned,args=(fake,entered,finished),daemon=True)
    s._thread=worker;worker.start()
    assert fake.serving.wait(3)
    return worker


def proof(s):
    owner,outer=object(),threading.Event()
    token=s.claim_exit_admission(owner,outer)
    assert type(token) is object
    return owner,token,outer


def seal(s,p):
    t=s.begin_exit_terminal(*p)
    assert type(t) is object
    return p+(t,)


def worker_call(fn,*args):
    out=[]
    t=threading.Thread(target=lambda:out.append(fn(*args)),daemon=True)
    t.start()
    return t,out


def finish(t,out):
    t.join(5)
    assert not t.is_alive() and len(out)==1
    return out[0]


def cleanup(fake,thread):
    fake.unblock.set();fake.stop_loop.set();thread.join(3)
    assert not thread.is_alive()


def test_terminal_exact_seal_worker_only_and_no_readmit():
    s=make_owner();fake=FakeListener();thread=attach(s,fake)
    try:
        p=proof(s)
        assert s.exit_local_quiescent(*p)
        assert s.begin_exit_terminal(object(),p[1],p[2]) is None
        a=seal(s,p)
        assert not s.exit_local_quiescent(*p)
        assert not s.prepare_exit_resume(*p)
        assert s.begin_exit_terminal(*p) is None
        assert not s.complete_exit_terminal(*a)  # owner GUI-thread analogue, no shutdown
        assert fake.shutdown_calls==0
        assert not s.exit_terminal_ready(*a)
        assert finish(*worker_call(s.complete_exit_terminal,*a))
        assert not thread.is_alive()
        assert s.exit_terminal_ready(*a)
        assert s._http is None and s._thread is None
        assert fake.socket.fileno()==-1 and fake.abort_clients==0
        assert fake.shutdown_calls==fake.close_calls==1
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        assert not s.release_exit_resume(*p)
        assert s._admit_exit_operation() is None
    finally:cleanup(fake,thread)


def test_no_listener_terminal_can_certify_only_via_worker():
    s=make_owner();p=proof(s);a=seal(s,p)
    assert not s.exit_terminal_ready(*a)
    assert finish(*worker_call(s.complete_exit_terminal,*a))
    assert s.exit_terminal_ready(*a)


def test_timeout_while_shutdown_blocked_keeps_refs_and_rejects_late_ack():
    s=make_owner();fake=FakeListener(block_shutdown=True);thread=attach(s,fake)
    try:
        p=proof(s);a=seal(s,p)
        worker,out=worker_call(s.complete_exit_terminal,*a)
        assert fake.shutdown_entered.wait(3)
        assert s._http is fake and s._thread is thread
        assert s.observe_exit_terminal_timeout(*a)
        assert not s.exit_terminal_ready(*a)
        assert not s.begin_exit_terminal(*p)
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        fake.unblock.set()
        assert finish(worker,out) is False
        assert s._http is fake and s._thread is thread
        assert not s.exit_terminal_ready(*a) and not s.prepare_exit_resume(*p)
        assert fake.shutdown_calls==1 and fake.close_calls==0
    finally:cleanup(fake,thread)


def test_failed_socket_close_keeps_refs_and_blocks_retry():
    s=make_owner();fake=FakeListener(fail_close=True);thread=attach(s,fake)
    try:
        a=seal(s,proof(s))
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        assert s._http is fake and s._thread is thread
        assert not s.exit_terminal_ready(*a)
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        assert fake.close_calls==1
    finally:cleanup(fake,thread)


def test_unconfirmed_serve_thread_finish_blocks_proof():
    s=make_owner();fake=FakeListener();thread=attach(s,fake,broken_finished=True)
    try:
        a=seal(s,proof(s))
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        assert s._http is fake and s._thread is thread
        assert not s.exit_terminal_ready(*a)
    finally:cleanup(fake,thread)


def test_late_unknown_client_registry_never_forces_close():
    s=make_owner();fake=FakeListener();thread=attach(s,fake)
    try:
        a=seal(s,proof(s))
        fake.clients.add(object())  # simulate unproven transport ownership
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        assert s._http is fake and s._thread is thread
        assert fake.shutdown_calls==fake.close_calls==fake.abort_clients==0
        assert not s.exit_terminal_ready(*a)
    finally:cleanup(fake,thread)


def test_security_stop_during_seal_revokes_but_does_not_replace_owner():
    s=make_owner();fake=FakeListener();thread=attach(s,fake)
    try:
        s._devices["synthetic"]=object()
        p=proof(s);a=seal(s,p)
        assert not s._devices and s._stop.is_set()
        with TestCase().assertRaises(L.LanError):s.stop()
        assert s._http is fake and s._thread is thread
        assert fake.shutdown_calls==fake.close_calls==fake.abort_clients==0
        assert s.revoke()==0
        assert not s.prepare_exit_resume(*p)
        assert finish(*worker_call(s.complete_exit_terminal,*a))
        assert s.exit_terminal_ready(*a) and not s._devices
    finally:cleanup(fake,thread)


def test_legacy_stop_timeout_keeps_refs_refuses_second_cleanup():
    s=make_owner();fake=FakeListener(premature_shutdown=True);thread=attach(s,fake)
    try:
        with TestCase().assertRaises(L.LanError):s.stop()  # fake thread doesn't finish within bounded join
        assert s._http is fake and s._thread is thread
        assert s._stop.is_set()
        with TestCase().assertRaises(L.LanError):s.stop()
        assert fake.shutdown_calls==1
        p=proof(s)
        assert not s.exit_local_quiescent(*p)
        assert s.begin_exit_terminal(*p) is None
    finally:cleanup(fake,thread)


def test_outer_open_after_seal_cannot_be_cancelled():
    s=make_owner();fake=FakeListener();thread=attach(s,fake)
    try:
        p=proof(s);a=seal(s,p)
        p[2].set()
        assert not s.exit_terminal_ready(*a)
        assert not finish(*worker_call(s.complete_exit_terminal,*a))
        p[2].clear()
        assert not s.exit_terminal_ready(*a)
        assert not s.prepare_exit_resume(*p)
        assert s._http is fake and s._thread is thread
        assert fake.shutdown_calls==0
    finally:cleanup(fake,thread)


def test_frozen_stop_does_not_wait_for_admitted_snapshot_lock():
    s=make_owner();entered=threading.Event();release=threading.Event()
    s._devices["synthetic"]=object()
    s._http=object()
    ticket=s._admit_exit_operation()
    def hold():
        with s._lock:
            entered.set()
            assert release.wait(5)
        s._finish_exit_operation(ticket)
    t=threading.Thread(target=hold,daemon=True);t.start()
    assert entered.wait(3)
    try:
        p=proof(s)
        with TestCase().assertRaises(L.LanError):s.stop()
        assert s._stop.is_set() and t.is_alive() and not s.exit_local_quiescent(*p)
    finally:
        release.set();t.join(3)
    assert not t.is_alive()
    assert s.prepare_exit_resume(*p)
    assert s.stage_exit_resume(*p)
    assert s.staged_exit_resume_ready(*p)
    p[2].set()
    assert s.release_exit_resume(*p)
    assert s._stop.is_set()
    with TestCase().assertRaises(L.LanError):s.issue_qr()


def test_explicit_legacy_failed_socket_close_retains_owner():
    s=make_owner();fake=FakeListener(fail_close=True);thread=attach(s,fake)
    try:
        with TestCase().assertRaises(L.LanError):s.stop()
        assert s._http is fake and s._thread is thread and fake.close_calls==1
        assert s._stop.is_set()
        with TestCase().assertRaises(L.LanError):s.stop()
        assert fake.close_calls==1
    finally:cleanup(fake,thread)
