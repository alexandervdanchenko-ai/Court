"""Ordinary synthetic SQLite selection and restart tests; no real provider data."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID
from admincenter import tochka_purchase_reservation as R
from admincenter.tochka_signal_queue import SignalQueue, QueueError, install_schema
from admincenter.tochka_expired_signal_scan import admit_expired_bound_orders

class FixtureReservations:
    def __init__(self,c): self.c=c

def order(n): return "order-"+UUID(int=n).hex

class LostCallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"synthetic.sqlite"
        self.c=sqlite3.connect(self.path)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(lambda: self.c.close())
        self.c.executescript(f"""
        CREATE TABLE {R.AUTH}(order_id TEXT PRIMARY KEY,request_digest,merchant_id,firm_id,version,amount_minor,policy_id,consent_digest,accepted_at,dispatch_expires_at);
        CREATE TABLE {R.ATTEMPT}(order_id TEXT PRIMARY KEY,request_digest,phase,operation_id,finished_at);
        CREATE TABLE {R.LINK}(order_id TEXT PRIMARY KEY,request_digest,operation_id,validated_at,expires_at);
        CREATE TABLE payment_orders(order_id TEXT PRIMARY KEY,provider,shop_id,firm_id,provider_payment_id,provider_status,credited_until,refunded_amount);
        CREATE TABLE valid_versioned_order_tariffs(order_id TEXT PRIMARY KEY,version,amount_minor,policy_id,consent_digest,accepted_at);
        """)
        self.c.execute("BEGIN")
        install_schema(self.c,enabled=True)
        self.c.commit()
        self.q=SignalQueue(self.c,enabled=True)
        self.r=FixtureReservations(self.c)
        for key,value in (("PurchaseReservations",FixtureReservations),("_basic_connection",lambda c:None),("_assert_schema",lambda c,s:None)):
            p=patch.object(R,key,value)
            p.start(); self.addCleanup(p.stop)

    def seed(self,n,expires=100,phase="operation_bound",payment=None,link_op="op",consent="consent"):
        i=order(n)
        self.c.execute(f"INSERT INTO {R.AUTH} VALUES(?,?,?,?,?,?,?,?,?,?)",(i,"digest","shop","firm","v",200000,"policy","consent",1,20))
        self.c.execute(f"INSERT INTO {R.ATTEMPT} VALUES(?,?,?,?,?)",(i,"digest",phase,"op",30))
        self.c.execute(f"INSERT INTO {R.LINK} VALUES(?,?,?,?,?)",(i,"digest",link_op,30,expires))
        self.c.execute("INSERT INTO payment_orders VALUES(?,?,?,?,?,?,?,?)",(i,"tochka","shop","firm",payment,None,None,"0.00"))
        self.c.execute("INSERT INTO valid_versioned_order_tariffs VALUES(?,?,?,?,?,?)",(i,"v",200000,"policy",consent,"1970-01-01 00:00:01"))
        self.c.commit()
        return i

    def scan(self,now=100,**kw):
        return admit_expired_bound_orders(self.q,self.r,now,enabled=True,**kw)

    def states(self):
        return dict(self.c.execute("SELECT order_id,state FROM tochka_signal_queue"))

    def test_closed_and_invalid_limit(self):
        self.seed(1)
        with self.assertRaises(QueueError): admit_expired_bound_orders(self.q,self.r,100)
        with self.assertRaises(QueueError): self.scan(limit=21)
        self.assertEqual(self.states(),{})

    def test_exact_unsettled_bound_expiry(self):
        good=self.seed(1)
        self.seed(2,expires=101)
        self.seed(3,phase="reserved")
        self.seed(4,payment="paid")
        self.seed(5,link_op="other")
        self.seed(6,consent="other")
        self.assertEqual(self.scan(),1)
        self.assertEqual(self.states(),{good:"pending"})
        self.assertEqual(self.scan(),0)

    def test_idle_joins_and_terminal_hold_untouched(self):
        first=self.seed(1); second=self.seed(2); third=self.seed(3)
        for i in [first,second,third]: self.q.enroll(i,90)
        self.c.execute("UPDATE tochka_signal_queue SET state='review' WHERE order_id=?",(second,))
        self.c.execute("UPDATE tochka_signal_queue SET state='done' WHERE order_id=?",(third,))
        self.c.commit()
        self.assertEqual(self.scan(),1)
        self.assertEqual(self.states(),{first:"pending",second:"review",third:"done"})

    def test_bounded_batch_and_restart(self):
        i1=self.seed(1,expires=90); i2=self.seed(2,expires=80)
        self.assertEqual(self.scan(limit=1),1)
        self.assertEqual(self.states(),{i2:"pending"})
        self.c.close()
        self.c=sqlite3.connect(self.path)
        self.q=SignalQueue(self.c,enabled=True)
        self.r=FixtureReservations(self.c)
        self.assertEqual(self.scan(limit=1),1)
        self.assertEqual(self.states(),{i1:"pending",i2:"pending"})
        self.assertEqual(self.scan(),0)

    def test_mismatched_connection_rejected(self):
        other=sqlite3.connect(":memory:")
        try:
            self.seed(1)
            with self.assertRaises(QueueError):
                admit_expired_bound_orders(self.q,FixtureReservations(other),100,enabled=True)
            self.assertEqual(self.states(),{})
        finally: other.close()

if __name__=="__main__": unittest.main()
