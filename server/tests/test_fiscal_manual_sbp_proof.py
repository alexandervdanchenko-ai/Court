"""Combined synthetic payment+receipt proof; no provider, route or license action."""
from dataclasses import replace
import os
import unittest
from unittest.mock import patch
from admincenter.accounts import Accounts, PRICE_RUB, PERIOD_DAYS, TRIAL_DAYS
from admincenter.fiscal_contract import ReceiptExpectation, ReceiptObservation, ReceiptPurpose, ReceiptStatus
from admincenter.fiscal_ledger import FiscalLedger, SyntheticPaymentEvidence
from admincenter.storage import Storage


class ManualSbpSaleProofTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development"},clear=True)
        env.start(); self.addCleanup(env.stop)
        self.st=Storage(":memory:")
        self.addCleanup(self.st.conn.close)
        self.accounts=Accounts(self.st,clock=lambda:1800000000)
        _,token=self.accounts.challenge("synthetic@example.invalid","register","synthetic")
        self.accounts.complete_challenge(token,"synthetic-only-password","register","synthetic")
        account=self.accounts._account("synthetic@example.invalid")
        self.firm=account["firm_id"]
        # Real registration grants only 7-day trial, not paid entitlement.
        self.assertEqual(account["trial_until"]-account["created_at"],7*86400)
        self.assertEqual((PRICE_RUB,PERIOD_DAYS,TRIAL_DAYS),("2000.00",30,7))
        self.oid="synthetic-order";self.pid="synthetic-payment";self.merchant="synthetic-shop"
        self.st.create_payment_order(self.oid,self.firm,self.merchant,PRICE_RUB,PERIOD_DAYS)
        self.payload={"id":self.pid,"status":"pending","paid":False,"test":True,
                      "metadata":{"order_id":self.oid,"firm_id":str(self.firm)},
                      "recipient":{"account_id":self.merchant},
                      "amount":{"value":PRICE_RUB,"currency":"RUB"},
                      "payment_method":{"type":"sbp"}}
        self.st.observe_order_payment(self.oid,self.merchant,self.payload)
        self.expect=ReceiptExpectation("yookassa",self.merchant,self.oid,self.pid,self.pid,
                                       ReceiptPurpose.SALE,200000,"RUB",True,"synthetic-policy")
        self.payment=SyntheticPaymentEvidence("yookassa",self.merchant,self.oid,self.pid,200000,
                                               "RUB","SBP",True,"succeeded",True,0)
        self.ledger=FiscalLedger(self.st,synthetic_storage=True)
        self.ledger.install()

    def pay(self):
        self.st.observe_order_payment(self.oid,self.merchant,{**self.payload,"status":"succeeded","paid":True})

    def receipt(self,status=ReceiptStatus.REGISTERED):
        self.ledger.stage(self.expect)
        return self.ledger.reconcile(ReceiptObservation(self.expect,status,
                                                         "synthetic-receipt" if status is ReceiptStatus.REGISTERED else None))

    def proof(self,expected=None,payment=None):
        db=self.st.conn
        before=db.total_changes
        state=self.ledger.manual_sbp_sale_proven(self.expect if expected is None else expected,
                                               self.payment if payment is None else payment)
        self.assertEqual(db.total_changes,before)
        self.assertFalse(db.in_transaction)
        return state

    def test_trial_and_receipt_before_payment_never_prove_paid_sale(self):
        self.assertFalse(self.proof())
        self.receipt()
        self.assertFalse(self.proof()) # even explicit synthetic paid evidence lacks linked ledger
        self.pay()
        self.assertTrue(self.proof())
        # Actual provider replay and receipt replay produce one ledger credit.
        prior=self.st.payment_order(self.oid)["credited_until"]
        self.pay();self.receipt()
        self.assertTrue(self.proof())
        self.assertEqual(self.st.payment_order(self.oid)["credited_until"],prior)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)

    def test_payment_alone_or_pending_receipt_is_not_combined_proof(self):
        self.pay()
        self.assertFalse(self.proof())
        self.receipt(ReceiptStatus.PENDING)
        self.assertFalse(self.proof())
        self.receipt(ReceiptStatus.FAILED)
        self.assertFalse(self.proof())
        self.receipt()
        self.assertTrue(self.proof())

    def test_missing_method_test_status_and_mismatches_fail_closed(self):
        self.pay();self.receipt();self.assertTrue(self.proof())
        for change in ({"provider":"synthetic-other"},{"merchant_id":"synthetic-other"},
                       {"order_id":"synthetic-other"},{"payment_id":"synthetic-other"},
                       {"amount_minor":199999},{"currency":"USD"},{"method":"card"},
                       {"method":"unknown"},{"test":False},{"paid":False},
                       {"status":"pending"},{"refunded_minor":1}):
            with self.subTest(change=change):
                self.assertFalse(self.proof(payment=replace(self.payment,**change)))
        for expected in (replace(self.expect,policy_id="synthetic-other"),
                         replace(self.expect,purpose=ReceiptPurpose.ADVANCE),
                         replace(self.expect,purpose=ReceiptPurpose.SETTLEMENT),
                         replace(self.expect,purpose=ReceiptPurpose.REFUND),
                         replace(self.expect,test=False)):
            self.assertFalse(self.proof(expected=expected))
        self.assertFalse(self.ledger.manual_sbp_sale_proven(self.expect,None))
        self.assertFalse(self.ledger.manual_sbp_sale_proven(self.expect,{}))

    def test_refund_aggregate_and_resolved_hold_never_prove_full_sale(self):
        self.pay();self.receipt();self.assertTrue(self.proof())
        for amount in ("100.00","2000.00"):
            self.st.observe_order_payment(self.oid,self.merchant,{**self.payload,
                "status":"succeeded","paid":True,
                "refunded_amount":{"value":amount,"currency":"RUB"}})
            self.assertFalse(self.proof()) # stale normalized no-refund evidence cannot override ledger
        self.st.conn.execute("UPDATE payment_review_holds SET resolved_at='2027-01-01 00:00:00'")
        self.st.conn.commit()
        self.assertFalse(self.proof())

    def test_manual_extension_or_mismatched_credit_is_not_payment_proof(self):
        self.receipt()
        self.st.extend(self.firm,30)
        self.assertFalse(self.proof())
        self.pay();self.assertTrue(self.proof())
        db=self.st.conn
        for sql,restore in (
            ("UPDATE payments SET amount='1999.00'","UPDATE payments SET amount='2000.00'"),
            ("UPDATE payments SET new_paid_until='2026-01-01 00:00:00'",
             "UPDATE payments SET new_paid_until=(SELECT credited_until FROM payment_orders)"),
            ("UPDATE payment_orders SET mode='renew'","UPDATE payment_orders SET mode='manual'"),
            ("UPDATE payment_orders SET save_method=1","UPDATE payment_orders SET save_method=0"),
            ("UPDATE payment_orders SET provider_status='pending'","UPDATE payment_orders SET provider_status='succeeded'"),
        ):
            with self.subTest(sql=sql):
                db.execute(sql);db.commit();self.assertFalse(self.proof())
                db.execute(restore);db.commit();self.assertTrue(self.proof())

    def test_normalized_alternate_provider_identity_not_hardcoded(self):
        self.pay()
        # Explicit synthetic storage fixture only, NOT an adapter or callback.
        db=self.st.conn
        db.execute("UPDATE payment_orders SET provider='synthetic-other'")
        db.execute("UPDATE payments SET provider='synthetic-other'")
        db.commit()
        other=replace(self.expect,provider="synthetic-other")
        observed=replace(self.payment,provider="synthetic-other")
        self.ledger.stage(other)
        self.ledger.reconcile(ReceiptObservation(other,ReceiptStatus.REGISTERED,"synthetic-receipt"))
        self.assertTrue(self.proof(expected=other,payment=observed))
        self.assertFalse(self.proof())

    def test_unresolved_review_on_another_order_of_same_account_blocks_proof(self):
        self.pay();self.receipt();self.assertTrue(self.proof())
        oid,pid="synthetic-other-order","synthetic-other-payment"
        self.st.create_payment_order(oid,self.firm,self.merchant,PRICE_RUB,PERIOD_DAYS)
        payload={**self.payload,"id":pid,"metadata":{"order_id":oid,"firm_id":str(self.firm)},
                 "status":"succeeded","paid":True}
        self.st.observe_order_payment(oid,self.merchant,payload)
        self.st.observe_order_payment(oid,self.merchant,{**payload,
            "refunded_amount":{"value":"100.00","currency":"RUB"}})
        self.assertFalse(self.proof())
        # Resolution can remove this separate review gate but never make
        # the refunded order itself look like an unrefunded full sale.
        self.st.conn.execute("UPDATE payment_review_holds SET resolved_at='2027-01-01 00:00:00' WHERE order_id=?",(oid,))
        self.st.conn.commit()
        self.assertTrue(self.proof())

    def test_production_and_implicit_environment_deny_no_transaction_mutation(self):
        self.pay();self.receipt();self.assertTrue(self.proof())
        for env in ({},{"COURTMON_LICENSE_MODE":"production"},{"COURTMON_LICENSE_MODE":"unexpected"}):
            with patch.dict(os.environ,env,clear=True):
                with self.assertRaises(ValueError):
                    self.ledger.manual_sbp_sale_proven(self.expect,self.payment)
        db=self.st.conn
        db.execute("BEGIN")
        try:
            with self.assertRaises(RuntimeError):
                self.ledger.manual_sbp_sale_proven(self.expect,self.payment)
            self.assertTrue(db.in_transaction)
        finally:
            db.rollback()


if __name__=="__main__":
    unittest.main()
