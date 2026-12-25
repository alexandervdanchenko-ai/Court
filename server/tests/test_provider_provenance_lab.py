import os
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import patch

from admincenter.accounts import Accounts
from admincenter.storage import Storage
from provider_provenance_lab import GateError, Observation, ProviderLab, Snapshot


class ProviderProvenanceLabTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_PROVIDER_SWITCH_SYNTHETIC":"1"},clear=True)
        env.start(); self.addCleanup(env.stop)
        self.st=Storage(":memory:");self.addCleanup(self.st.conn.close)
        ac=Accounts(self.st)
        _,token=ac.challenge("fixture@example.invalid","register","synthetic")
        ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
        self.firm=ac._account("fixture@example.invalid")["firm_id"]
        self.paid_until=self.st.firm(self.firm)["paid_until"]
        self.lab=ProviderLab(self.st,initialize=True)
        self.y=Snapshot("y-order","intent1",self.firm,"yookassa","merchant-y",200000,"policy-legacy")
        self.t=replace(self.y,order="t-order",provider="tochka",merchant="merchant-t")

    def tearDown(self):
        self.assertEqual(self.st.firm(self.firm)["paid_until"],self.paid_until)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)

    def obs(self,s, state="pending",**kw):
        base=dict(order=s,payment="payment-1",operation="payment-1" if s.provider=="yookassa" else "operation-t",state=state,
                  paid=state=="succeeded",final_readback=True)
        return Observation(**{**base,**kw})

    def create(self,s=None,**kw):
        return self.lab.create(s or self.y,confirmed=True,**kw)

    def switch(self):
        self.create()
        self.assertEqual(self.lab.observe(self.obs(self.y,"canceled")),"canceled")
        self.assertEqual(self.create(self.t,predecessor=self.y.order),"created")

    def test_exact_frozen_snapshot_and_replay(self):
        self.assertEqual(self.create(),"created")
        self.assertEqual(self.create(),"same-order")
        for change in (dict(provider="tochka"),dict(merchant="other"),dict(intent="other"),dict(amount_minor=250037),dict(policy="later"),dict(days=31),dict(channel="phone"),dict(method="card"),dict(save_method=True),dict(test=False)):
            with self.subTest(change=change),self.assertRaises(GateError):
                self.create(replace(self.y,**change))
        with self.assertRaises(sqlite3.IntegrityError):
            self.st.conn.execute("UPDATE lab_order SET provider='tochka' WHERE order_id=?",(self.y.order,))
        self.st.conn.rollback()
        with self.assertRaises(sqlite3.IntegrityError):
            self.st.conn.execute("DELETE FROM lab_order WHERE order_id=?",(self.y.order,))
        self.st.conn.rollback()

    def test_explicit_cancellation_not_local_expiration(self):
        self.create()
        self.lab.observe(self.obs(self.y))
        for candidate,predecessor in [(self.t,self.y.order),(replace(self.t,intent="other"),None)]:
            with self.assertRaises(GateError): self.create(candidate,predecessor=predecessor)
        with self.assertRaises(GateError): self.lab.observe(self.obs(self.y,"canceled",final_readback=False))
        with self.assertRaises(GateError): self.create(self.t,predecessor=self.y.order)
        self.lab.observe(self.obs(self.y,"canceled"))
        with self.assertRaises(GateError):self.lab.create(self.t,confirmed=False,predecessor=self.y.order)
        self.assertEqual(self.create(self.t,predecessor=self.y.order),"created")

    def test_old_qr_id_and_same_intent_single_successor(self):
        self.switch()
        self.assertEqual(self.create(),"same-order")
        with self.assertRaises(GateError):self.create(replace(self.t,order="another"),predecessor=self.y.order)
        with self.assertRaises(GateError):self.lab.observe(self.obs(self.y,"pending"))
        rows=self.st.conn.execute("SELECT provider,merchant,state,payment,operation FROM lab_order ORDER BY provider").fetchall()
        self.assertEqual([tuple(r) for r in rows],[("tochka","merchant-t","pending",None,None),("yookassa","merchant-y","canceled","payment-1","payment-1")])

    def test_mismatched_provider_merchant_order_or_distinct_operation(self):
        self.switch()
        for o in (self.obs(replace(self.t,provider="yookassa")),self.obs(replace(self.t,merchant="merchant-y")),self.obs(self.t,operation="payment-1"),self.obs(self.t,final_readback=False)):
            with self.assertRaises(GateError):self.lab.observe(o)
        self.assertEqual(self.lab.observe(self.obs(self.t)),"pending")
        with self.assertRaises(GateError):self.lab.observe(self.obs(self.t,operation="operation-new"))

    def test_receipt_not_proven_and_exact_retry_one_marker(self):
        self.switch()
        self.assertEqual(self.lab.observe(self.obs(self.t,"succeeded")),"receipt-unproved")
        with self.assertRaises(GateError):self.create(replace(self.y,order="new",intent="new"))
        success=self.obs(self.t,"succeeded",receipt="receipt-t")
        self.assertEqual(self.lab.observe(success),"synthetic-credit-marker")
        self.assertEqual(self.lab.observe(success),"same-credit")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_credit").fetchone()[0],1)
        with self.assertRaises(GateError):self.lab.observe(replace(success,receipt="receipt-other"))

    def test_late_old_success_quarantines_before_or_after_credit(self):
        self.switch()
        self.assertEqual(self.lab.observe(self.obs(self.y,"succeeded",receipt="receipt-y")),"review")
        self.assertEqual(self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-t")),"review")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_credit").fetchone()[0],0)
        with self.assertRaises(GateError):self.create(replace(self.y,order="new",intent="new"))

    def test_late_contradiction_after_marker_no_second_marker(self):
        self.switch()
        self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-t"))
        self.assertEqual(self.lab.observe(self.obs(self.y,"succeeded",receipt="receipt-y")),"review")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_credit").fetchone()[0],1)
        self.assertEqual(self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-t")),"review")

    def test_refund_is_original_provider_only_and_no_new_credit(self):
        self.switch()
        self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-t"))
        with self.assertRaises(GateError):self.lab.observe(self.obs(replace(self.t,merchant="other"),"succeeded",refund_minor=10000))
        self.assertEqual(self.lab.observe(self.obs(self.t,"succeeded",refund_minor=10000)),"review")
        with self.assertRaises(GateError):self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-t",refund_minor=0))
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_credit").fetchone()[0],1)

    def test_provider_ids_namespaced_not_conflated(self):
        self.switch()
        self.lab.observe(self.obs(self.t,"succeeded",receipt="receipt-1"))
        # Same raw payment and receipt ID in same provider/merchant, new renewal,
        # is NOT reusable. Other provider's raw identity isn't interchangeable.
        nxt=replace(self.t,order="new-t",intent="next")
        self.create(nxt)
        with self.assertRaises(sqlite3.IntegrityError):self.lab.observe(self.obs(nxt,"succeeded",receipt="receipt-1"))
        self.assertIsNone(self.st.conn.execute("SELECT payment FROM lab_order WHERE order_id='new-t'").fetchone()[0])
        with self.assertRaises(sqlite3.IntegrityError):
            self.lab.observe(self.obs(nxt,"succeeded",payment="payment-2",operation="operation-2",receipt="receipt-1"))
        self.assertIsNone(self.st.conn.execute("SELECT payment FROM lab_order WHERE order_id='new-t'").fetchone()[0])
        self.assertEqual(self.lab.observe(self.obs(nxt,"succeeded",payment="payment-2",operation="operation-2",receipt="receipt-2")),"synthetic-credit-marker")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_credit").fetchone()[0],2)

    def test_canonical_open_order_and_existing_snapshot_guards(self):
        row=self.st.create_payment_order("existing",self.firm,"merchant-y","2000.00",30)
        with self.assertRaises(ValueError):self.st.create_payment_order("existing",self.firm,"merchant-t","2000.00",30)
        with self.assertRaises(GateError):self.create()
        self.assertEqual(row["provider"],"yookassa")
        # A non-YooKassa order is not accepted by current canonical observer.
        self.st.conn.execute("UPDATE payment_orders SET provider='tochka' WHERE order_id='existing'")
        self.st.conn.commit()
        with self.assertRaises(ValueError):self.st.observe_order_payment("existing","merchant-y",{})

    def test_switch_preserves_versioned_price_and_policy(self):
        y=replace(self.y,amount_minor=250037,policy="version-2")
        t=replace(self.t,amount_minor=250037,policy="version-2")
        self.create(y)
        self.lab.observe(self.obs(y,"canceled"))
        with self.assertRaises(GateError):self.create(self.t,predecessor=y.order)
        self.assertEqual(self.create(t,predecessor=y.order),"created")
        self.assertEqual(self.lab.observe(self.obs(t,"succeeded",receipt="receipt-t")),"synthetic-credit-marker")

    def test_gate_off_or_production_no_mutations(self):
        with patch.dict(os.environ,{"PAYMENT_PROVIDER_SWITCH_SYNTHETIC":"0"}):
            with self.assertRaises(GateError):self.create()
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            with self.assertRaises(GateError):self.create()
            with self.assertRaises(GateError):ProviderLab(self.st)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM lab_order").fetchone()[0],0)


if __name__=="__main__":
    unittest.main()
