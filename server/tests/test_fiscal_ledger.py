"""Offline synthetic SQLite receipts; no provider calls, secrets or customer data."""
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from admincenter.fiscal_contract import (ReceiptExpectation, ReceiptObservation,
    ReceiptPurpose, ReceiptStatus, receipt_confirmed)
from admincenter.fiscal_ledger import FiscalLedger
from admincenter.storage import Storage


def order(st, suffix="1", merchant="synthetic-shop", linked=True, paid=False):
    firm=st.create_firm("Synthetic "+suffix,price="999.00")
    oid,pid="order-"+suffix,"payment-"+suffix
    st.create_payment_order(oid,firm,merchant,"999.00",30)
    payload={"id":pid,"metadata":{"firm_id":str(firm),"order_id":oid},
             "recipient":{"account_id":merchant},"amount":{"value":"999.00","currency":"RUB"},
             "status":"succeeded" if paid else "pending","paid":paid,"test":True}
    if linked:
        st.observe_order_payment(oid,merchant,payload)
    return ReceiptExpectation("yookassa",merchant,oid,pid,pid,ReceiptPurpose.SALE,
                              99900,"RUB",True,"synthetic-policy-1"),payload


def obs(e,status=ReceiptStatus.REGISTERED,receipt="receipt-1"):
    return ReceiptObservation(e,status,receipt)


class FiscalLedgerTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development"})
        env.start(); self.addCleanup(env.stop)
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.st=Storage(Path(temp.name)/"synthetic.db")
        self.addCleanup(self.st.close_current)
        self.e,self.payload=order(self.st)
        self.ledger=FiscalLedger(self.st,synthetic_storage=True)

    def paystate(self):
        return {t:[tuple(r) for r in self.st.conn.execute("SELECT * FROM "+t+" ORDER BY rowid")]
                for t in ("payment_orders","payments","firms","renew_payments","payment_review_holds")}

    def rows(self):
        return [tuple(r) for r in self.st.conn.execute("SELECT * FROM fiscal_receipts ORDER BY order_id")]

    def test_explicit_additive_install(self):
        before=self.paystate()
        self.assertIsNone(self.st.conn.execute("SELECT name FROM sqlite_master WHERE name='fiscal_receipts'").fetchone())
        with self.assertRaises(ValueError):
            FiscalLedger(self.st,synthetic_storage=False)
        self.ledger.install();self.ledger.install()
        self.assertIsNone(self.ledger.get(self.e.order_id))
        self.assertEqual(self.paystate(),before)

    def test_idempotence_and_payment_independence(self):
        l,e,p=self.ledger,self.e,self.payload
        l.install(); before=self.paystate()
        staged=l.stage(e); rows=self.rows()
        self.assertEqual(staged,obs(e,ReceiptStatus.UNKNOWN,None))
        self.assertEqual(l.stage(e),staged); self.assertEqual(self.rows(),rows)
        self.assertFalse(receipt_confirmed(e,staged))
        pending=obs(e,ReceiptStatus.PENDING)
        self.assertEqual(l.reconcile(pending),pending); rows=self.rows()
        self.assertEqual(l.reconcile(pending),pending);self.assertEqual(self.rows(),rows)
        self.assertEqual(l.reconcile(obs(e,ReceiptStatus.FAILED,None)),obs(e,ReceiptStatus.FAILED))
        registered=obs(e)
        self.assertEqual(l.reconcile(registered),registered);rows=self.rows()
        self.assertEqual(l.reconcile(registered),registered);self.assertEqual(self.rows(),rows)
        self.assertTrue(receipt_confirmed(e,l.get(e.order_id)))
        self.assertEqual(l.stage(e),registered)
        self.assertEqual(self.paystate(),before)
        self.st.observe_order_payment(e.order_id,e.merchant_id,{**p,"status":"succeeded","paid":True})
        self.st.observe_order_payment(e.order_id,e.merchant_id,{**p,"status":"succeeded","paid":True,
                              "refunded_amount":{"currency":"RUB","value":"999.00"}})
        self.assertEqual(self.st.payment_order(e.order_id)["refunded_amount"],"999.00")
        self.assertEqual(l.get(e.order_id),registered)

    def test_wrong_stage_binding(self):
        l,e=self.ledger,self.e
        l.install();before=self.paystate()
        for change in ({"provider":"other"},{"merchant_id":"other"},{"order_id":"nonexistent"},
                {"payment_id":"other","operation_id":"other"},{"operation_id":"other"},
                {"amount_minor":99899},{"amount_minor":99901},{"purpose":ReceiptPurpose.ADVANCE},
                {"purpose":ReceiptPurpose.SETTLEMENT},{"purpose":ReceiptPurpose.REFUND},{"test":False}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                l.stage(replace(e,**change))
        self.assertEqual(self.rows(),[]);self.assertEqual(self.paystate(),before)
        unlinked,_=order(self.st,"unlinked",linked=False)
        with self.assertRaises(ValueError):l.stage(unlinked)

    def test_provider_neutral_binding(self):
        l,e=self.ledger,self.e
        # Test storage contract only; no second payment adapter implemented.
        self.st.conn.execute("UPDATE payment_orders SET provider='synthetic-other' WHERE order_id=?",(e.order_id,))
        self.st.conn.commit();l.install()
        with self.assertRaises(ValueError):l.stage(e)
        other=replace(e,provider="synthetic-other")
        self.assertEqual(l.stage(other).identity,other)

    def test_stage_required_and_policy_immutable(self):
        l,e=self.ledger,self.e;l.install()
        with self.assertRaises(ValueError):l.reconcile(obs(e))
        l.stage(e);rows=self.rows();before=self.paystate()
        with self.assertRaises(ValueError):l.stage(replace(e,policy_id="other"))
        for change in ({"provider":"other"},{"merchant_id":"other"},{"order_id":"nonexistent"},
                {"payment_id":"other","operation_id":"other"},{"operation_id":"other"},
                {"amount_minor":99899},{"purpose":ReceiptPurpose.REFUND},{"test":False},{"policy_id":"other"}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                l.reconcile(obs(replace(e,**change)))
        self.assertEqual(self.rows(),rows);self.assertEqual(self.paystate(),before)

    def test_stale_and_duplicate_receipt_rejected(self):
        l,e=self.ledger,self.e;other,_=order(self.st,"2");l.install()
        l.stage(e);l.stage(other)
        l.reconcile(obs(e,ReceiptStatus.PENDING))
        rows=self.rows()
        with self.assertRaises(ValueError):l.reconcile(obs(other))
        with self.assertRaises(ValueError):l.reconcile(obs(e,receipt="different"))
        self.assertEqual(self.rows(),rows)
        l.reconcile(obs(e,ReceiptStatus.FAILED));rows=self.rows()
        with self.assertRaises(ValueError):l.reconcile(obs(e,ReceiptStatus.PENDING))
        self.assertEqual(self.rows(),rows)
        l.reconcile(obs(e));rows=self.rows()
        for status in (ReceiptStatus.UNKNOWN,ReceiptStatus.FAILED,ReceiptStatus.PENDING):
            with self.subTest(status=status),self.assertRaises(ValueError):l.reconcile(obs(e,status,None))
        with self.assertRaises(ValueError):l.reconcile(obs(e,receipt="different"))
        self.assertEqual(self.rows(),rows)

    def test_refund_aggregate_not_operation(self):
        l,e,p=self.ledger,self.e,self.payload;l.install()
        self.st.observe_order_payment(e.order_id,e.merchant_id,{**p,"status":"succeeded","paid":True})
        self.st.observe_order_payment(e.order_id,e.merchant_id,{**p,"status":"succeeded","paid":True,
                            "refunded_amount":{"currency":"RUB","value":"100.00"}})
        with self.assertRaises(ValueError):
            l.stage(replace(e,purpose=ReceiptPurpose.REFUND,operation_id="unknown-refund",amount_minor=10000))
        self.assertEqual(self.rows(),[])

    def test_order_tamper_after_stage_fails_closed(self):
        l,e=self.ledger,self.e;l.install();l.stage(e);rows=self.rows()
        self.st.conn.execute("UPDATE payment_orders SET amount='998.00' WHERE order_id=?",(e.order_id,))
        self.st.conn.commit();before=self.paystate()
        with self.assertRaises(ValueError):l.reconcile(obs(e))
        self.assertEqual(self.rows(),rows);self.assertEqual(self.paystate(),before)

    def test_no_production_install_or_access(self):
        l,e=self.ledger,self.e
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            for action in (l.install,lambda:l.get(e.order_id),lambda:l.stage(e),lambda:l.reconcile(obs(e))):
                with self.subTest(action=action),self.assertRaises(ValueError):action()
        self.assertIsNone(self.st.conn.execute("SELECT name FROM sqlite_master WHERE name='fiscal_receipts'").fetchone())

    def test_no_caller_transaction_commit(self):
        l,e=self.ledger,self.e;l.install()
        self.st.conn.execute("BEGIN")
        self.st.conn.execute("UPDATE payment_orders SET amount='1.00' WHERE order_id=?",(e.order_id,))
        with self.assertRaises(RuntimeError):l.stage(e)
        self.assertTrue(self.st.conn.in_transaction)
        self.st.conn.rollback()
        self.assertEqual(self.st.payment_order(e.order_id)["amount"],"999.00")
        self.assertEqual(self.rows(),[])

    def test_duplicate_receipt_concurrent(self):
        l,e=self.ledger,self.e;other,_=order(self.st,"2")
        l.install();l.stage(e);l.stage(other)
        barrier=Barrier(2)
        def register(identity):
            local=Storage(self.st.path)
            try:
                barrier.wait(timeout=10)
                try:
                    FiscalLedger(local,synthetic_storage=True).reconcile(obs(identity))
                    return "registered"
                except ValueError:return "refused"
            finally:local.close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=pool.submit(register,e),pool.submit(register,other)
            self.assertEqual(sorted([a.result(timeout=15),b.result(timeout=15)]),["refused","registered"])
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM fiscal_receipts WHERE status='registered'").fetchone()[0],1)


if __name__=="__main__":
    unittest.main()
