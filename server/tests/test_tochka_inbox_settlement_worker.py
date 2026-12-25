"""Cross-database, signed synthetic trigger → durable settlement acceptance."""
import io
import os
import tempfile
import threading
import shutil
import unittest
from dataclasses import replace
from pathlib import Path
import test_tochka_durable_settlement as durable_tests
import test_tochka_webhook_fixture as signed_tests
from admincenter.tochka_contract import ExpectedOrder
from admincenter.tochka_webhook_fixture import FixtureConfig, KeyRing, PATH
from admincenter.tochka_webhook_inbox_fixture import DurableFixtureInbox, DurableFixtureWebhook, DB_NAME, DIR_PREFIX, LEASE
from admincenter.tochka_durable_settlement import DurableSettlement
from admincenter.tochka_inbox_settlement_worker import InboxSettlementWorker, WIRE_CUSTOMER, WIRE_MERCHANT


class IntegrationTests(unittest.TestCase):
    account=durable_tests.DurableTests.account
    publish=durable_tests.DurableTests.publish
    restart=durable_tests.DurableTests.restart
    stage=durable_tests.DurableTests.stage
    proof=durable_tests.DurableTests.proof
    receipt=durable_tests.DurableTests.receipt
    unchanged=durable_tests.DurableTests.unchanged
    @classmethod
    def setUpClass(cls):
        signed_tests.WebhookFixtureTests.setUpClass()

    def setUp(self):
        durable_tests.DurableTests.setUp(self)
        self.oid,self.operation=self.stage()
        self.expected=ExpectedOrder(WIRE_CUSTOMER,WIRE_MERCHANT,self.oid,self.operation,200000)
        self.directory=Path(tempfile.mkdtemp(prefix=DIR_PREFIX,dir="/tmp")).resolve(strict=True)
        self.addCleanup(shutil.rmtree,self.directory)
        self.path=self.directory/DB_NAME
        self.inbox=DurableFixtureInbox.create(self.path,self.expected,self.now)
        self.prev=signed_tests.WebhookFixtureTests()
        pin=self.prev.makepin(self.prev.public,self.now-10,self.now+3600)
        self.config=FixtureConfig(True,self.expected,KeyRing((pin,)))
        e=self.expected
        self.payload={"customerCode":e.customer_code,"merchantId":e.merchant_id,
            "operationId":e.operation_id,"paymentLinkId":e.order_id,
            "amount":"2000.00","status":"APPROVED","paymentType":"sbp",
            "webhookType":"acquiringInternetPayment"}
        self.worker=InboxSettlementWorker(self.inbox,self.lab,self.token)

    def ack(self,payload=None,*,fault=None,key=None):
        raw=self.prev.token(self.payload if payload is None else payload,key=key)
        env={"PATH_INFO":PATH,"REQUEST_METHOD":"POST","wsgi.url_scheme":"https",
            "HTTP_HOST":"fixture.invalid","CONTENT_LENGTH":str(len(raw)),
            "CONTENT_TYPE":"text/plain","wsgi.input":io.BytesIO(raw)}
        result=[]
        app=DurableFixtureWebhook(self.config,self.inbox,now=self.now,fault=fault)
        self.assertEqual(app(env,lambda status,headers:result.append(status)),[b""])
        return int(result[0].split()[0])

    def reopen(self):
        self.restart()
        self.inbox=DurableFixtureInbox(self.path,self.expected)
        self.worker=InboxSettlementWorker(self.inbox,self.lab,self.token)

    def evidence(self):
        p=self.proof(self.oid,self.operation);self.receipt(p)
        return p

    def test_inbox_ack_without_bank_or_fiscal_never_credits(self):
        self.assertEqual(self.ack(),200);self.unchanged(self.oid)
        self.assertEqual(self.worker.run_once(),"pending");self.unchanged(self.oid)
        self.now+=5
        p=self.proof(self.oid,self.operation)
        self.assertEqual(self.worker.run_once(),"awaiting-fiscal");self.unchanged(self.oid)
        self.now+=10;self.receipt(p)
        self.assertEqual(self.worker.run_once(),"credited")
        paid=self.lab.st.firm(self.firm)["paid_until"]
        self.assertEqual(self.ack(),200);self.now+=5
        self.assertEqual(self.worker.run_once(),"already-credited")
        self.assertEqual(self.lab.st.firm(self.firm)["paid_until"],paid)

    def test_inbox_ack_lost_commit_replay_and_wrong_signature(self):
        self.assertEqual(self.ack(key=self.prev.second),400)
        self.assertEqual(self.inbox.snapshot()["state"],"idle")
        self.assertEqual(self.ack(fault="before_commit"),503)
        self.assertEqual(self.inbox.snapshot()["state"],"idle")
        self.assertEqual(self.ack(fault="after_commit"),503)
        self.reopen();self.assertEqual(self.inbox.snapshot()["state"],"pending")
        generation=self.inbox.snapshot()["generation"]
        self.assertEqual(self.ack(),200)
        self.assertEqual(self.inbox.snapshot()["generation"],generation)
        self.unchanged(self.oid)

    def test_inbox_crash_after_ack_before_and_during_ledger_commit(self):
        self.assertEqual(self.ack(),200);self.evidence()
        with self.assertRaises(RuntimeError):self.worker.run_once(fault="after_claim")
        self.reopen();self.unchanged(self.oid)
        self.now+=LEASE
        self.assertEqual(self.worker.run_once(),"idle_or_held")
        self.now+=5
        with self.assertRaises(RuntimeError):self.worker.run_once(fault="before_ledger_commit")
        self.reopen();self.unchanged(self.oid)
        self.now+=LEASE
        self.assertEqual(self.worker.run_once(),"idle_or_held")
        self.now+=10
        self.assertEqual(self.worker.run_once(),"credited")
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],2)

    @unittest.skipUnless(hasattr(os,"fork"),"Linux process restart")
    def test_inbox_process_exit_after_ledger_commit_before_finish(self):
        self.assertEqual(self.ack(),200);self.evidence()
        self.lab.close()
        pid=os.fork()
        if pid==0:
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                inbox=DurableFixtureInbox(self.path,self.expected)
                worker=InboxSettlementWorker(inbox,lab,self.token)
                worker.run_once(fault="after_ledger_commit")
            except RuntimeError:os._exit(37)
            except BaseException:os._exit(38)
            os._exit(39)
        _,status=os.waitpid(pid,0)
        self.lab=DurableSettlement(self.handle,lambda:self.now)
        self.inbox=DurableFixtureInbox(self.path,self.expected)
        self.worker=InboxSettlementWorker(self.inbox,self.lab,self.token)
        self.assertEqual(os.waitstatus_to_exitcode(status),37)
        self.assertEqual(self.inbox.snapshot()["state"],"leased")
        paid=self.lab.st.firm(self.firm)["paid_until"]
        self.assertIsNotNone(self.lab.st.payment_order(self.oid)["credited_until"])
        self.now+=LEASE
        self.assertEqual(self.worker.run_once(),"idle_or_held")
        self.now+=5
        self.assertEqual(self.worker.run_once(),"already-credited")
        self.assertEqual(self.lab.st.firm(self.firm)["paid_until"],paid)
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],2)

    def test_inbox_stale_claim_and_dirty_replay(self):
        self.assertEqual(self.ack(),200);first=self.inbox.claim(self.now)
        self.now+=1;self.assertEqual(self.ack(),200)
        self.assertEqual(self.inbox.snapshot()["dirty"],1)
        self.evidence()
        self.now+=LEASE
        self.assertEqual(self.worker.process_claim(first),"stale_no_work")
        self.unchanged(self.oid)
        self.assertEqual(self.worker.run_once(),"idle_or_held")
        self.now+=5
        self.assertEqual(self.worker.run_once(),"credited")
        self.assertEqual(self.inbox.snapshot()["state"],"pending")
        self.now+=5
        self.assertEqual(self.worker.run_once(),"already-credited")

    def test_inbox_refund_after_credit_and_dispute_before_credit(self):
        self.assertEqual(self.ack(),200);self.evidence()
        self.assertEqual(self.worker.run_once(),"credited")
        paid=self.lab.st.firm(self.firm)["paid_until"]
        self.now+=5;self.proof(self.oid,self.operation,refunded_minor=1000)
        self.assertEqual(self.ack(),200)
        self.assertEqual(self.worker.run_once(),"review")
        self.assertEqual(self.inbox.snapshot()["state"],"review")
        self.assertEqual(self.lab.st.firm(self.firm)["paid_until"],paid)
        self.assertTrue(self.lab.st.payment_review_pending(self.firm))

    def test_inbox_wrong_account_order_amount_and_operation_closed(self):
        with self.assertRaises(ValueError):InboxSettlementWorker(self.inbox,self.lab,self.other)
        for changed in ({"amount_minor":200001},{"operation_id":"synthetic-other"},{"order_id":"synthetic-other"}):
            tmp=Path(tempfile.mkdtemp(prefix=DIR_PREFIX,dir="/tmp")).resolve(strict=True)
            self.addCleanup(shutil.rmtree,tmp)
            wrong=DurableFixtureInbox.create(tmp/DB_NAME,replace(self.expected,**changed),self.now)
            with self.assertRaises(ValueError):InboxSettlementWorker(wrong,self.lab,self.token)
        self.unchanged(self.oid)

    def test_inbox_poll_without_callback_uses_final_proof_only(self):
        self.assertEqual(self.worker.run_once(),"pending");self.unchanged(self.oid)
        self.now+=5
        self.evidence()
        self.assertEqual(self.worker.run_once(),"credited")

    def test_inbox_dispute_is_review_without_grant(self):
        self.assertEqual(self.ack(),200)
        p=self.proof(self.oid,self.operation,disputed=True);self.receipt(p)
        self.assertEqual(self.worker.run_once(),"review");self.unchanged(self.oid)
        self.assertEqual(self.inbox.snapshot()["state"],"review")

    def test_inbox_two_workers_race_one_credit(self):
        self.assertEqual(self.ack(),200);self.evidence()
        barrier=threading.Barrier(2);out=[]
        def action():
            try:
                lab=DurableSettlement(self.handle,lambda:self.now)
                try:
                    worker=InboxSettlementWorker(DurableFixtureInbox(self.path,self.expected),lab,self.token)
                    barrier.wait(2)
                    out.append(worker.run_once())
                finally:lab.close()
            except BaseException as e:out.append(e)
        workers=[threading.Thread(target=action) for _ in range(2)]
        for w in workers:w.start()
        for w in workers:w.join(3)
        self.assertTrue(all(not w.is_alive() for w in workers))
        self.assertCountEqual(out,["credited","idle_or_held"])
        self.assertEqual(self.lab.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],2)

    def test_inbox_wrong_typed_bank_and_fiscal_proofs(self):
        self.assertEqual(self.ack(),200)
        p=self.proof(self.oid,self.operation)
        self.receipt(p,source="webhook")
        self.assertEqual(self.worker.run_once(),"awaiting-fiscal");self.unchanged(self.oid)
        self.now+=5
        p=self.proof(self.oid,self.operation,source="webhook");self.receipt(p)
        self.assertEqual(self.worker.run_once(),"review");self.unchanged(self.oid)
