import sqlite3, unittest, uuid
from unittest.mock import patch
from admincenter import tochka_signal_callback as C
from admincenter.tochka_contract import ExpectedOrder, TochkaNoticeHint, TochkaError, _identity_digest
from admincenter.tochka_signal_queue import SignalQueue, QueueError, install_schema

class SignalCallbackTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.execute("BEGIN")
        install_schema(self.c,enabled=True)
        self.c.commit()
        self.q=SignalQueue(self.c,enabled=True)
        self.order="order-"+uuid.uuid4().hex
        self.q.enroll(self.order,100)
        self.expected=ExpectedOrder("1234567ab","200000000001097",self.order,"synthetic-op",200000)
    def admit(self, **kw):
        args=dict(resolve_expected=lambda _:self.expected,trusted_jwk={"fixture":"not-a-real-key"},now=101,enabled=True)
        args.update(kw)
        return C.accept_bound_notice(self.q,self.order,b"fixture",**args)
    def hint(self, decision, expected=None):
        e=expected or self.expected
        return TochkaNoticeHint(decision,_identity_digest(("tochka",e.customer_code,e.merchant_id,
            e.order_id,e.operation_id,e.amount_minor,"RUB")))
    def test_default_closed(self):
        with patch.object(C,"verify_notice_hint") as verify:
            with self.assertRaises(QueueError): self.admit(enabled=False)
            verify.assert_not_called()
        self.assertIsNone(self.q.claim(101))
    def test_ordinary_signed_and_replay(self):
        with patch.object(C,"verify_notice_hint",return_value=self.hint("reconcile_required")) as verify:
            self.assertEqual(self.admit(),"signal_committed")
            self.assertEqual(self.admit(),"signal_committed")
            verify.assert_called_with(b"fixture",{"fixture":"not-a-real-key"},self.expected)
        self.assertEqual(self.q.claim(101).order_id,self.order)
        self.assertIsNone(self.q.claim(101))
    def test_inconsistent_binding(self):
        different=ExpectedOrder(self.expected.customer_code,self.expected.merchant_id,"order-"+uuid.uuid4().hex,"synthetic-op",200000)
        with patch.object(C,"verify_notice_hint") as verify:
            self.assertEqual(self.admit(resolve_expected=lambda _:different),"not_bound")
            verify.assert_not_called()
        self.assertIsNone(self.q.claim(101))
    def test_verifier_rejection_and_review(self):
        with patch.object(C,"verify_notice_hint",side_effect=TochkaError("fixture")):
            self.assertEqual(self.admit(),"not_admitted")
        with patch.object(C,"verify_notice_hint",return_value=self.hint("review")):
            self.assertEqual(self.admit(),"review")
        with patch.object(C,"verify_notice_hint",return_value=TochkaNoticeHint("reconcile_required","other")):
            self.assertEqual(self.admit(),"not_admitted")
        self.assertIsNone(self.q.claim(101))
    def test_unknown_order_not_enrolled(self):
        unknown="order-"+uuid.uuid4().hex
        expected=ExpectedOrder(self.expected.customer_code,self.expected.merchant_id,unknown,"synthetic-op",200000)
        with patch.object(C,"verify_notice_hint",return_value=self.hint("reconcile_required",expected)):
            self.assertEqual(C.accept_bound_notice(self.q,unknown,b"fixture",resolve_expected=lambda _:expected,
                 trusted_jwk={},now=101,enabled=True),"not_bound")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tochka_signal_queue").fetchone()[0],1)
        self.assertIsNone(self.q.claim(101))
if __name__=="__main__": unittest.main()
