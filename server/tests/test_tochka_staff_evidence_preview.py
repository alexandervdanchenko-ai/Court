"""Actual synthetic durable journal preview without DB writes or authority."""
from pathlib import Path
import hashlib
import unittest
from unittest.mock import patch
import test_tochka_durable_provider_bridge as fixture
from admincenter.tochka_staff_evidence_preview import project_synthetic_order
from admincenter.tochka_settlement_lab import BankReadback,FiscalReadback

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.BridgeTests()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()
    @property
    def lab(self):return self.base.lab
    def files(self):
        p=Path(self.base.handle.path)
        return {q.name:(q.stat().st_size,q.stat().st_mtime_ns,hashlib.sha256(q.read_bytes()).hexdigest())
                for q in (p,Path(str(p)+"-wal")) if q.is_file()}
    def view(self,oid,token=None):
        before=self.files();rows=tuple(self.lab.c.iterdump())
        mode=self.lab.c.execute("PRAGMA query_only").fetchone()[0]
        result=project_synthetic_order(self.lab,token or self.base.token,oid,synthetic=True)
        self.assertEqual(self.files(),before)
        self.assertEqual(tuple(self.lab.c.iterdump()),rows)
        self.assertEqual(self.lab.c.execute("PRAGMA query_only").fetchone()[0],mode)
        self.assertFalse(self.lab.c.in_transaction)
        self.assertTrue(result["synthetic"])
        self.assertFalse(result["actual_receipt_verified"])
        self.assertFalse(result["license_issued"])
        self.assertEqual(result["live_revenue_minor"],0)
        self.assertNotIn(oid,str(result))
        self.assertNotIn("@example.invalid",str(result))
        return result
    def approve(self,oid,op):
        p=BankReadback(oid,op,"synthetic-payment-one",200000,self.base.now,"approved",True)
        self.lab.set_fixture_observation(p,"synthetic-approval-one")
        self.assertEqual(self.lab.reconcile(self.base.token,oid),"awaiting-fiscal")
        return p
    def test_reserved_and_bound_only_pending(self):
        oid,p=self.base.order()
        self.assertEqual(self.view(oid)["payment_state"],"reserved")
        self.lab.reserve(self.base.token,oid,p)
        self.assertEqual(self.view(oid)["payment_state"],"reserved")
        self.lab.dispatch(self.base.token,oid,p)
        self.assertEqual(self.view(oid)["payment_state"],"pending")
        self.base.restart()
        self.assertEqual(self.view(oid)["payment_state"],"pending")
    def test_possible_send_after_crash(self):
        oid,p=self.base.order()
        with self.assertRaises(RuntimeError): self.lab.dispatch(self.base.token,oid,p,fault="after-dispatch-commit")
        self.base.restart()
        view=self.view(oid)
        self.assertEqual(view["payment_state"],"possibly_sent")
        self.assertEqual(view["receipt_state"],"unverified")
    def test_uncertain_reply_and_expiry_remain_review(self):
        oid,p=self.base.order()
        self.lab.dispatch(self.base.token,oid,p,outcome="timeout")
        self.base.now+=2000
        self.base.restart()
        self.assertEqual(self.view(oid)["payment_state"],"needs_review")
    def test_financial_approval_and_independent_receipt_distinct(self):
        oid,p=self.base.order()
        result=self.lab.dispatch(self.base.token,oid,p)
        op=result.attempt.operation_id
        proof=self.approve(oid,op)
        self.assertEqual(self.view(oid)["payment_state"],"awaiting_fiscal")
        self.lab.set_fixture_receipt(FiscalReadback(oid,op,proof.payment_id,199999,"synthetic-receipt-one"))
        self.assertEqual(self.lab.reconcile(self.base.token,oid),"awaiting-fiscal")
        self.assertEqual(self.view(oid)["receipt_state"],"unverified")
        self.lab.set_fixture_receipt(FiscalReadback(oid,op,proof.payment_id,200000,"synthetic-receipt-one"))
        # Observation not yet reconciled: never infer registration from mock row.
        self.assertEqual(self.view(oid)["payment_state"],"awaiting_fiscal")
        self.assertEqual(self.lab.reconcile(self.base.token,oid),"credited")
        self.base.restart()
        view=self.view(oid)
        self.assertEqual(view["payment_state"],"synthetic_credited")
        self.assertEqual(view["receipt_state"],"synthetic_match")
    def test_malformed_credit_and_hold_never_report_credited(self):
        oid,p=self.base.order()
        result=self.lab.dispatch(self.base.token,oid,p);op=result.attempt.operation_id
        proof=self.approve(oid,op)
        self.lab.set_fixture_receipt(FiscalReadback(oid,op,proof.payment_id,200000,"synthetic-receipt-one"))
        self.assertEqual(self.lab.reconcile(self.base.token,oid),"credited")
        self.lab.c.execute("UPDATE durable_order_map SET receipt_id='invalid' WHERE order_id=?",(oid,))
        self.lab.c.commit()
        self.assertEqual(self.view(oid)["payment_state"],"review")
        self.lab.c.execute("UPDATE durable_order_map SET receipt_id='synthetic-receipt-one' WHERE order_id=?",(oid,))
        self.lab.c.execute("UPDATE payments SET amount='1999.00' WHERE provider='tochka'")
        self.lab.c.commit()
        self.assertEqual(self.view(oid)["payment_state"],"review")
        self.lab.c.execute("UPDATE payments SET amount='2000.00' WHERE provider='tochka'")
        self.lab.c.execute("INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) "
            "VALUES(?,?, '0.00','2027-01-15 00:00:00','2027-01-15 00:00:00')",(oid,self.base.firm))
        self.lab.c.commit()
        self.assertEqual(self.view(oid)["payment_state"],"review")
    def test_canceled_and_refund_distinct_and_no_credit(self):
        oid,p=self.base.order()
        result=self.lab.dispatch(self.base.token,oid,p);op=result.attempt.operation_id
        proof=BankReadback(oid,op,"synthetic-payment-one",200000,self.base.now,"canceled",False)
        self.lab.set_fixture_observation(proof,"synthetic-approval-one")
        self.assertEqual(self.lab.reconcile(self.base.token,oid),"canceled")
        self.assertEqual(self.view(oid)["payment_state"],"canceled")
        # A separately bound second order has a different buyer.
        oid,p=self.base.order(self.base.other)
        result=self.lab.dispatch(self.base.other,oid,p);op=result.attempt.operation_id
        proof=BankReadback(oid,op,"synthetic-payment-two",200000,self.base.now,"approved",True,refunded_minor=100)
        self.lab.set_fixture_observation(proof,"synthetic-approval-two")
        self.assertEqual(self.lab.reconcile(self.base.other,oid),"review")
        self.assertEqual(self.view(oid,self.base.other)["payment_state"],"refunded")
    def test_bound_inconsistent_and_unknown_state_review(self):
        oid,p=self.base.order()
        self.lab.dispatch(self.base.token,oid,p)
        self.lab.c.execute("UPDATE payment_orders SET provider_status='pending' WHERE order_id=?",(oid,))
        self.lab.c.commit()
        self.assertEqual(self.view(oid)["payment_state"],"review")
        self.lab.c.execute("UPDATE payment_orders SET provider_status='unrecognised' WHERE order_id=?",(oid,))
        self.lab.c.commit()
        self.assertEqual(self.view(oid)["payment_state"],"review")
    def test_wrong_buyer_revoked_session_and_gate(self):
        oid,p=self.base.order()
        before=self.files();rows=tuple(self.lab.c.iterdump())
        for token in (self.base.other,"invalid"):
            with self.assertRaises(ValueError):project_synthetic_order(self.lab,token,oid,synthetic=True)
        with self.assertRaises(ValueError):project_synthetic_order(self.lab,self.base.token,oid)
        with patch.dict("os.environ",{"PAYMENT_TOCHKA_DURABLE_LAB":"0"}):
            with self.assertRaises(ValueError):project_synthetic_order(self.lab,self.base.token,oid,synthetic=True)
        self.assertEqual(self.files(),before)
        self.assertEqual(tuple(self.lab.c.iterdump()),rows)
        self.lab.ac.logout(self.base.token)
        with self.assertRaises(ValueError):project_synthetic_order(self.lab,self.base.token,oid,synthetic=True)
    def test_query_only_restore_and_nested_transaction_denied(self):
        oid,p=self.base.order()
        self.lab.c.execute("PRAGMA query_only=ON")
        self.assertEqual(self.view(oid)["payment_state"],"reserved")
        self.lab.c.execute("PRAGMA query_only=OFF")
        self.lab.c.execute("BEGIN")
        try:
            with self.assertRaises(ValueError):project_synthetic_order(self.lab,self.base.token,oid,synthetic=True)
        finally:self.lab.c.rollback()

if __name__=="__main__":unittest.main()
