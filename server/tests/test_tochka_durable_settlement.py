"""Real SQLite synthetic fixtures only. Linux fork/thread tests."""
import os
import shutil
import sqlite3
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch
from admincenter.accounts import _token
from admincenter.versioned_tariff import publish_synthetic_version
from admincenter.tochka_settlement_lab import BankReadback,FiscalReadback
from admincenter.tochka_durable_settlement import DurableSettlement, ORDER_TTL, BUSY_MS


class DurableTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development",
          "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1","PAYMENT_TOCHKA_DURABLE_LAB":"1"},clear=True)
        env.start(); self.addCleanup(env.stop)
        self.now=1800000000
        self.lab=DurableSettlement.create(lambda:self.now)
        self.handle=self.lab.handle
        self.addCleanup(shutil.rmtree,Path(self.handle.path).parent)
        self.addCleanup(lambda:self.lab.close())
        self.token,self.firm=self.account("a")
        self.other,self.other_firm=self.account("b")
        self.clockpatch=patch("admincenter.storage._utcnow",side_effect=lambda:
            datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None))
        self.clockpatch.start(); self.addCleanup(self.clockpatch.stop)
        self.prior=self.lab.st.record_payment(self.firm,"synthetic-legacy","past","1800.00",30)
        self.publish(1,200000,-10)

    def account(self,name):
        token=name*43; f=self.lab.st.create_firm("fixture",days=0)
        a=self.lab.c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                (name+"@example.invalid","fixture-only",f,self.now,self.now+7*86400)).lastrowid
        self.lab.c.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,'web',?)",
                (_token(token),a,self.now+4*3600));self.lab.c.commit()
        return token,f

    def publish(self,version,minor,offset):
        when=datetime.fromtimestamp(self.now+offset,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        publish_synthetic_version(self.lab.c,version=version,amount_minor=minor,
              policy_id=f"synthetic-v{version}",published_at=when,effective_at=when)

    def restart(self):
        self.lab.close();self.lab=DurableSettlement(self.handle,lambda:self.now)

    def stage(self,token=None):
        token=token or self.token;q=self.lab.quote(token)
        oid=self.lab.accept(token,q,confirmed=True)
        return oid,self.lab.ensure_operation(token,oid)

    def proof(self,oid,op,payment="synthetic-payment-one",approval="synthetic-approval-one",**kw):
        p=replace(BankReadback(oid,op,payment,200000,self.now,"approved",True),**kw)
        self.lab.set_fixture_observation(p,approval)
        return p

    def receipt(self,p,receipt="synthetic-receipt-one",**kw):
        self.lab.set_fixture_receipt(replace(FiscalReadback(p.order_id,p.operation_id,p.payment_id,p.amount_minor,receipt),**kw))

    def unchanged(self,oid):
        self.assertIsNone(self.lab.st.payment_order(oid)["credited_until"])
        self.assertEqual(self.lab.st.firm(self.firm)["paid_until"],self.prior)
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)

    def test_first_verified_early_payment_replaces_trial_once(self):
        moment=datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None)
        trial=moment+timedelta(days=7)
        self.lab.c.execute("UPDATE firms SET paid_until=? WHERE id=?",
                           (trial.strftime("%Y-%m-%d %H:%M:%S"),self.other_firm));self.lab.c.commit()
        self.assertEqual(self.lab.st.personal_entitlement(self.other_firm,moment)["subscription_kind"],"trial")
        oid,op=self.stage(self.other)
        p=self.proof(oid,op,payment="synthetic-first-paid-trial",approval="synthetic-first-approval-trial")
        self.assertEqual(self.lab.reconcile(self.other,oid),"awaiting-fiscal")
        self.assertEqual(self.lab.st.firm(self.other_firm)["paid_until"],trial.strftime("%Y-%m-%d %H:%M:%S"))
        self.receipt(p,receipt="synthetic-first-receipt-trial")
        self.assertEqual(self.lab.reconcile(self.other,oid),"credited")
        paid=self.lab.st.personal_entitlement(self.other_firm,moment)
        self.assertEqual((paid["subscription_kind"],paid["trial_status"]),("paid","replaced"))
        self.assertEqual(paid["effective_until"],moment+timedelta(days=30))
        self.assertEqual(self.lab.reconcile(self.other,oid),"already-credited")
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments WHERE firm_id=?",(self.other_firm,)).fetchone()[0],1)

    def test_quote_accept_crashes_and_restart(self):
        q=self.lab.quote(self.token); self.restart()
        with self.assertRaises(RuntimeError):self.lab.accept(self.token,q,confirmed=True,fault="before-accept-commit")
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)
        with self.assertRaises(RuntimeError):self.lab.accept(self.token,q,confirmed=True,fault="after-accept-commit")
        self.restart()
        oid=self.lab.accept(self.token,q,confirmed=True)
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)
        self.assertEqual(len(oid),44)
        with self.assertRaises(ValueError):self.lab.accept(self.other,q,confirmed=True)

    def test_create_crashes_recover_same_business_ref(self):
        oid=self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        with self.assertRaises(RuntimeError):self.lab.ensure_operation(self.token,oid,fault="before-provider-create")
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM durable_mock_create").fetchone()[0],0)
        with self.assertRaises(RuntimeError):self.lab.ensure_operation(self.token,oid,fault="after-provider-create")
        self.restart()
        op=self.lab.c.execute("SELECT operation_id FROM durable_mock_create").fetchone()[0]
        self.assertIsNone(self.lab.c.execute("SELECT operation_id FROM durable_order_map").fetchone()[0])
        with self.assertRaises(RuntimeError):self.lab.ensure_operation(self.token,oid,fault="before-bind-commit")
        self.restart()
        with self.assertRaises(RuntimeError):self.lab.ensure_operation(self.token,oid,fault="after-bind-commit")
        self.restart()
        self.assertEqual(self.lab.ensure_operation(self.token,oid),op)
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM durable_mock_create").fetchone()[0],1)

    def test_old_tariff_receipt_and_settlement_crash_replay(self):
        oid,op=self.stage();self.now+=1;self.publish(2,250037,0)
        p=self.proof(oid,op)
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal")
        self.unchanged(oid)
        self.receipt(p,status="pending");self.restart()
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal")
        self.receipt(p)
        with self.assertRaises(RuntimeError):self.lab.reconcile(self.token,oid,fault="before-settlement-commit")
        self.restart();self.unchanged(oid)
        with self.assertRaises(RuntimeError):self.lab.reconcile(self.token,oid,fault="after-settlement-commit")
        self.restart()
        self.assertEqual(self.lab.reconcile(self.token,oid),"already-credited")
        paid=self.lab.st.firm(self.firm)["paid_until"]
        self.assertEqual(paid,(datetime.strptime(self.prior,"%Y-%m-%d %H:%M:%S")+timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual([r[0] for r in self.lab.c.execute("SELECT amount FROM payments ORDER BY id")],["1800.00","2000.00"])
        self.assertEqual(self.lab.st.payment_order(oid)["save_method"],0)

    @unittest.skipUnless(hasattr(os,"fork"),"Linux process restart")
    def test_abrupt_process_exit_rolls_back_ledger_then_retry(self):
        oid,op=self.stage();p=self.proof(oid,op);self.receipt(p)
        self.lab.close()
        pid=os.fork()
        if pid==0:
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                original=lab.st._record_payment_locked
                def crash(*args):
                    original(*args);os._exit(37)
                lab.st._record_payment_locked=crash
                lab.reconcile(self.token,oid)
            except BaseException:os._exit(38)
            os._exit(39)
        _,status=os.waitpid(pid,0)
        self.lab=DurableSettlement(self.handle,lambda:self.now)
        self.assertEqual(os.waitstatus_to_exitcode(status),37);self.unchanged(oid)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        self.restart();self.assertEqual(self.lab.reconcile(self.token,oid),"already-credited")

    def test_two_connections_race_once(self):
        oid,op=self.stage();p=self.proof(oid,op);self.receipt(p)
        barrier=threading.Barrier(2);out=[]
        def action():
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                try:barrier.wait(2);out.append(lab.reconcile(self.token,oid))
                finally:lab.close()
            except BaseException as e:out.append(e)
        workers=[threading.Thread(target=action) for _ in range(2)]
        for w in workers:w.start()
        for w in workers:w.join(3)
        self.assertTrue(all(not w.is_alive() for w in workers))
        self.assertCountEqual(out,["credited","already-credited"])
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],2)

    def test_bounded_sqlite_writer_contention(self):
        oid,op=self.stage()
        other=DurableSettlement(self.handle,lambda:self.now)
        try:
            self.lab.c.execute("BEGIN IMMEDIATE");now=time.monotonic()
            with self.assertRaises(sqlite3.OperationalError):other.ensure_operation(self.token,oid)
            self.assertLess(time.monotonic()-now,1.5)
            self.assertEqual(other.c.execute("PRAGMA busy_timeout").fetchone()[0],BUSY_MS)
        finally:self.lab.c.rollback();other.close()
        self.assertEqual(self.lab.ensure_operation(self.token,oid),op)

    def test_wrong_owner_and_merchant_amount_rejected(self):
        oid,op=self.stage()
        with self.assertRaises(ValueError):self.lab.ensure_operation(self.other,oid)
        with self.assertRaises(ValueError):self.lab.reconcile(self.other,oid)
        for kw in ({"merchant":"synthetic-other"},{"customer":"synthetic-other"},
                   {"amount_minor":200001},{"order_id":"synthetic-other"},{"source":"webhook"}):
            p=self.proof(oid,op,**kw);self.receipt(p)
            with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
            self.unchanged(oid)

    def test_refund_dispute_hold_across_restart(self):
        oid,op=self.stage();p=self.proof(oid,op);self.receipt(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        paid=self.lab.st.firm(self.firm)["paid_until"];self.now+=1
        self.proof(oid,op,refunded_minor=1000);self.restart()
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.assertEqual(self.lab.st.firm(self.firm)["paid_until"],paid)
        self.assertTrue(self.lab.st.payment_review_pending(self.firm))
        self.now+=1;self.proof(oid,op,refunded_minor=1000,disputed=True)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")

    def test_expired_uncreated_order_keeps_snapshot_and_allows_new_offer(self):
        q=self.lab.quote(self.token);oid=self.lab.accept(self.token,q,confirmed=True)
        self.now+=ORDER_TTL+1;self.publish(2,250037,0);self.restart()
        self.assertEqual(self.lab.expire_uncreated(self.token,oid),"expired")
        with self.assertRaises(ValueError):self.lab.ensure_operation(self.token,oid)
        self.assertEqual(self.lab.st.payment_order(oid)["amount"],"2000.00")
        self.assertEqual(self.lab.accept(self.token,q,confirmed=True),oid)
        new=self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        self.assertNotEqual(new,oid)
        self.assertEqual(self.lab.st.payment_order(new)["amount"],"2500.37")

    def test_expired_ambiguous_create_and_late_approval_review(self):
        oid=self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        with self.assertRaises(RuntimeError):self.lab.ensure_operation(self.token,oid,fault="after-provider-create")
        self.now+=ORDER_TTL+1;self.restart()
        with self.assertRaises(ValueError):self.lab.expire_uncreated(self.token,oid)
        op=self.lab.ensure_operation(self.token,oid);p=self.proof(oid,op);self.receipt(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review");self.unchanged(oid)

    def test_duplicate_payment_approval_receipt_and_changed_identity(self):
        oid,op=self.stage();p=self.proof(oid,op);self.receipt(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        self.now+=1;self.proof(oid,op,approval="synthetic-changed")
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        other,other_op=self.stage(self.other)
        for pay,approval,receipt in (("synthetic-payment-one","synthetic-approval-two","synthetic-receipt-two"),
                  ("synthetic-payment-two","synthetic-approval-one","synthetic-receipt-two"),
                  ("synthetic-payment-two","synthetic-approval-two","synthetic-receipt-one")):
            p=self.proof(other,other_op,payment=pay,approval=approval);self.receipt(p,receipt=receipt)
            with self.assertRaises(sqlite3.IntegrityError):self.lab.reconcile(self.other,other)
            self.assertIsNone(self.lab.st.payment_order(other)["credited_until"])

    def test_fixture_handle_flag_and_attachment_fail_closed(self):
        with patch.dict(os.environ,{"PAYMENT_TOCHKA_DURABLE_LAB":"0"}):
            with self.assertRaises(ValueError):DurableSettlement(self.handle,lambda:self.now)
        with self.assertRaises(ValueError):DurableSettlement(replace(self.handle,nonce="synthetic-wrong"),lambda:self.now)
        self.lab.c.execute("ATTACH DATABASE ':memory:' AS other")
        try:
            with self.assertRaises(ValueError):self.lab.quote(self.token)
        finally:self.lab.c.execute("DETACH DATABASE other")

    @unittest.skipUnless(hasattr(os,"fork"),"Linux process restart")
    def test_process_exit_after_independent_provider_commit(self):
        oid=self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        self.lab.close()
        pid=os.fork()
        if pid==0:
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                lab.ensure_operation(self.token,oid,fault="after-provider-create")
            except RuntimeError:os._exit(37)
            except BaseException:os._exit(38)
            os._exit(39)
        _,status=os.waitpid(pid,0)
        self.lab=DurableSettlement(self.handle,lambda:self.now)
        self.assertEqual(os.waitstatus_to_exitcode(status),37)
        op=self.lab.c.execute("SELECT operation_id FROM durable_mock_create").fetchone()[0]
        self.assertEqual(self.lab.ensure_operation(self.token,oid),op)
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM durable_mock_create").fetchone()[0],1)

    def test_two_connections_create_same_operation(self):
        oid=self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        barrier=threading.Barrier(2);out=[]
        def action():
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                try:barrier.wait(2);out.append(lab.ensure_operation(self.token,oid))
                finally:lab.close()
            except BaseException as e:out.append(e)
        workers=[threading.Thread(target=action) for _ in range(2)]
        for w in workers:w.start()
        for w in workers:w.join(3)
        self.assertTrue(all(not w.is_alive() for w in workers))
        self.assertEqual(len(out),2)
        self.assertTrue(all(isinstance(x,str) for x in out))
        self.assertEqual(out[0],out[1])
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM durable_mock_create").fetchone()[0],1)

    def test_revoked_session_after_restart_cannot_credit(self):
        oid,op=self.stage();p=self.proof(oid,op);self.receipt(p)
        self.lab.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",(self.now,_token(self.token)))
        self.lab.c.commit();self.restart()
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)

    def test_refund_before_credit_then_replay_is_held(self):
        oid,op=self.stage();p=self.proof(oid,op,refunded_minor=1000);self.receipt(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.restart();self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.unchanged(oid)
        self.now+=1;self.proof(oid,op)
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)
