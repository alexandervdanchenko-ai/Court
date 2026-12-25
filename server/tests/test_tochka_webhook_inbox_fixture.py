"""Direct synthetic WSGI + SQLite restart/concurrency tests, no network."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from admincenter.tochka_webhook_fixture import FixtureConfig, FixtureReadback
from admincenter.tochka_webhook_inbox_fixture import (
    DurableFixtureInbox, DurableFixtureWebhook, InboxError, DB_NAME, DIR_PREFIX,
    LEASE, POLL_INTERVAL, MIN_REPLAY_DELAY, MAX_ATTEMPTS,
)
# Reuse exact be9042f synthetic RSA/data fixture, not a live fixture.
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_tochka_webhook_fixture import WebhookFixtureTests as Previous
from admincenter.tochka_webhook_fixture import PATH

class InboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Previous.setUpClass()
    def setUp(self):
        self.prev=Previous()
        self.prev.setUp()
        # The caller runs in a dedicated temporary test root. Never a real DB.
        self.temp_parent=Path(tempfile.gettempdir()).resolve(strict=True)
        self.tmp=Path(tempfile.mkdtemp(prefix=DIR_PREFIX,dir=self.temp_parent)).resolve(strict=True)
        self.addCleanup(self.cleanup_fixture)
        self.path=self.tmp/DB_NAME
        self.expected=self.prev.expected
        self.inbox=DurableFixtureInbox.create(self.path,self.expected,100)
        self.config=self.prev.config
        self.raw=self.prev.token()
    def cleanup_fixture(self):
        root=self.tmp
        assert root.resolve(strict=True)==root and root.parent==self.temp_parent
        assert root.name.startswith(DIR_PREFIX) and not root.is_symlink() and not root.is_junction()
        for entry in root.iterdir():
            assert entry.name in (DB_NAME,DB_NAME+'-journal',DB_NAME+'-wal',DB_NAME+'-shm')
            assert entry.is_file() and not entry.is_symlink() and entry.stat().st_nlink==1
            entry.unlink()
        root.rmdir()
    def restart(self):
        self.inbox=DurableFixtureInbox(self.path,self.expected)
        return self.inbox
    def call(self,now=100,raw=None,config=None,fault=None,**overrides):
        raw=self.raw if raw is None else raw
        env={"PATH_INFO":PATH,"REQUEST_METHOD":"POST","wsgi.url_scheme":"https",
             "HTTP_HOST":"fixture.invalid","CONTENT_LENGTH":str(len(raw)),
             "CONTENT_TYPE":"text/plain","wsgi.input":io.BytesIO(raw),**overrides}
        started=[]
        app=DurableFixtureWebhook(self.config if config is None else config,self.inbox,now=now,fault=fault)
        self.assertEqual(app(env,lambda status,headers:started.append((status,headers))),[b""])
        self.assertEqual(len(started),1)
        self.assertEqual(dict(started[0][1]),{"Content-Type":"text/plain","Content-Length":"0","Cache-Control":"no-store"})
        return int(started[0][0].split()[0])
    def test_closed_route_and_invalid_signature_no_db_change(self):
        baseline=self.inbox.snapshot()
        self.assertEqual(self.call(config=FixtureConfig()),404)
        self.assertEqual(self.call(raw=b"bad"),400)
        self.assertEqual(self.call(raw=self.prev.token(key=self.prev.second)),400)
        self.assertEqual(self.call(HTTP_HOST="real.example"),404)
        self.assertEqual(self.call(QUERY_STRING="x=secret"),404)
        self.assertEqual(self.call(CONTENT_TYPE="application/json"),415)
        self.assertEqual(self.call(HTTP_TRANSFER_ENCODING="chunked"),400)
        self.assertEqual(self.inbox.snapshot(),baseline)
    def test_no_ack_before_durable_commit(self):
        before=self.inbox.snapshot()
        self.assertEqual(self.call(fault="before_commit"),503)
        self.assertEqual(self.restart().snapshot(),before)
        self.assertEqual(self.call(),200)
        self.assertEqual(self.restart().snapshot()["state"],"pending")
    def test_ack_lost_after_commit_replay_coalesces(self):
        self.assertEqual(self.call(fault="after_commit"),503)
        after=self.restart().snapshot()
        self.assertEqual(after["state"],"pending")
        self.assertEqual(self.call(),200)
        self.assertEqual(self.restart().snapshot(),after)
    def test_duplicate_pending_no_permanent_suppression(self):
        self.assertEqual(self.call(),200)
        pending=self.inbox.snapshot()
        for _ in range(10):self.assertEqual(self.call(),200)
        self.assertEqual(self.inbox.snapshot(),pending)
        self.assertEqual(self.inbox.run_fixture_once(self.prev.readback,100),"processed_no_credit")
        self.assertEqual(self.prev.readback.calls,1)
        self.assertEqual(self.inbox.snapshot()["state"],"idle")
        self.assertEqual(self.call(101),200)
        self.assertEqual(self.inbox.snapshot()["due"],105)
        self.assertIsNone(self.inbox.claim(104))
        self.assertEqual(self.inbox.run_fixture_once(self.prev.readback,105),"processed_no_credit")
        self.assertEqual(self.prev.readback.calls,2)
    def test_callback_inflight_dirty_requires_new_get(self):
        self.assertEqual(self.call(),200)
        first=self.inbox.claim(100)
        self.assertIsNotNone(first)
        self.assertEqual(self.call(101),200)
        self.assertEqual(self.restart().snapshot()["dirty"],1)
        self.assertTrue(self.inbox.finish(first,102,"candidate"))
        self.assertEqual(self.inbox.snapshot()["state"],"pending")
        self.assertIsNone(self.inbox.claim(106))
        self.assertIsNotNone(self.inbox.claim(107))
    def test_poll_missing_callback_and_restart(self):
        self.assertEqual(self.restart().run_fixture_once(self.prev.readback,100),"processed_no_credit")
        self.assertEqual(self.inbox.snapshot()["next_poll"],400)
        self.assertEqual(self.inbox.run_fixture_once(self.prev.readback,399),"idle_or_held")
        self.assertEqual(self.restart().run_fixture_once(self.prev.readback,400),"processed_no_credit")
        self.assertEqual(self.prev.readback.calls,2)
    def test_independent_readback_refund_is_review(self):
        self.assertEqual(self.call(),200)
        payload=self.prev.get["Data"]["Operation"][0]
        rb=FixtureReadback(self.expected,json.dumps({"Data":{"Operation":[{**payload,"status":"REFUNDED"}]}}).encode())
        self.assertEqual(self.inbox.run_fixture_once(rb,100),"processed_no_credit")
        self.assertEqual(self.restart().snapshot()["state"],"review")
        self.assertEqual(self.call(101),200)
        self.assertEqual(self.restart().snapshot()["dirty"],1)
        self.assertIsNone(self.inbox.claim(100000))
    def test_unknown_wrong_order_readback_held_review(self):
        self.assertEqual(self.call(),200)
        rb=FixtureReadback(self.expected,b'{"Data":{"Operation":[]}}')
        self.assertEqual(self.inbox.run_fixture_once(rb,100),"processed_no_credit")
        self.assertEqual(self.restart().snapshot()["state"],"review")
    def test_pending_retry_bounded_and_replay_does_not_reset(self):
        self.assertEqual(self.call(),200)
        payload=self.prev.get["Data"]["Operation"][0]
        rb=FixtureReadback(self.expected,json.dumps({"Data":{"Operation":[{**payload,"status":"CREATED"}]}}).encode())
        times=(100,105,115,135)
        for i,t in enumerate(times):
            self.assertEqual(self.inbox.run_fixture_once(rb,t),"processed_no_credit")
            s=self.restart().snapshot()
            self.assertEqual(s["attempts"],i+1)
            if i<3:
                self.assertEqual(s["state"],"pending")
                self.assertEqual(self.call(t+1),200)
                self.assertEqual(self.inbox.snapshot(),s)
                self.assertIsNone(self.inbox.claim(times[i+1]-1))
        self.assertEqual(rb.calls,MAX_ATTEMPTS)
        self.assertEqual(self.restart().snapshot()["state"],"review")
        self.assertIsNone(self.inbox.claim(10000))
    def test_transient_readback_retry(self):
        self.assertEqual(self.call(),200)
        rb=FixtureReadback(self.expected,b'not-json')
        self.assertEqual(self.inbox.run_fixture_once(rb,100),"processed_no_credit")
        self.assertEqual(self.inbox.snapshot()["due"],105)
        self.assertEqual(self.inbox.run_fixture_once(self.prev.readback,105),"processed_no_credit")
        self.assertEqual(self.inbox.snapshot()["state"],"idle")
    def test_worker_crash_after_claim_stale_completion_denied(self):
        self.assertEqual(self.call(),200)
        c=self.inbox.claim(100)
        self.assertIsNone(self.restart().claim(129))
        self.assertFalse(self.inbox.finish(c,130,"candidate"))
        self.assertIsNone(self.inbox.claim(130))
        self.assertEqual(self.inbox.snapshot()["due"],135)
        other=self.restart().claim(135)
        self.assertIsNotNone(other)
        self.assertFalse(self.inbox.finish(c,136,"candidate"))
        self.assertTrue(self.inbox.finish(other,136,"candidate"))
    def test_worker_crash_after_get_retries_and_no_credit(self):
        self.assertEqual(self.call(),200)
        with self.assertRaises(InboxError):
            self.inbox.run_fixture_once(self.prev.readback,100,fault="after_readback")
        self.assertEqual(self.prev.readback.calls,1)
        self.assertEqual(self.restart().snapshot()["state"],"leased")
        self.assertIsNone(self.inbox.claim(130))
        self.assertEqual(self.inbox.run_fixture_once(self.prev.readback,135),"processed_no_credit")
        self.assertEqual(self.prev.readback.calls,2)
    def test_crashes_cannot_extend_retry_forever(self):
        self.assertEqual(self.call(),200)
        t=100
        for i in range(MAX_ATTEMPTS):
            self.assertIsNotNone(self.restart().claim(t))
            self.assertIsNone(self.restart().claim(t+LEASE))
            t+=LEASE+5*(2**i)
        self.assertEqual(self.inbox.snapshot()["state"],"review")
        self.assertIsNone(self.inbox.claim(t))
    def test_two_workers_claim_exactly_one(self):
        self.assertEqual(self.call(),200)
        barrier=threading.Barrier(2)
        results=[]
        errors=[]
        def worker():
            try:
                local=DurableFixtureInbox(self.path,self.expected)
                barrier.wait(timeout=2)
                results.append(local.claim(100))
            except BaseException as e:errors.append(type(e).__name__)
        threads=[threading.Thread(target=worker) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(5)
        self.assertFalse(errors)
        self.assertEqual(len(results),2)
        self.assertEqual(sum(r is not None for r in results),1)
    def test_concurrent_callback_ack_single_pending_generation(self):
        barrier=threading.Barrier(2)
        results=[]
        def worker():
            barrier.wait(timeout=2)
            results.append(self.call())
        threads=[threading.Thread(target=worker) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(5)
        self.assertEqual(sorted(results),[200,200])
        self.assertEqual(self.restart().snapshot()["generation"],1)
    def test_lock_contention_no_false_ack(self):
        db=sqlite3.connect(self.path,isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.call(),503)
        finally:
            db.rollback()
            db.close()
        self.assertEqual(self.restart().snapshot()["state"],"idle")
        self.assertEqual(self.call(),200)
    def test_clock_rollback_closed(self):
        self.assertEqual(self.call(101),200)
        self.assertEqual(self.call(100),503)
        with self.assertRaises(InboxError):self.inbox.claim(100)
    def test_create_does_not_adopt_other_db_and_path(self):
        with self.assertRaises(FileExistsError):
            DurableFixtureInbox.create(self.path,self.expected,100)
        with self.assertRaises(InboxError):
            DurableFixtureInbox(self.path,replace(self.expected,order_id="synthetic-other"))
        with self.assertRaises(InboxError):
            DurableFixtureInbox.create(self.path.parent/"other.sqlite3",self.expected,100)
    def test_db_minimized_no_raw_claims_or_payment_info(self):
        raw=self.prev.token({**self.prev.payload,"email":"synthetic-private@example.invalid","purpose":"SECRET_FIXTURE_MARKER"})
        self.assertEqual(self.call(raw=raw),200)
        db=sqlite3.connect(self.path)
        try:
            rows=db.execute("SELECT * FROM inbox").fetchall()
            self.assertEqual(len(rows),1)
            self.assertEqual(len(rows[0]),14)
            dump="".join(db.iterdump())
        finally:
            db.close()
        self.assertNotIn("SECRET_FIXTURE_MARKER",dump)
        self.assertNotIn("synthetic-private",dump)
        self.assertNotIn(raw.decode(),dump)
        self.assertNotIn(self.expected.customer_code,dump)
        self.assertNotIn(self.expected.merchant_id,dump)
        self.assertNotIn("synthetic-payment",dump)
    def test_invalid_key_claim_does_not_advance(self):
        raw=self.prev.token({**self.prev.payload,"operationId":"synthetic-other"})
        self.assertEqual(self.call(raw=raw),400)
        self.assertEqual(self.inbox.snapshot()["state"],"idle")

if __name__=="__main__":
    unittest.main()
