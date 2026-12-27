import sqlite3, unittest, uuid, tempfile
from pathlib import Path
from admincenter.tochka_signal_queue import SignalQueue, install_schema, QueueError, LEASE, run_bound_once
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
import sys

@dataclass(frozen=True)
class MockResult:
    state: str
    credited_until: str
    receipt_status: str = "not_observed"
class MockTransportError(ValueError):
    pass
class MockCheckout:
    def __init__(self): self.calls=0; self.behavior="ok"; self.credits=0
    def reconcile(self, prepared):
        self.calls+=1
        if self.behavior=="timeout": raise MockTransportError("bank_timeout")
        if self.behavior=="pending": raise MockTransportError("financial_confirmation_pending")
        if self.behavior=="ambiguous": raise MockTransportError("financial_confirmation_required")
        if self.credits: return MockResult("settled_replay","fixture")
        self.credits+=1
        return MockResult("settled","fixture")
def mocked_adapter():
    checkout=ModuleType("admincenter.tochka_production_checkout")
    checkout.ProductionCheckout=MockCheckout
    checkout.SettlementResult=MockResult
    transport=ModuleType("admincenter.tochka_production_transport")
    transport.LiveTransportError=MockTransportError
    return patch.dict(sys.modules,{checkout.__name__:checkout,transport.__name__:transport})
class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"synthetic.sqlite"
        self.c=sqlite3.connect(self.path)
        self.c.execute("BEGIN")
        install_schema(self.c,enabled=True)
        self.c.commit()
        self.q=SignalQueue(self.c,enabled=True)
        self.order="order-"+uuid.uuid4().hex
        self.q.enroll(self.order,100)
    def tearDown(self):
        self.c.close()
        self.temp.cleanup()
    def state(self):
        return self.c.execute("SELECT state FROM tochka_signal_queue").fetchone()[0]
    def restart(self):
        self.c.close()
        self.c=sqlite3.connect(self.path)
        self.q=SignalQueue(self.c,enabled=True)
    def test_closed_and_unknown(self):
        with self.assertRaises(QueueError): SignalQueue(self.c)
        self.assertFalse(self.q.signal("order-"+uuid.uuid4().hex,101))
        self.assertIsNone(self.q.claim(101))
        self.assertEqual(self.state(),"idle")
    def test_checkout_writer_identifier_shape(self):
        for invalid in (str(uuid.uuid4()), "order-"+"A"*32, "order-"+"0"*31):
            with self.assertRaises(QueueError): self.q.enroll(invalid,101)
        self.assertEqual(self.state(),"idle")
    def test_duplicate_signal_and_done_restart(self):
        self.assertTrue(self.q.signal(self.order,101))
        self.assertTrue(self.q.signal(self.order,102))
        claim=self.q.claim(102)
        self.assertIsNone(self.q.claim(102))
        self.assertTrue(self.q.finish(claim,"settled",103))
        self.restart()
        self.assertTrue(self.q.signal(self.order,104))
        self.assertIsNone(self.q.claim(104))
        self.assertEqual(self.state(),"done")
    def test_lease_fence_and_replay(self):
        self.q.signal(self.order,101)
        old=self.q.claim(101)
        self.restart()
        newer=self.q.claim(101+LEASE)
        self.assertFalse(self.q.finish(old,"settled",102+LEASE))
        self.assertTrue(self.q.finish(newer,"settled",102+LEASE))
        self.assertEqual(self.state(),"done")
    def test_bounded_crashed_leases(self):
        self.q.signal(self.order,101)
        for i in range(4): self.assertIsNotNone(self.q.claim(101+LEASE*i))
        self.restart()
        self.assertIsNone(self.q.claim(101+LEASE*4))
        self.assertEqual(self.state(),"review")
        self.q.signal(self.order,500)
        self.assertIsNone(self.q.claim(500))
    def test_retry_backoff_review(self):
        self.q.signal(self.order,101)
        for i in range(4):
            moment=101+i*301
            claim=self.q.claim(moment)
            self.assertTrue(self.q.finish(claim,"retry",moment))
            self.assertIsNone(self.q.claim(moment+1))
        self.assertEqual(self.state(),"review")
    def test_migration_rollback(self):
        with sqlite3.connect(":memory:") as c:
            c.execute("CREATE TABLE unrelated(a INTEGER)")
            c.execute("BEGIN")
            with self.assertRaises(QueueError): install_schema(c)
            install_schema(c,enabled=True)
            c.rollback()
            self.assertEqual(c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[("unrelated",)])
    def test_worker_no_receipt_gate_and_disabled(self):
        self.q.signal(self.order,101)
        p=SimpleNamespace(order=SimpleNamespace(order_id=self.order))
        adapter=MockCheckout()
        with mocked_adapter():
            with self.assertRaises(QueueError): run_bound_once(self.q,adapter,lambda _:p,lambda:101)
            self.assertEqual(adapter.calls,0)
            self.assertTrue(run_bound_once(self.q,adapter,lambda _:p,lambda:101,enabled=True))
            self.assertEqual(adapter.credits,1)
            self.assertEqual(self.state(),"done")
    def test_wrong_order_no_call(self):
        self.q.signal(self.order,101)
        adapter=MockCheckout()
        p=SimpleNamespace(order=SimpleNamespace(order_id="order-"+uuid.uuid4().hex))
        with mocked_adapter():
            self.assertTrue(run_bound_once(self.q,adapter,lambda _:p,lambda:101,enabled=True))
        self.assertEqual(adapter.calls,0)
        self.assertEqual(self.state(),"review")
    def test_worker_transient_then_ambiguous(self):
        self.q.signal(self.order,101)
        adapter=MockCheckout()
        p=SimpleNamespace(order=SimpleNamespace(order_id=self.order))
        with mocked_adapter():
            adapter.behavior="timeout"
            run_bound_once(self.q,adapter,lambda _:p,lambda:101,enabled=True)
            self.assertEqual(self.state(),"pending")
            adapter.behavior="pending"
            run_bound_once(self.q,adapter,lambda _:p,lambda:500,enabled=True)
            self.assertEqual(self.state(),"pending")
            adapter.behavior="ambiguous"
            run_bound_once(self.q,adapter,lambda _:p,lambda:900,enabled=True)
        self.assertEqual(adapter.credits,0)
        self.assertEqual(self.state(),"review")
    def test_credit_before_completion_replayed(self):
        self.q.signal(self.order,101)
        adapter=MockCheckout()
        p=SimpleNamespace(order=SimpleNamespace(order_id=self.order))
        with mocked_adapter():
            # Simulate lost ACK/expired lease after adapter credit.
            ticks=iter([101,101+LEASE])
            self.assertFalse(run_bound_once(self.q,adapter,lambda _:p,lambda:next(ticks),enabled=True))
            self.restart()
            self.assertTrue(run_bound_once(self.q,adapter,lambda _:p,lambda:102+LEASE,enabled=True))
        self.assertEqual(adapter.calls,2)
        self.assertEqual(adapter.credits,1)
        self.assertEqual(self.state(),"done")
if __name__=="__main__": unittest.main()
