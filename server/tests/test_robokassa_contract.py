"""Synthetic provider contract tests: offline only; never contact Robokassa."""
import hashlib
from contextlib import closing
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from admincenter.robokassa_contract import (
    SyntheticMerchant,SyntheticOrder,SyntheticProviderObservation,
    SyntheticRobokassaLedger,RobokassaContractError,ReconcileOutcome,
    verify_result,amount_minor,invoice_id,
)

OID="10000000-0000-4000-8000-000000000001"
OID2="10000000-0000-4000-8000-000000000002"


class RobokassaSyntheticTests(unittest.TestCase):
    def setUp(self):
        self.mode=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development"})
        self.mode.start();self.addCleanup(self.mode.stop)
        self.m=SyntheticMerchant("synthetic-shop","synthetic-secret-result-only-012345")
        self.o=SyntheticOrder(OID,"synthetic-account","synthetic-shop",33,99900,"synthetic-policy")
        self.l=SyntheticRobokassaLedger(synthetic_storage=True);self.addCleanup(self.l.close)
        self.l.stage(self.o)

    def form(self,*,order=None,merchant=None,amount="999.00",env="test",extra=(),sig=None,invoice=None):
        order=order or self.o;merchant=merchant or self.m
        inv=str(order.invoice_id if invoice is None else invoice)
        pairs=[("OutSum",amount),("InvId",inv),("Shp_order",order.order_id),("Shp_environment",env)]
        base=":".join((amount,inv,merchant.password2,"Shp_environment="+env,"Shp_order="+order.order_id))
        signature=hashlib.new(merchant.algorithm,base.encode("utf-8")).hexdigest()
        return urlencode(pairs+[("SignatureValue",sig if sig is not None else signature)]+list(extra)).encode("ascii")

    def observation(self,**changes):
        return replace(SyntheticProviderObservation(self.o.merchant_id,"test",33,OID,"synthetic-op-1",
            99900,"RUB","SBP",0,100),**changes)

    def test_exact_decimal_original_signature_both_spellings(self):
        a,b=self.form(amount="999.00"),self.form(amount="999.000000")
        self.assertNotEqual(a,b)
        self.assertEqual(verify_result(self.m,a),verify_result(self.m,b))
        self.assertEqual(self.l.accept_result(self.m,a),"OK33")
        self.assertEqual(self.l.accept_result(self.m,b),"OK33")
        self.assertEqual(self.l.credit_count(OID),0)
        # Replacing 2-decimal spelling after signature invalidates the digest.
        with self.assertRaises(RobokassaContractError):
            verify_result(self.m,a.replace(b"999.00",b"999.000000"))

    def test_signature_and_case_preserving_order_fields(self):
        self.assertEqual(self.l.accept_result(self.m,self.form()),"OK33")
        good=self.form()
        with self.assertRaises(RobokassaContractError):verify_result(self.m,good.replace(b"Shp_order",b"shp_order"))
        with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form(sig="0"*64))
        other=replace(self.m,password2="synthetic-secret-different-012345")
        with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form(merchant=other))
        # SHA512 deliberately supported only when merchant contract chooses it.
        sha512=replace(self.m,algorithm="sha512")
        self.assertEqual(verify_result(sha512,self.form(merchant=sha512)).amount_minor,99900)
        with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form(merchant=sha512))
        prefix,suffix=good.split(b"SignatureValue=")
        self.assertEqual(verify_result(self.m,prefix+b"SignatureValue="+suffix.upper()).invoice_id,33)

    def test_invalid_decimal_and_invoice_rejected_before_binding(self):
        for value in ("999","999.0","999.000","999.000001","999e0","NaN","-999.00","0999.00","999.00 ","0.00"):
            with self.subTest(value=value),self.assertRaises(RobokassaContractError):amount_minor(value)
        for value in ("0","01","-1","1.0","2147483648"," 33","33 ","３３"):
            with self.subTest(value=value),self.assertRaises(RobokassaContractError):invoice_id(value)
        self.assertEqual(amount_minor("999.000000"),99900)

    def test_callback_envelope_duplicate_unknown_and_pollution_reject(self):
        for extra in ((("Shp_order",OID2),),(("Shp_account","synthetic-other"),),
                      (("OutSum","999.00"),),(("Shp_Environment","test"),),
                      (("MerchantLogin","synthetic-shop"),),(("IsTest","0"),)):
            with self.subTest(extra=extra),self.assertRaises(RobokassaContractError):
                verify_result(self.m,self.form(extra=extra))
        for bad in (b"",self.form()+b"&Fee=%QZ",self.form()+b"&Fee=%FF",self.form()+b"&EMail=%00",
                    b"X"*8193):
            with self.subTest(bad=bad[:32]),self.assertRaises(RobokassaContractError):verify_result(self.m,bad)
        with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form(),query="InvId=33")
        with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form(),content_type="application/json")

    def test_cross_merchant_environment_invoice_amount_order_no_ack(self):
        other=replace(self.m,merchant_id="synthetic-other")
        for merchant,body in ((other,self.form(merchant=other)),(self.m,self.form(env="live")),
          (self.m,self.form(invoice=34)),(self.m,self.form(amount="998.00")),
          (self.m,self.form(order=replace(self.o,order_id=OID2)))):
            with self.subTest(merchant=merchant.merchant_id),self.assertRaises(RobokassaContractError):
                self.l.accept_result(merchant,body)
        self.assertEqual(self.l.credit_count(OID),0)
        self.assertEqual(self.l.reconcile(self.observation()),ReconcileOutcome.PENDING)

    def test_order_immutable_owner_amount_policy_and_invoice(self):
        self.l.stage(self.o)
        for change in ({"account_id":"synthetic-other"},{"amount_minor":10000},{"policy_id":"synthetic-other"},
                       {"invoice_id":34}):
            with self.subTest(change=change),self.assertRaises(RobokassaContractError):
                self.l.stage(replace(self.o,**change))
        with self.assertRaises(RobokassaContractError):self.l.stage(replace(self.o,order_id=OID2))

    def test_both_independent_sources_required_reorder_and_replay(self):
        obs=self.observation()
        self.assertEqual(self.l.reconcile(obs),ReconcileOutcome.PENDING)
        self.l.accept_result(self.m,self.form(extra=(("PaymentMethod","SBP"),("IncCurrLabel","SBPPSR"),
                                                   ("Fee","26.97"),("EMail","nobody@example.invalid"),("IsTest","1"))))
        self.assertEqual(self.l.credit_count(OID),0)
        self.assertEqual(self.l.reconcile(self.observation(state_code=50)),ReconcileOutcome.PENDING)
        self.assertEqual(self.l.reconcile(self.observation(result_code=1000)),ReconcileOutcome.PENDING)
        self.assertEqual(self.l.reconcile(obs),ReconcileOutcome.SYNTHETIC_CREDITED)
        self.assertEqual(self.l.reconcile(obs),ReconcileOutcome.ALREADY_CREDITED)
        self.assertEqual(self.l.accept_result(self.m,self.form(amount="999.000000")),"OK33")
        self.assertEqual(self.l.days("synthetic-account"),30)
        self.assertEqual(self.l.days("synthetic-other"),0)

    def test_unsigned_method_never_confirms_missing_or_wrong_status(self):
        for changes in ({"method":None},{"method":"BankCard"},{"currency":"USD"},{"amount_minor":99899},
                        {"op_key":None},{"invoice_id":34},{"environment":"live"},{"merchant_id":"synthetic-other"}):
            with self.subTest(changes=changes):
                ledger=SyntheticRobokassaLedger(synthetic_storage=True)
                try:
                    ledger.stage(self.o);ledger.accept_result(self.m,self.form(extra=(("PaymentMethod","SBP"),)))
                    self.assertEqual(ledger.reconcile(self.observation(**changes)),ReconcileOutcome.REVIEW)
                    self.assertEqual(ledger.credit_count(OID),0)
                    # Hold is not silently overridden after contradictory evidence.
                    self.assertEqual(ledger.reconcile(self.observation()),ReconcileOutcome.REVIEW)
                finally:ledger.close()

    def test_operation_conflict_does_not_duplicate_or_revoke(self):
        o2=replace(self.o,order_id=OID2,invoice_id=34,account_id="synthetic-other")
        self.l.stage(o2)
        self.l.accept_result(self.m,self.form());self.l.accept_result(self.m,self.form(order=o2))
        self.assertEqual(self.l.reconcile(self.observation()),ReconcileOutcome.SYNTHETIC_CREDITED)
        self.assertEqual(self.l.reconcile(self.observation(order_id=OID2,invoice_id=34)),ReconcileOutcome.REVIEW)
        self.assertEqual(self.l.reconcile(self.observation(op_key="synthetic-op-conflicting")),ReconcileOutcome.REVIEW)
        self.assertEqual(self.l.days("synthetic-account"),30)
        self.assertEqual(self.l.days("synthetic-other"),0)

    def test_durable_ack_and_concurrent_same_payment_once(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic-robokassa-fixture.sqlite"
            l=SyntheticRobokassaLedger(p,synthetic_storage=True)
            l.stage(self.o);self.assertEqual(l.accept_result(self.m,self.form()),"OK33");l.close()
            # Reopen two independent SQLite writers after persisted callback.
            barrier=Barrier(2)
            def worker():
                ledger=SyntheticRobokassaLedger(p,synthetic_storage=True)
                try:
                    barrier.wait(timeout=10)
                    self.assertEqual(ledger.accept_result(self.m,self.form()),"OK33")
                    return ledger.reconcile(self.observation())
                finally:ledger.close()
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=[f.result(timeout=15) for f in (pool.submit(worker),pool.submit(worker))]
            self.assertCountEqual(results,[ReconcileOutcome.SYNTHETIC_CREDITED,ReconcileOutcome.ALREADY_CREDITED])
            l=SyntheticRobokassaLedger(p,synthetic_storage=True)
            self.assertEqual(l.days("synthetic-account"),30);l.close()

    def test_no_production_or_existing_unrelated_db(self):
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            with self.assertRaises(RobokassaContractError):verify_result(self.m,self.form())
            with self.assertRaises(RobokassaContractError):SyntheticRobokassaLedger(synthetic_storage=True)
        with self.assertRaises(RobokassaContractError):SyntheticMerchant("real-shop","synthetic-secret-0123456789")
        with self.assertRaises(RobokassaContractError):SyntheticRobokassaLedger()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic-robokassa-other.sqlite"
            with closing(sqlite3.connect(p)) as conn, conn:conn.execute("CREATE TABLE real_orders(id INTEGER)")
            with self.assertRaises(RobokassaContractError):SyntheticRobokassaLedger(p,synthetic_storage=True)
            with closing(sqlite3.connect(p)) as conn, conn:
                self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                                 [("real_orders",)])


if __name__=="__main__":
    unittest.main()
