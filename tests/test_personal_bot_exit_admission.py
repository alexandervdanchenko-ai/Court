"""Synthetic bot admission/ownership; no real Telegram, court, token or DB."""
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from courtmon import bot as B
from courtmon.tg_api import TgError


class Conn:
    def __init__(self):
        self.owner=threading.get_ident()
        self.closed=False
        self.in_transaction=False
    def close(self):
        assert self.owner==threading.get_ident()
        self.closed=True


def make(monkeypatch):
    api=Mock()
    api.me.return_value={"username":"fixture"}
    dbs=[]
    def db(_):
        item=SimpleNamespace(conn=Conn())
        dbs.append(item)
        return item
    monkeypatch.setattr(B,"TgApi",lambda *_:api)
    monkeypatch.setattr(B,"Database",db)
    monkeypatch.setattr(B,"db_path",lambda:"synthetic")
    monkeypatch.setattr(B,"log",lambda *_:None)
    b=B.Bot("fixture-no-token")
    b.status_text=lambda:"fixture"
    return b,api,dbs


def until(predicate):
    end=time.monotonic()+3
    while not predicate() and time.monotonic()<end:
        time.sleep(0.005)
    assert predicate()


def test_stop_after_returned_poll_never_dispatches_or_acknowledges(monkeypatch):
    b,api,dbs=make(monkeypatch)
    def updates(offset,timeout):
        assert offset is None
        b.stop()
        return [{"update_id":10},{"update_id":11}]
    api.updates.side_effect=updates
    b.handle=Mock()
    b.start()
    until(b.stopped)
    b.handle.assert_not_called()
    assert api.updates.call_count==1 and all(db.conn.closed for db in dbs)
    assert not b.resume_admission()


def test_pause_between_updates_resumes_same_poller_and_exact_offset(monkeypatch):
    b,api,dbs=make(monkeypatch)
    seen, offsets=[],[]
    def updates(offset,timeout):
        offsets.append(offset)
        if len(offsets)==1:
            return [{"update_id":10},{"update_id":11}]
        b.stop()
        return [{"update_id":12}]
    def handle(u):
        seen.append(u["update_id"])
        if seen==[10]:
            assert b.pause_admission()
    api.updates.side_effect=updates
    b.handle=handle
    b.start()
    try:
        until(b.activity_drained)
        thread=b.thread
        assert seen==[10] and offsets==[None]
        assert not b.stopped() and thread.is_alive()
        assert b.resume_admission()
        until(b.stopped)
        assert b.thread is thread and seen==[10,11] and offsets==[None,12]
        assert all(db.conn.closed for db in dbs)
    finally:
        b.stop()
        b.thread.join(3)


def test_pause_during_poll_waits_for_return_no_new_external_call(monkeypatch):
    b,api,dbs=make(monkeypatch)
    entered,release=threading.Event(),threading.Event()
    def updates(offset,timeout):
        entered.set()
        assert release.wait(3)
        return [{"update_id":1}]
    api.updates.side_effect=updates
    b.handle=Mock()
    b.start()
    try:
        assert entered.wait(3) and b.pause_admission()
        assert not b.activity_drained()
        release.set()
        until(b.activity_drained)
        b.handle.assert_not_called()
        assert api.updates.call_count==1 and not b.stopped()
        b.stop()
        until(b.stopped)
        assert all(db.conn.closed for db in dbs)
    finally:
        release.set()
        b.stop()
        b.thread.join(3)


def test_paused_start_and_terminal_restart_do_not_contact_provider(monkeypatch):
    b,api,_=make(monkeypatch)
    assert b.pause_admission()
    with pytest.raises(TgError):
        b.start()
    assert api.mock_calls==[]
    b.stop()
    assert b.stopped() and not b.resume_admission()
    with pytest.raises(TgError):
        b.start()
    assert api.mock_calls==[]


def test_child_admission_reserved_before_ack_and_actual_completion(monkeypatch):
    b,api,_=make(monkeypatch)
    entered,release=threading.Event(),threading.Event()
    def work():
        entered.set()
        assert release.wait(3)
        api.send("fixture","admitted operation completed")
    try:
        assert b._launch_child(work,lambda:api.send("fixture","admitted"))
        assert entered.wait(3) and b.pause_admission()
        assert not b.activity_drained()
        count=api.send.call_count
        b.send_report(1,1)
        b.run_check(1,[1])
        b.add_batch(1,[])
        assert api.send.call_count==count and not b.lock.locked()
        release.set()
        until(b.activity_drained)
        assert api.send.call_count==count+1
        assert b.resume_admission()
        assert b._launch_child(lambda:None)
        b.stop()
        until(b.stopped)
    finally:
        release.set()
        b.stop()


def test_failed_ack_releases_ticket_and_check_lock(monkeypatch):
    b,api,_=make(monkeypatch)
    api.send.side_effect=RuntimeError("fixture")
    with pytest.raises(RuntimeError):
        b.run_check(1,[1])
    assert not b.lock.locked() and b.pause_admission()
    assert b.activity_drained()
    b.stop()
    assert b.stopped()


def test_child_database_close_uncertain_is_not_reported_drained(monkeypatch):
    b,api,_=make(monkeypatch)
    owner=[]
    def work():
        conn=Conn()
        conn.in_transaction=True
        b._close_worker_db(SimpleNamespace(conn=conn))
        owner.append(conn.closed)
    assert b._launch_child(work)
    b.stop()
    until(lambda: owner==[True])
    assert not b.activity_drained() and not b.stopped() and not b.resume_admission()


def test_active_bot_rejects_duplicate_start(monkeypatch):
    b,api,_=make(monkeypatch)
    entered,release=threading.Event(),threading.Event()
    def updates(offset,timeout):
        entered.set()
        release.wait(3)
        return []
    api.updates.side_effect=updates
    b.start()
    try:
        assert entered.wait(3)
        with pytest.raises(TgError):
            b.start()
        assert api.me.call_count==1 and api.delete_webhook.call_count==1
    finally:
        b.stop()
        release.set()
        b.thread.join(3)
    assert b.stopped()


def test_bot_owned_group_connections_close_inside_worker(monkeypatch):
    b,api,dbs=make(monkeypatch)
    monkeypatch.setattr(B.sudrf,"Session",lambda:object())
    assert B.run_checks([],close_db=b._close_worker_db)["checked"]==0
    assert B._check_group([],close_db=b._close_worker_db)["checked"]==0
    assert len(dbs)==2 and all(db.conn.closed for db in dbs)
    b.stop()
    assert b.stopped()
